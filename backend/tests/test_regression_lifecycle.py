"""Regression lifecycle: a regression stays open until its resource is compliant again or gone; the rollback of
the closing remediation reopens it; open ones survive the purge; the 0018 backfill closes the history. No AWS call."""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

GOOD = {"Environment": "prod", "Owner": "team@acme.io", "Application": "web", "CostCenter": "CC1"}


def _tax():
    from app.services.rules_engine import DimensionSpec, Taxonomy

    return Taxonomy([DimensionSpec(key=k) for k in GOOD])


@pytest.fixture
def taxonomy(monkeypatch):
    """Own taxonomy (the shared one is changed by other tests): every key of GOOD required, free values."""
    from app.services import remediation_service as rs

    monkeypatch.setattr(rs, "load_taxonomy", lambda _db: _tax())
    return dict(GOOD)


def _account(db, **kw):
    from app.models.account import Account

    acc = Account(id=str(uuid.uuid4()), name=f"life-{uuid.uuid4().hex[:6]}", aws_account_id=str(uuid.uuid4().int)[:12],
                  last_scan_at=datetime.now(timezone.utc), **kw)
    db.add(acc)
    db.commit()
    return acc


def _scanner(db, acc):
    from app.models.inventory import ScanRun
    from app.services import scanner
    from app.services.settings_service import get_platform_settings

    tax, settings = _tax(), get_platform_settings(db)

    def scan(items):
        s = ScanRun(id=str(uuid.uuid4()))
        db.add(s)
        db.commit()
        agg = {"total": 0, "compliant": 0, "score_sum": 0, "discovered": 0, "fixed": 0,
               "by_account": {}, "by_service": {}, "by_dimension": {}, "by_slice": {}}
        scanner._persist_account(db, s, tax, settings, acc, {"regions": {"eu-west-1": items}}, agg, [])
        db.expire_all()
        return s.id
    return scan


def _regressions(db, rid):
    from app.models.inventory import ResourceEvent

    return db.query(ResourceEvent).filter(ResourceEvent.resource_id == rid, ResourceEvent.kind == "regression") \
        .order_by(ResourceEvent.at).all()


def test_scan_closes_fixed_and_deleted_keeps_partial_open(client, auth_headers, taxonomy):
    from app.database import SessionLocal
    from app.models.inventory import Resource, ResourceEvent

    arn = lambda n: f"arn:aws:ec2:eu-west-1:123456789012:instance/i-life{n}-{uuid.uuid4().hex[:4]}"  # noqa: E731
    a = [arn(i) for i in range(4)]
    db = SessionLocal()
    try:
        acc = _account(db)
        scan = _scanner(db, acc)
        good = taxonomy
        scan([(x, good) for x in a])
        ids = {r.arn: r.id for r in db.query(Resource).filter(Resource.account_id == acc.id)}
        broken = {"Environment": good["Environment"]}
        scan([(x, broken) for x in a])
        assert all(len(_regressions(db, ids[x])) == 1 and _regressions(db, ids[x])[0].closed_at is None for x in a)

        third = scan([(a[0], good), (a[1], broken | {"Owner": good["Owner"]}), (a[3], broken)])  # a[2] gone
        fixed = _regressions(db, ids[a[0]])[0]
        closing = db.get(ResourceEvent, fixed.closed_by_event_id)
        assert fixed.close_cause == "fixed" and closing.kind == "fixed" and closing.scan_id == third
        assert _regressions(db, ids[a[1]])[0].closed_at is None  # partial correction: still open
        gone = _regressions(db, ids[a[2]])[0]
        assert gone.close_cause == "deleted" and db.get(ResourceEvent, gone.closed_by_event_id).kind == "deleted"
        assert _regressions(db, ids[a[3]])[0].closed_at is None

        rows = client.get("/api/reports/regressions", headers=auth_headers, params={"account_id": acc.id}).json()
        by_res = {r["resource"]["id"]: r for r in rows}
        assert by_res[ids[a[0]]]["close_cause"] == "fixed" and by_res[ids[a[0]]]["closed_at"]
        assert by_res[ids[a[1]]]["closed_at"] is None and by_res[ids[a[1]]]["reopened_count"] == 0
    finally:
        db.close()


def _broken_resource(db, acc, tags):
    """A resource that regressed (open regression event) with the given current tags."""
    from app.models.inventory import Resource, ResourceEvent
    from app.services import evaluation
    from app.services.rules_engine import evaluate

    rid = str(uuid.uuid4())
    res = Resource(id=rid, arn=f"arn:aws:ec2:eu-west-1:123456789012:instance/i-{rid[:8]}", account_id=acc.id,
                   region="eu-west-1", service="ec2", resource_type="ec2:instance", resource_id=f"i-{rid[:8]}",
                   tags_json=json.dumps(tags))
    evaluation.store(res, evaluate(_tax(), "ec2:instance", tags))
    reg = ResourceEvent(id=str(uuid.uuid4()), resource_id=rid, kind="regression",
                        at=datetime.now(timezone.utc) - timedelta(hours=2), before_tags_json=json.dumps(GOOD),
                        after_tags_json=json.dumps(tags), detail_json=json.dumps({"reason": "tags_changed"}))
    db.add_all([res, reg])
    db.commit()
    assert not res.compliant
    return rid, reg.id


def _proposal(db, rid, tags, changes):
    from app.models.remediation import Proposal

    prop = Proposal(id=str(uuid.uuid4()), resource_id=rid, arn="x", status="approved", source="rule",
                    changes_json=json.dumps(changes), before_tags_json=json.dumps(tags), decided_by="reviewer@example.com")
    db.add(prop)
    db.commit()
    return prop


def test_remediation_closes_rollback_reopens(client, monkeypatch, taxonomy):
    from app.database import SessionLocal
    from app.models.inventory import ResourceEvent
    from app.services import remediation_service as rs
    from app.services.rules_engine import apply_changes

    def execute(_db, res, changes, expected_before):
        current = json.loads(res.tags_json or "{}")
        return current, apply_changes(current, changes)

    monkeypatch.setattr(rs, "_execute", execute)
    good = taxonomy
    tags = {"Environment": good["Environment"], "Owner": good["Owner"]}
    rest = [k for k in good if k not in tags]
    db = SessionLocal()
    try:
        acc = _account(db)
        partial_rid, partial_reg = _broken_resource(db, acc, tags)
        rs.apply_proposal(db, _proposal(db, partial_rid, tags, [{"op": "set", "key": rest[0], "from": None, "to": good[rest[0]]}]),
                          "agent:nightly")
        db.expire_all()
        assert db.get(ResourceEvent, partial_reg).closed_at is None  # still non-compliant

        rid, reg_id = _broken_resource(db, acc, tags)
        prop = _proposal(db, rid, tags, [{"op": "set", "key": k, "from": None, "to": good[k]} for k in rest])
        rs.apply_proposal(db, prop, "agent:nightly")
        db.expire_all()
        reg = db.get(ResourceEvent, reg_id)
        closing = db.get(ResourceEvent, reg.closed_by_event_id)
        assert reg.close_cause == "remediated" and closing.kind == "remediated" and closing.actor == "agent:nightly"

        rs.rollback_proposal(db, prop, "ops@example.com")
        db.expire_all()
        reg = db.get(ResourceEvent, reg_id)
        assert reg.closed_at is None and reg.close_cause is None and reg.reopened_count == 1
    finally:
        db.close()


def test_purge_keeps_open_regressions(client, taxonomy):
    from app.database import SessionLocal
    from app.models.inventory import ResourceEvent
    from app.services import scanner

    old = datetime.now(timezone.utc) - timedelta(days=200)
    db = SessionLocal()
    try:
        acc = _account(db)
        rid, open_id = _broken_resource(db, acc, {"Owner": "team@acme.io"})
        closed = ResourceEvent(id=str(uuid.uuid4()), resource_id=rid, kind="regression", at=old, closed_at=old,
                               close_cause="fixed")
        closed_id = closed.id
        db.add(closed)
        db.get(ResourceEvent, open_id).at = old
        db.commit()
        scanner.purge_old_data(db)
        db.expire_all()
        assert db.get(ResourceEvent, open_id) is not None
        assert db.get(ResourceEvent, closed_id) is None
    finally:
        db.close()


def _backfill_module():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "app" / "migrations" / "versions" / "0018_regression_lifecycle.py"
    spec = importlib.util.spec_from_file_location("regression_lifecycle_0018", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_backfill_closes_history(client, taxonomy):
    from app.database import SessionLocal, engine
    from app.models.inventory import Resource, ResourceEvent

    t0 = datetime.now(timezone.utc) - timedelta(days=10)
    db = SessionLocal()
    try:
        acc = _account(db)

        def resource(compliant=False, deleted=False):
            rid = str(uuid.uuid4())
            db.add(Resource(id=rid, arn=f"arn:aws:ec2:eu-west-1:1:instance/i-{rid}", account_id=acc.id, compliant=compliant,
                            deleted_at=t0 + timedelta(days=5) if deleted else None))
            return rid

        def ev(rid, kind, day, reason=None):
            e = ResourceEvent(id=str(uuid.uuid4()), resource_id=rid, kind=kind, at=t0 + timedelta(days=day),
                              detail_json=json.dumps({"reason": reason} if reason else {}))
            db.add(e)
            return e.id

        fixed_r, remed_r, gone_r, open_r, twice_r = (resource(), resource(compliant=True), resource(deleted=True),
                                                     resource(), resource())
        db.flush()
        fixed_reg, fixed_ev = ev(fixed_r, "regression", 1, "tags_changed"), ev(fixed_r, "fixed", 2)
        remed_reg, remed_ev = ev(remed_r, "regression", 1, "tags_changed"), ev(remed_r, "remediated", 3)
        gone_reg = ev(gone_r, "regression", 1, "tags_changed")
        open_reg = ev(open_r, "regression", 1, "tags_changed")
        first, partial, done = ev(twice_r, "regression", 1, "tags_changed"), ev(twice_r, "remediated", 2), ev(twice_r, "remediated", 3)
        second = ev(twice_r, "regression", 4, "tags_changed")
        db.commit()
    finally:
        db.close()

    mod = _backfill_module()
    with engine.begin() as conn:
        counts = mod.backfill(conn)
    assert counts.get("fixed", 0) >= 1 and counts.get("remediated", 0) >= 2 and counts.get("deleted", 0) >= 1
    with engine.begin() as conn:
        assert mod.backfill(conn) == {}  # idempotent

    db = SessionLocal()
    try:
        get = lambda i: db.get(ResourceEvent, i)  # noqa: E731
        assert (get(fixed_reg).close_cause, get(fixed_reg).closed_by_event_id) == ("fixed", fixed_ev)
        assert (get(remed_reg).close_cause, get(remed_reg).closed_by_event_id) == ("remediated", remed_ev)
        assert get(gone_reg).close_cause == "deleted"
        assert get(open_reg).closed_at is None
        # The later regression proves the resource was compliant again: the last remediation closed the first one.
        assert (get(first).close_cause, get(first).closed_by_event_id) == ("remediated", done)
        assert partial != done and get(second).closed_at is None
    finally:
        db.close()


def _history(db, acc, now):
    """A: open for 120 days; B: closed 2 days ago by an owner via Terraform; C: closed yesterday by an agent;
    D: closed 60 days ago (out of a 7-day window). Returns {letter: regression id}."""
    from app.models.inventory import Resource, ResourceEvent

    out = {}
    for letter, opened, closed, cause, closing in (
        ("A", 120, None, None, None),
        ("B", 3, 2, "fixed", {"kind": "fixed", "tool": "terraform", "actor": "ci (role/deployer)", "actor_source": "cloudtrail"}),
        ("C", 2, 1, "remediated", {"kind": "remediated", "tool": "tagrail", "actor": "agent:nightly", "actor_source": "tagrail"}),
        ("D", 61, 60, "rescored", None),
    ):
        rid = str(uuid.uuid4())
        db.add(Resource(id=rid, arn=f"arn:aws:ec2:eu-west-1:1:instance/i-{letter}{rid}", account_id=acc.id,
                        resource_type="ec2:instance", name=f"res-{letter}", compliant=closed is not None))
        by = None
        if closing:
            by = ResourceEvent(id=str(uuid.uuid4()), resource_id=rid, at=now - timedelta(days=closed), **closing)
            db.add(by)
        reg = ResourceEvent(id=str(uuid.uuid4()), resource_id=rid, kind="regression", at=now - timedelta(days=opened),
                            actor="bob", tool="console", detail_json=json.dumps({"reason": "tags_changed"}),
                            closed_at=now - timedelta(days=closed) if closed is not None else None, close_cause=cause,
                            closed_by_event_id=by.id if by else None)
        db.add(reg)
        out[letter] = reg.id
    db.commit()
    return out


def test_lifecycle_api_window_filters_summary_csv(client, auth_headers):
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        acc = _account(db)
        acc_id = acc.id
        ids = _history(db, acc, datetime.now(timezone.utc))
    finally:
        db.close()
    h, base = auth_headers, {"account_id": acc_id, "days": 7}
    get = lambda **q: client.get("/api/reports/regressions", headers=h, params=base | q).json()  # noqa: E731

    rows = get(status="all")
    assert [r["id"] for r in rows] == [ids["A"], ids["C"], ids["B"]]  # open first (even 120 days old), then latest closure
    a, c, b = rows
    assert a["status"] == "open" and a["closure"] is None and a["days"] >= 119
    assert b["closure"]["closer"] == "iac" and b["closure"]["actor"] == "ci (role/deployer)" and b["days"] == 1.0
    assert c["closure"]["closer"] == "agent" and c["closure"]["cause"] == "remediated"
    assert [r["id"] for r in get(status="closed", closer="iac")] == [ids["B"]]
    assert [r["id"] for r in get(status="all", cause="remediated")] == [ids["C"]]
    assert [r["id"] for r in get(status="open")] == [ids["A"]]
    assert ids["D"] in [r["id"] for r in get(status="closed", days=90)]

    s = client.get("/api/reports/regressions/summary", headers=h, params=base).json()
    assert s["open"] == 1 and s["open_over_30d"] == 1 and s["closed"] == 2 and s["new"] == 2
    assert s["closed_by_cause"] == {"fixed": 1, "remediated": 1, "rescored": 0, "deleted": 0}
    assert s["by_closer"]["iac"] == 1 and s["by_closer"]["agent"] == 1 and s["share"]["tagrail"] == 50.0
    assert s["mttr_hours_median"] == 24.0

    csv_rows = client.get("/api/reports/regressions.csv", headers=h, params=base | {"status": "closed"}).text.splitlines()
    assert len(csv_rows) == 3 and "closer" in csv_rows[0] and ",iac," in csv_rows[2]
    assert client.get("/api/reports/regressions/summary").status_code == 401


def test_cloudtrail_attributes_who_fixed(client, monkeypatch):
    """The `fixed` events that closed a regression get their author; nothing found = unknown for good;
    a failed lookup stays pending and is retried at the next scan."""
    from app.database import SessionLocal
    from app.models.inventory import Resource, ResourceEvent
    from app.services import regression_report, scanner

    monkeypatch.setattr(scanner, "get_cached_session", lambda _acc: object())
    found = {"actor": "alice", "tool": "console", "event_name": "CreateTags", "event_time": "2026-11-06T10:00:00+00:00"}
    db = SessionLocal()
    try:
        acc = _account(db)
        now = datetime.now(timezone.utc)
        regs, answers = {}, {}
        for name, answer in (("tf", {"last_tag_change": found | {"tool": "terraform"}, "events": []}),
                             ("none", {"last_tag_change": None, "creator": {"actor": "x", "tool": "cli"}, "events": []}),
                             ("err", {"error": "ThrottlingException", "events": []})):
            rid = str(uuid.uuid4())
            arn = f"arn:aws:ec2:eu-west-1:1:instance/i-{name}{rid}"
            fix = ResourceEvent(id=str(uuid.uuid4()), resource_id=rid, kind="fixed", at=now)
            reg = ResourceEvent(id=str(uuid.uuid4()), resource_id=rid, kind="regression", at=now - timedelta(days=1),
                                closed_at=now, close_cause="fixed", closed_by_event_id=fix.id)
            db.add_all([Resource(id=rid, arn=arn, account_id=acc.id, region="eu-west-1", resource_id=f"i-{name}"), fix, reg])
            regs[name], answers[arn] = reg.id, answer
        db.commit()
        monkeypatch.setattr(scanner.attribution, "lookup", lambda _s, _a, _r, arn, _rid: answers[arn])

        todo = scanner._fixes_to_attribute(db, [], [acc.id])
        assert len(todo) == 3
        scanner._attribute_regressions(db, todo, 10, fixes=True)
        db.expire_all()
        closers = {r["id"]: r["closure"]["closer"] for r in regression_report.rows(db, status="all", account_id=acc.id)}
        assert closers == {regs["tf"]: "iac", regs["none"]: "unknown", regs["err"]: "pending"}
        assert [r for _, r in scanner._fixes_to_attribute(db, [], [acc.id])] == \
            [db.get(ResourceEvent, regs["err"]).resource_id]  # only the failed lookup is retried
    finally:
        db.close()


def test_cloudtrail_lookup_merges_name_forms_and_targets_regressed_keys(monkeypatch):
    """Tag APIs are indexed under the ARN only (logs, lambda): every name form is queried. The culprit is the tag change
    that touched the regressed keys; a CreateLogStream never stands for who removed a tag."""
    from app.services import attribution

    arn = "arn:aws:logs:eu-west-1:111122223333:log-group:/aws/app/x"

    def ev(eid, name, at, actor, ua, req=None):
        return {"EventId": eid, "EventName": name, "EventTime": datetime.fromisoformat(at), "CloudTrailEvent": json.dumps({
            "userIdentity": {"type": "AssumedRole", "arn": f"arn:aws:sts::1:assumed-role/{actor}/s"},
            "userAgent": ua, "requestParameters": req or {}, "readOnly": False})}

    by_name = {
        "/aws/app/x": [ev("1", "CreateLogStream", "2026-11-06T10:00:00+00:00", "ecs-task", "aws-sdk-java"),
                       ev("2", "PutRetentionPolicy", "2026-10-20T10:00:00+00:00", "ops", "aws-cli/2")],
        arn: [ev("3", "TagResource", "2026-11-05T10:00:00+00:00", "custodian", "c7n/0.9", {"tags": {"FINOPS": "x"}}),
              ev("4", "UntagResource", "2026-10-27T11:40:00+00:00", "deployer", "HashiCorp/1.0 Terraform/1.12.1",
                 {"tagKeys": ["ApplicationId", "CostCenter"]})],
    }

    class FakeTrail:
        def lookup_events(self, LookupAttributes, **_kw):
            return {"Events": by_name.get(LookupAttributes[0]["AttributeValue"], [])}

    monkeypatch.setattr(attribution, "aws_client", lambda *_a, **_k: FakeTrail())
    info = attribution.lookup(None, None, "eu-west-1", arn, "/aws/app/x")
    assert [e["event_name"] for e in info["tag_changes"]] == ["TagResource", "UntagResource"]

    culprit = attribution.explain({"reason": "tags_changed", "removed_keys": ["ApplicationId"]}, info)
    assert culprit["actor"] == "s (role/deployer)" and culprit["tool"] == "terraform"
    assert attribution.explain({"reason": "tags_changed", "removed_keys": ["Owner"]}, info) == {}  # FINOPS only
    # Same scan window: a tagger rewrote its own marker while the owner key vanished → the marker change is no culprit.
    assert attribution.explain({"reason": "tags_changed", "removed_keys": ["Owner"], "changed_keys": ["FINOPS"],
                                "new_violations": ["Owner"]}, info) == {}
    unknown = dict(info["tag_changes"][0], changed_keys=[], actor="ops")
    assert attribution.explain({"reason": "tags_changed", "removed_keys": ["Owner"]},
                               {"tag_changes": [info["tag_changes"][0], unknown]})["actor"] == "ops"
    no_tags = {"tag_changes": [], "last_tag_change": None, "creator": info["creator"]}
    assert attribution.explain({"reason": "tags_changed", "removed_keys": ["Owner"]}, no_tags) == {}
