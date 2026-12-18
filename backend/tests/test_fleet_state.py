"""Fleet state: a targeted scan only moves its own account in the whole-fleet views."""
import json
import uuid
from datetime import datetime, timedelta, timezone

T0 = datetime(2020, 3, 1, 6, tzinfo=timezone.utc)
T1 = datetime(2021, 6, 1, 6, tzinfo=timezone.utc)  # compare test: no other scan in its window


def _accounts(db, n, **kw):
    from app.models.account import Account

    accs = [Account(id=str(uuid.uuid4()), name=f"fleet-{i}-{uuid.uuid4().hex[:4]}", **kw) for i in range(n)]
    db.add_all(accs)
    return accs


def _scan(db, at, accs: dict, ids=None, status="success"):
    from app.models.inventory import ScanRun

    s = ScanRun(id=str(uuid.uuid4()), status=status, started_at=at, finished_at=at + timedelta(minutes=5),
                account_ids_json=json.dumps(ids or []),
                by_account_json=json.dumps({a.id: {"name": a.name, "total": t, "compliant": c, "score": sc}
                                            for a, (t, c, sc) in accs.items()}),
                by_slice_json=json.dumps({f"{a.id}|ec2:instance": [t, c, sc * t, 0, 1] for a, (t, c, sc) in accs.items()}))
    db.add(s)
    return s


def test_daily_states_carry_forward_and_partial_failure(client):
    from app.database import SessionLocal
    from app.services import fleet_state

    db = SessionLocal()
    try:
        a1, a2 = _accounts(db, 2)
        _scan(db, T0, {a1: (100, 80, 90.0), a2: (200, 100, 70.0)})
        _scan(db, T0 + timedelta(days=1), {a1: (110, 99, 95.0)}, ids=[a1.id])  # targeted: a1 only
        # Partial scan on both accounts that failed on a1: a1 keeps its previous scan.
        _scan(db, T0 + timedelta(days=2), {a2: (210, 120, 72.0)}, ids=[a1.id, a2.id], status="partial")
        db.commit()
        days = fleet_state.daily_states(db, T0 - timedelta(days=1), {a1.id, a2.id})
        d1, d2, d3 = (days[(T0 + timedelta(days=i)).date().isoformat()] for i in range(3))
        assert fleet_state.aggregate(d1)["total"] == 300
        agg = fleet_state.aggregate(d2)
        assert (agg["total"], agg["compliant"], agg["covered"]) == (310, 199, 2)
        assert agg["score"] == round((110 * 95.0 + 200 * 70.0) / 310, 1)
        assert fleet_state.aggregate(d3)["total"] == 320 and d3[a1.id].acc["total"] == 110
        typed = fleet_state.aggregate(d2, "ec2:instance")
        assert typed["total"] == 310 and typed["iac_rate"] == 0.0
        assert fleet_state.aggregate(d2, "s3:bucket") is None
    finally:
        db.close()


def test_scope_kind():
    from app.services.fleet_state import scope_kind

    assert scope_kind([], {"a", "b"}) == "full"
    assert scope_kind(["a", "b"], {"a", "b"}) == "full"
    assert scope_kind(["a"], {"a", "b"}) == "targeted"


def test_freshness_stale_and_never(client):
    from app.database import SessionLocal
    from app.services import fleet_state

    now = datetime(2031, 1, 10, tzinfo=timezone.utc)
    db = SessionLocal()
    try:
        late, fresh, never = _accounts(db, 3)
        late.last_scan_at = now - timedelta(days=3)
        fresh.last_scan_at = now - timedelta(hours=1)
        db.commit()
        f = fleet_state.freshness(db, now=now)
        assert late.id in {x["account_id"] for x in f["stale"]}
        assert fresh.id not in {x["account_id"] for x in f["stale"]}
        assert never.id in {x["account_id"] for x in f["never"]}
        one = fleet_state.freshness(db, late.id, now=now)
        assert (one["accounts"], one["covered"], one["oldest"]["account_id"]) == (1, 1, late.id)
    finally:
        db.close()


def test_trends_and_overview_expose_fleet(client, auth_headers):
    pts = client.get("/api/reports/trends?days=30", headers=auth_headers).json()
    assert all("coverage" in p for p in pts if p.get("total") is not None)
    ov = client.get("/api/reports/overview", headers=auth_headers).json()
    assert {"accounts", "covered", "oldest", "stale", "never", "stale_hours"} <= set(ov["fleet"])


def test_compare_fleet_per_account_windows(client, auth_headers):
    from app.database import SessionLocal
    from app.models.inventory import Resource, ResourceEvent

    db = SessionLocal()
    try:
        a1, a2 = _accounts(db, 2)
        s1 = _scan(db, T1, {a1: (10, 10, 100.0), a2: (20, 10, 60.0)})
        s2 = _scan(db, T1 + timedelta(days=1), {a1: (11, 9, 90.0)}, ids=[a1.id])

        def res(acc):
            r = Resource(id=str(uuid.uuid4()), arn=f"arn:aws:ec2:eu-west-1:1:instance/fleet-{uuid.uuid4().hex}",
                         account_id=acc.id, resource_type="ec2:instance", name="r")
            db.add(r)
            return r

        r1, r2, r3 = res(a1), res(a1), res(a2)
        (a3,) = _accounts(db, 1)
        _scan(db, T1 + timedelta(hours=12), {a3: (5, 5, 100.0)}, ids=[a3.id])  # joins the fleet within the window
        db.add_all([
            ResourceEvent(resource_id=r1.id, scan_id=s2.id, kind="regression", at=s2.started_at + timedelta(minutes=1),
                          detail_json=json.dumps({"new_violations": ["Owner"]})),
            ResourceEvent(resource_id=r2.id, scan_id=s2.id, kind="discovered", at=s2.started_at + timedelta(minutes=1),
                          detail_json=json.dumps({"compliant": True, "violations": []})),
            # Not a1's business: a2 was not rescanned, its events in s2 must never be counted.
            ResourceEvent(resource_id=r3.id, scan_id=s2.id, kind="regression", at=s2.started_at + timedelta(minutes=2),
                          detail_json=json.dumps({"new_violations": ["Owner"]})),
        ])
        db.commit()
        ids = a1.id, a2.id, s1.id, s2.id
    finally:
        db.close()

    h = auth_headers
    params = {"basis": "fleet", "at_from": (T1 + timedelta(hours=6)).isoformat(), "at_to": (T1 + timedelta(days=1, hours=6)).isoformat()}
    d = client.get("/api/scans/compare", headers=h, params=params).json()
    assert d["basis"] == "fleet" and not d["empty"]
    rows = {r["id"]: r for r in d["by_account"]}
    assert set(rows) == {ids[0], ids[1]}
    r1, r2 = rows[ids[0]], rows[ids[1]]
    assert (r1["scan_a"]["id"], r1["scan_b"]["id"], r1["not_rescanned"]) == (ids[2], ids[3], False)
    assert r2["not_rescanned"] and r2["flow"]["regression"] == 0 and d["scope"]["not_rescanned"] == [ids[1]]
    assert d["flow"]["regression"] == 1 and d["flow"]["discovered"] == 1
    assert sum(r["b"]["total"] for r in d["by_account"]) == d["totals"]["b"]["total"] == 31
    assert sum(r["flow"]["regression"] for r in d["by_account"]) == d["flow"]["regression"]
    items = client.get("/api/scans/compare/items", headers=h, params={**params, "kind": "regression"}).json()
    assert items["total"] == d["net"]["regression"] == 1
    one = client.get("/api/scans/compare", headers=h, params={**params, "account_id": ids[0]}).json()
    assert one["breakdown"]["by_dimension"][0]["key"] == "Owner"

    # Cascade: joined account as a step; events without state (older than migration 0019) leave the change to `other`.
    x = client.get("/api/scans/compare", headers=h, params={**params, "explain": 1}).json()
    c = x["cascade"]
    assert (c["a"]["total"], c["b"]["total"]) == (30, 36)
    assert abs(sum(s["d_rate"] for s in c["steps"]) - (c["b"]["rate"] - c["a"]["rate"])) < 1e-3
    steps = {s["kind"]: s for s in c["steps"]}
    assert set(steps) == {"accounts_in", "other"}
    assert (steps["accounts_in"]["events"], steps["accounts_in"]["d_total"], steps["accounts_in"]["d_compliant"]) == (1, 5, 5)
    assert (steps["other"]["events"], steps["other"]["d_total"], steps["other"]["d_compliant"]) == (2, 1, -1)
    per = {r["id"]: r["cascade"] for r in x["by_account"]}
    assert per[ids[1]]["steps"] == [] and [s["kind"] for s in per[ids[0]]["steps"]] == ["other"]
    assert "cascade" not in d

    bad = client.get("/api/scans/compare", headers=h, params={**params, "at_from": params["at_to"]})
    assert bad.status_code == 422
    empty = client.get("/api/scans/compare", headers=h,
                       params={"basis": "fleet", "at_from": "2019-01-01T00:00:00Z", "at_to": "2019-01-02T00:00:00Z"}).json()
    assert empty["empty"] is True
    scans = {s["id"]: s for s in client.get("/api/scans?limit=200", headers=h).json()}
    if ids[3] in scans:
        assert scans[ids[3]]["scope_kind"] == "targeted" and scans[ids[3]]["scope_accounts"][0]["id"] == ids[0]
