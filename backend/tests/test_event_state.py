"""Explanation data: every event that changes what a scan counts carries the resource state before / after, so
that over a window the deltas by cause add up to the change of the account snapshot. No AWS call."""
import json
import types
import uuid
from datetime import datetime, timedelta, timezone

GOOD = {"Environment": "prod", "Owner": "team@acme.io", "Application": "web", "CostCenter": "CC1"}
BAD = {"Environment": "prod"}


def _tax(extra=()):
    from app.services.rules_engine import DimensionSpec, Taxonomy

    return Taxonomy([DimensionSpec(key=k) for k in GOOD] + list(extra))


def _run(db, acc, items, tax, settings, started):
    from app.models.inventory import ScanRun
    from app.services import scanner

    s = ScanRun(id=str(uuid.uuid4()), started_at=started, account_ids_json=json.dumps([acc.id]))
    db.add(s)
    db.commit()
    agg = {"total": 0, "compliant": 0, "score_sum": 0, "discovered": 0, "fixed": 0,
           "by_account": {}, "by_service": {}, "by_dimension": {}, "by_slice": {}}
    scanner._persist_account(db, s, tax, settings, acc, {"regions": {"eu-west-1": items}}, agg, [])
    st = agg["by_account"][acc.id]
    s.by_account_json = json.dumps({acc.id: {"name": acc.name, "total": st["total"], "compliant": st["compliant"],
                                             "score": 100.0}})
    s.status = "success"
    s.finished_at = datetime.now(timezone.utc)
    db.commit()
    db.expire_all()
    return s, st["total"], st["compliant"]


def test_deltas_by_cause_add_up_to_the_snapshot_change(client, monkeypatch):
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import remediation_service as rs
    from app.services import scan_compare, waivers
    from app.services.rules_engine import DimensionSpec, apply_changes
    from app.services.settings_service import get_platform_settings

    monkeypatch.setattr(rs, "load_taxonomy", lambda _db: _tax())
    monkeypatch.setattr(rs, "_execute", lambda _db, res, changes, expected_before:
                        (res.tags, apply_changes(res.tags, changes)))
    arn = lambda n, t="instance/i": f"arn:aws:ec2:eu-west-1:123456789012:{t}-st{n}-{uuid.uuid4().hex[:6]}"  # noqa: E731
    r = [arn(i, "volume/vol" if i == 4 else "instance/i") for i in range(12)]
    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"state-{uuid.uuid4().hex[:6]}", aws_account_id="123456789012")
        db.add(acc)
        db.commit()
        real = get_platform_settings(db)
        base = {k: getattr(real, k) for k in ("excluded_types", "ignored_tag_prefixes", "iac_rules")}
        settings = types.SimpleNamespace(**base, excluded_arn_patterns=[])
        t0 = datetime.now(timezone.utc) - timedelta(hours=1)
        tags = {i: GOOD for i in range(10)} | {6: BAD, 7: BAD}
        _run(db, acc, [(r[i], tags[i]) for i in range(10)], _tax(), settings, t0)
        a, t_a, c_a = _run(db, acc, [(r[i], tags[i]) for i in range(10) if i != 5], _tax(), settings,
                           t0 + timedelta(minutes=1))
        a.finished_at -= timedelta(seconds=1)
        db.commit()
        ids = {x.arn: x for x in db.query(Resource).filter(Resource.account_id == acc.id)}

        # Between the scans: two waivers (one already past its review date) and a Tagrail remediation.
        waivers.waive(ids[r[8]], "sandbox", "user@example.com", db=db)
        waivers.waive(ids[r[9]], "temporary", "user@example.com", datetime.now(timezone.utc) - timedelta(minutes=1), db=db)
        prop = Proposal(id=str(uuid.uuid4()), resource_id=ids[r[6]].id, arn=r[6], status="approved", source="rule",
                        changes_json=json.dumps([{"op": "set", "key": k, "from": None, "to": v}
                                                 for k, v in GOOD.items() if k not in BAD]),
                        before_tags_json=json.dumps(BAD), decided_by="reviewer@example.com")
        db.add(prop)
        db.commit()
        rs.apply_proposal(db, prop, "user@example.com")

        stricter = _tax([DimensionSpec(key="DataClass", applies_to=["ec2:volume"])])
        settings_b = types.SimpleNamespace(**base, excluded_arn_patterns=[r[3]])
        items = [(r[0], GOOD), (r[1], BAD), (r[3], GOOD), (r[4], GOOD), (r[5], GOOD), (r[6], GOOD), (r[7], GOOD),
                 (r[8], GOOD), (r[9], GOOD), (r[10], GOOD), (r[11], BAD)]
        b, t_b, c_b = _run(db, acc, items, stricter, settings_b, t0 + timedelta(minutes=2))
        b.finished_at += timedelta(seconds=1)
        db.commit()

        rows = scan_compare._events(db, [(a.started_at, b.started_at, a.finished_at, b.finished_at, {acc.id})], light=True)
        out = scan_compare.explain(rows)
        assert "unknown" not in out
        assert sum(e["d_total"] for e in out.values()) == t_b - t_a
        assert sum(e["d_compliant"] for e in out.values()) == c_b - c_a == -1
        got = {k: (e["d_total"], e["d_compliant"]) for k, e in out.items() if e["d_total"] or e["d_compliant"]}
        assert got == {"waived": (-2, -2), "waiver_lifted": (1, 1), "remediated": (0, 1), "regression": (0, -1),
                       "deleted": (-1, -1), "fixed": (0, 1), "discovered": (2, 1), "excluded": (-1, -1),
                       "rescored": (0, -1), "reappeared": (1, 1)}
        flow, _ = scan_compare._counts(rows, scan_compare._net(rows))
        assert flow["rescored"] == 1 and flow["regression"] == 1

        # Cascade: the steps add up exactly to the rate change, with nothing left to `other`.
        d = scan_compare.compare(db, a, b, {}, set(GOOD), explain=True)
        c = d["cascade"]
        assert (c["a"]["total"], c["b"]["total"]) == (t_a, t_b)
        assert abs(sum(s["d_rate"] for s in c["steps"]) - (c["b"]["rate"] - c["a"]["rate"])) < 1e-3
        steps = {s["kind"]: s for s in c["steps"]}
        assert "other" not in steps and (steps["waivers"]["events"], steps["waivers"]["d_total"]) == (3, -1)
        r_a = c_a / t_a
        assert steps["regression"]["d_rate"] == round(100 * (-1 - r_a * 0) / t_b, 4)
        assert d["by_account"][0]["cascade"]["steps"] == c["steps"]
        waived = scan_compare.items(db, a, b, "waived", {}, set(GOOD), net=True)
        assert waived["total"] == steps["waivers"]["events"] - 1
        assert waived["actors"] == [{"actor": "user@example.com", "n": 2}]
        assert scan_compare.items(db, a, b, "waived", {}, set(GOOD), actor="__none__")["total"] == 0
    finally:
        db.close()


def test_downward_rescore_does_not_resolve_a_regression():
    from app.services import scan_compare

    t = datetime(2030, 1, 1, tzinfo=timezone.utc)
    ev = lambda kind, m, c: types.SimpleNamespace(resource_id="r", kind=kind, at=t + timedelta(minutes=m),  # noqa: E731
                                                  compliant_after=c)
    assert scan_compare._net([ev("regression", 0, False), ev("rescored", 1, False)])["r"][0] == "regression"
    assert scan_compare._net([ev("regression", 0, False), ev("rescored", 1, True)])["r"][0] == "resolved_in_window"
    assert scan_compare._net([ev("regression", 0, False), ev("rescored", 1, None)])["r"][0] == "resolved_in_window"
