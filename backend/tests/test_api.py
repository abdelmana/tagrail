import json
import uuid
from datetime import datetime, timezone


def test_requires_auth(client):
    assert client.get("/api/reports/overview").status_code == 401


def test_concurrent_sessions_and_rotation(client):
    creds = {"username": "admin@test.local", "password": "Admin-Test-123"}
    a = client.post("/api/auth/login", json=creds).json()["refresh_token"]
    b = client.post("/api/auth/login", json=creds).json()["refresh_token"]
    assert client.post("/api/auth/refresh", json={"refresh_token": a}).status_code == 200
    assert client.post("/api/auth/refresh", json={"refresh_token": a}).status_code == 401  # rotated
    assert client.post("/api/auth/refresh", json={"refresh_token": b}).status_code == 200


def test_roles_share_permissions(client, auth_headers):
    roles = {r["name"]: {p["key"] for p in r["permissions"]} for r in client.get("/api/roles", headers=auth_headers).json()["roles"]}
    assert "inventory:read" in roles["super_admin"] and "inventory:read" in roles["viewer"]
    assert "inventory:scan" in roles["operator"] and "inventory:scan" in roles["admin"]
    assert "users:write" not in roles["operator"]


def test_taxonomy_flow(client, auth_headers):
    h = auth_headers
    r = client.post("/api/taxonomy/templates/aws-baseline/apply", headers=h)
    assert r.status_code == 200, r.text
    tax = client.get("/api/taxonomy", headers=h).json()
    keys = {d["key"] for d in tax["dimensions"]}
    assert {"Environment", "Owner", "Application", "CostCenter"} <= keys

    env = next(d for d in tax["dimensions"] if d["key"] == "Environment")
    values = client.get(f"/api/taxonomy/dimensions/{env['id']}/values", headers=h).json()
    assert values["total"] >= 5

    r = client.post("/api/taxonomy/evaluate", headers=h, json={
        "resource_type": "ec2:instance", "tags": {"env": "PRD", "Owner": "a@b.io", "Application": "x", "CostCenter": "1"},
    })
    body = r.json()
    assert not body["compliant"]
    assert any(f["key"] == "Environment" and f["to"] == "prod" for f in body["fixes"])

    r = client.post("/api/taxonomy/dimensions", headers=h, json={"key": "aws:bad"})
    assert r.status_code == 422
    r = client.post("/api/taxonomy/rules", headers=h, json={"name": "x", "kind": "equals", "config": {}})
    assert r.status_code == 422


def test_connector_ssrf_blocked(client, auth_headers):
    tax = client.get("/api/taxonomy", headers=auth_headers).json()
    dim_id = tax["dimensions"][0]["id"]
    r = client.post("/api/taxonomy/connectors", headers=auth_headers, json={
        "name": "local", "dimension_id": dim_id, "url": "http://127.0.0.1:8000/secret",
    })
    assert r.status_code == 422


def _ensure_dimension(client, headers, key: str) -> None:
    """The copilot only writes referential keys: make sure a free-text, optional dimension exists."""
    from app.database import SessionLocal
    from app.models.taxonomy import TagDimension

    with SessionLocal() as db:
        exists = db.query(TagDimension).filter(TagDimension.key == key).count()
    if not exists:
        r = client.post("/api/taxonomy/dimensions", headers=headers, json={"key": key, "required": False, "severity": "low"})
        assert r.status_code in (200, 201), r.text


def _insert_resource(tags: dict) -> str:
    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.services.rules_engine import evaluate
    from app.services.taxonomy_service import load_taxonomy

    db = SessionLocal()
    try:
        ev = evaluate(load_taxonomy(db), "ec2:instance", tags)
        rid = str(uuid.uuid4())
        db.add(Resource(
            id=rid, arn=f"arn:aws:ec2:eu-west-1:123456789012:instance/i-{rid[:8]}", region="eu-west-1",
            service="ec2", resource_type="ec2:instance", resource_id=f"i-{rid[:8]}", name="web-1",
            tags_json=json.dumps(tags), compliant=ev.compliant, score=ev.score,
            violations_json=json.dumps([v.to_dict() for v in ev.violations]),
            violation_keys="," + ",".join(sorted({v.key for v in ev.violations})) + ",",
        ))
        db.commit()
        return rid
    finally:
        db.close()


def test_inventory_and_remediation(client, auth_headers):
    h = auth_headers
    rid = _insert_resource({"env": "PRD", "Owner": "Team@Acme.io"})
    items = client.get("/api/inventory/resources?compliant=false", headers=h).json()["items"]
    assert any(i["id"] == rid for i in items)
    detail = client.get(f"/api/inventory/resources/{rid}", headers=h).json()
    assert detail["resource"]["violations"]

    r = client.post("/api/remediation/generate", headers=h, json={"resource_ids": [rid], "use_ai": False})
    assert r.status_code == 200, r.text
    prop = r.json()["items"][0]
    assert prop["source"] == "rule" and prop["status"] == "pending"
    assert {c["key"] for c in prop["changes"]} >= {"Environment", "Owner"}

    r = client.post("/api/remediation/proposals", headers=h, json={
        "resource_id": rid, "changes": [{"key": "Environment", "to": "banana"}],
    })
    assert r.status_code == 422

    r = client.post(f"/api/remediation/proposals/{prop['id']}/approve", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "approved"

    facets = client.get("/api/reports/overview", headers=h).json()["facets"]
    assert any(f["value"] == "ec2:instance" for f in facets["resource_types"])

    r = client.post(f"/api/inventory/resources/{rid}/waive", headers=h, json={"reason": "legacy box"})
    assert r.json()["waived"] is True
    w = client.get("/api/inventory/waivers", headers=h).json()
    group = next(g for g in w["types"] if g["resource_type"] == "ec2:instance")
    assert group["user"] >= 1 and {"reason": "legacy box", "count": 1} in group["reasons"]
    ws = client.get("/api/inventory/waivers/resources?resource_type=ec2:instance&reason=legacy box", headers=h).json()
    assert ws["total"] == 1 and ws["items"][0]["id"] == rid and ws["items"][0]["waiver_reason"] == "legacy box"
    from app.services.waivers import reason_key
    assert reason_key("Not taggable on AWS: arn:aws:s3:::b1 (Request ID: 3f2a9c1d8e7b6a5f4c3d)") == \
        reason_key("Not taggable on AWS: arn:aws:s3:::b2 (Request ID: 0a1b2c3d4e5f6a7b8c9d)")

    ov = client.get("/api/reports/overview", headers=h).json()
    assert ov["kpis"]["waived"] >= 1
    scoped = client.get("/api/reports/overview?resource_type=s3:bucket", headers=h).json()
    assert scoped["kpis"]["waived"] == 0 and scoped["filters"]["resource_type"] == "s3:bucket"
    assert client.get("/api/reports/trends?resource_type=s3:bucket", headers=h).json() == []
    from app.database import SessionLocal
    from app.models.inventory import ResourceEvent

    db = SessionLocal()
    try:
        db.add(ResourceEvent(resource_id=rid, kind="remediated", actor="tester"))
        db.commit()
    finally:
        db.close()
    today = client.get("/api/reports/trends?resource_type=ec2:instance", headers=h).json()
    assert today and today[-1]["remediated"] >= 1  # Tagrail fixes count even without a scan in between
    audit = client.get("/api/audit?action=remediation", headers=h).json()
    assert audit["total"] >= 2


def test_deactivated_dimension_leaves_scope(client, auth_headers):
    h = auth_headers
    rid = _insert_resource({"Environment": "prod"})
    owner = next(d for d in client.get("/api/taxonomy", headers=h).json()["dimensions"] if d["key"] == "Owner")
    body = {k: v for k, v in owner.items() if k not in ("id", "value_count")}
    try:
        r = client.put(f"/api/taxonomy/dimensions/{owner['id']}", headers=h, json=body | {"is_active": False})
        assert r.status_code == 200, r.text
        assert r.json()["reevaluated"]["total"] >= 1
        res = client.get(f"/api/inventory/resources/{rid}", headers=h).json()["resource"]
        assert "Owner" not in {v["key"] for v in res["violations"]}
        top = client.get("/api/reports/overview", headers=h).json()["top_violations"]
        assert all(v["key"] != "Owner" for v in top)

        r = client.put(f"/api/taxonomy/dimensions/{owner['id']}", headers=h,
                       json=body | {"enforcement": "presence"})
        assert r.status_code == 200 and r.json()["enforcement"] == "presence"
    finally:
        client.put(f"/api/taxonomy/dimensions/{owner['id']}", headers=h, json=body)


def test_regression_semantics(client, auth_headers):
    """Discovery is never a regression; compliant→broken or a reverted Tagrail fix is."""
    from datetime import datetime, timezone

    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource, ResourceEvent, ScanRun
    from app.models.remediation import Proposal
    from app.services import scanner
    from app.services.settings_service import get_platform_settings
    from app.services.taxonomy_service import load_taxonomy

    good = {"Environment": "prod", "Owner": "team@acme.io", "Application": "web", "CostCenter": "CC1"}
    arn = lambda n: f"arn:aws:ec2:eu-west-1:123456789012:instance/i-reg{n}"  # noqa: E731
    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"reg-{uuid.uuid4().hex[:6]}", last_scan_at=datetime.now(timezone.utc))
        db.add(acc)
        db.commit()
        tax, settings = load_taxonomy(db), get_platform_settings(db)

        def scan(items):
            s = ScanRun(id=str(uuid.uuid4()))
            db.add(s)
            db.commit()
            agg = {"total": 0, "compliant": 0, "score_sum": 0, "discovered": 0, "fixed": 0,
                   "by_account": {}, "by_service": {}, "by_dimension": {}, "by_slice": {}}
            regs: list = []
            scanner._persist_account(db, s, tax, settings, acc, {"regions": {"eu-west-1": items}}, agg, regs)
            return {db.get(ResourceEvent, e).resource_id: db.get(ResourceEvent, e).detail["reason"] for e, _ in regs}

        assert scan([(arn(1), {"Environment": "prod"}), (arn(2), good), (arn(3), {"Environment": "prod"})]) == {}
        ids = {r.arn: r.id for r in db.query(Resource).filter(Resource.account_id == acc.id)}
        db.add(Proposal(resource_id=ids[arn(3)], arn=arn(3), source="rule", status="applied",
                        changes_json=json.dumps([{"op": "set", "key": "Owner", "to": "team@acme.io"}])))
        db.commit()
        regs = scan([
            (arn(1), {"Environment": "zzz"}),                            # new violation, never compliant nor fixed
            (arn(2), {"Environment": "prod"}),                           # was compliant
            (arn(3), {"Environment": "prod", "Owner": "team@acme.io"}),  # Tagrail fixed Owner (others still missing)
        ])
        assert regs == {ids[arn(2)]: "tags_changed"}
        regs = scan([(arn(1), {"Environment": "zzz"}), (arn(2), {"Environment": "prod"}), (arn(3), {"Environment": "prod"})])
        assert regs == {ids[arn(3)]: "tagrail_fix_reverted"}
    finally:
        db.close()


def test_scan_changes_groups_and_rotation(client, auth_headers):
    """Per-scan creations / deletions: grouped by type, balanced churn flagged as rotation, non-compliant first."""
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource, ResourceEvent, ScanRun

    good = {"Environment": "prod", "Owner": "team@acme.io", "Application": "web", "CostCenter": "CC1"}
    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"chg-{uuid.uuid4().hex[:6]}")
        scan = ScanRun(id=str(uuid.uuid4()))
        db.add_all([acc, scan])

        def ev(kind, rtype, n, compliant=True):
            rid = str(uuid.uuid4())
            db.add(Resource(id=rid, arn=f"arn:aws:ec2:eu-west-1:123456789012:{rtype}/chg-{rid}", account_id=acc.id,
                            resource_type=f"ec2:{rtype}", name=f"{rtype}-{n}", tags_json=json.dumps(good)))
            db.add(ResourceEvent(resource_id=rid, scan_id=scan.id, kind=kind,
                                 detail_json=json.dumps({"compliant": compliant, "violations": [] if compliant else ["Owner"]}
                                                        if kind == "discovered" else {})))

        for n in range(12):
            ev("discovered", "snapshot", n)
        for n in range(11):
            ev("deleted", "snapshot", n)
        ev("discovered", "instance", 0, compliant=False)
        ev("discovered", "instance", 1)
        ev("deleted", "volume", 0)
        db.commit()
        scan_id = scan.id
    finally:
        db.close()

    h = auth_headers
    assert client.get(f"/api/scans/{scan_id}", headers=h).json()["deleted"] == 12
    disc = client.get(f"/api/scans/{scan_id}/changes?kind=discovered", headers=h).json()
    assert disc["total"] == 14
    assert [(g["resource_type"], g["count"], g["rotation"], g["non_compliant"]) for g in disc["groups"]] == [
        ("ec2:instance", 2, False, 1), ("ec2:snapshot", 12, True, 0)]
    assert [i["name"] for i in disc["items"]] == ["instance-0"]  # to review: non-compliant at discovery
    assert disc["items"][0]["violations"] == ["Owner"]
    dele = client.get(f"/api/scans/{scan_id}/changes?kind=deleted", headers=h).json()
    assert [g["resource_type"] for g in dele["groups"]] == ["ec2:volume", "ec2:snapshot"] and dele["items"] == []
    some = client.get(f"/api/scans/{scan_id}/changes?kind=deleted&resource_type=ec2:snapshot&limit=5", headers=h).json()
    assert len(some["items"]) == 5 and some["groups"][1]["count"] == 11
    assert client.get("/api/scans/nope/changes", headers=h).status_code == 404
    assert client.get(f"/api/scans/{scan_id}/changes").status_code == 401


def test_scan_compare_window_scope_and_net(client, auth_headers):
    """A → B aggregates every scan of the window, on the accounts both scans covered; net collapses per resource."""
    from datetime import datetime, timedelta, timezone

    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource, ResourceEvent, ScanRun

    t0 = datetime(2030, 1, 1, tzinfo=timezone.utc)
    db = SessionLocal()
    try:
        a1, a2 = (Account(id=str(uuid.uuid4()), name=f"cmp-{n}-{uuid.uuid4().hex[:4]}") for n in (1, 2))
        db.add_all([a1, a2])
        both = lambda s1, s2: json.dumps({a1.id: {"name": a1.name, "total": 10, "compliant": 10 - s1, "score": 90.0 - s1},  # noqa: E731
                                          a2.id: {"name": a2.name, "total": 30, "compliant": 30 - s2, "score": 80.0}})
        scans = [ScanRun(id=str(uuid.uuid4()), status="success", started_at=t0 + timedelta(hours=h),
                         finished_at=t0 + timedelta(hours=h, minutes=5), by_account_json=both(h, h)) for h in range(3)]
        agent = ScanRun(id=str(uuid.uuid4()), status="success", started_at=t0 + timedelta(minutes=30),
                        finished_at=t0 + timedelta(minutes=35), account_ids_json=json.dumps([a1.id]),
                        by_account_json=json.dumps({a1.id: {"name": a1.name, "total": 10, "compliant": 9, "score": 89.0}}))
        db.add_all([*scans, agent])
        A, B, C = scans

        def res(acc):
            r = Resource(id=str(uuid.uuid4()), arn=f"arn:aws:ec2:eu-west-1:1:instance/cmp-{uuid.uuid4().hex}",
                         account_id=acc.id, resource_type="ec2:instance", name="r")
            db.add(r)
            return r

        def ev(r, scan, kind, minutes=1, **detail):
            db.add(ResourceEvent(resource_id=r.id, scan_id=scan.id, kind=kind, at=scan.started_at + timedelta(minutes=minutes),
                                 detail_json=json.dumps(detail)))

        r1, r2, r3, r4, r5 = res(a1), res(a1), res(a2), res(a2), res(a1)
        ev(r1, B, "regression", new_violations=["Owner"])           # A→B: regression
        ev(r1, C, "fixed")                                            # B→C: fixed  ⇒ A→C net: resolved in window
        ev(r2, B, "discovered", compliant=False, violations=["Owner"])
        ev(r2, C, "deleted")                                          # A→C net: ephemeral
        ev(r3, B, "deleted")
        ev(r4, C, "regression", new_violations=["CostCenter"])
        ev(r5, agent, "regression", new_violations=["Owner"])        # agent scan in the window, a1 only
        db.commit()
        ids = A.id, B.id, C.id
    finally:
        db.close()

    h = auth_headers
    get = lambda f, t, **q: client.get("/api/scans/compare", headers=h, params={"from": f, "to": t, **q}).json()  # noqa: E731
    ab, bc, ac = get(ids[0], ids[1]), get(ids[1], ids[2]), get(ids[0], ids[2])
    for k in ("discovered", "deleted", "regression", "fixed"):
        assert ac["flow"][k] == ab["flow"][k] + bc["flow"][k], k
    assert ab["flow"]["regression"] == 2 and ab["net"]["regression"] == 2  # r1 + r5 (agent scan counted)
    assert ac["net"]["regression"] == 2 and ac["net"]["resolved_in_window"] == 1 and ac["net"]["ephemeral"] == 1
    assert ac["net"]["discovered"] == 0 and ac["net"]["deleted"] == 1  # r3
    acc = {a["name"].split("-")[1]: a for a in ac["by_account"]}
    assert acc["1"]["net"]["regression"] == 1 and acc["2"]["net"]["regression"] == 1
    assert acc["1"]["a"]["compliant"] == 10 and acc["1"]["b"]["compliant"] == 8
    assert ac["totals"]["b"]["total"] == 40 and ac["scope"]["accounts"] == 2 and not ac["scope"]["partial_overlap"]
    one = get(ids[0], ids[2], account_id=acc["2"]["id"])
    assert one["breakdown"]["by_dimension"][0]["key"] == "CostCenter"
    items = client.get("/api/scans/compare/items", headers=h,
                       params={"from": ids[0], "to": ids[2], "kind": "regression", "account_id": acc["1"]["id"]}).json()
    assert items["total"] == 1 and items["items"][0]["violations"] == ["Owner"]
    assert {k: items["items"][0][k] for k in ("revertable", "restore")} == {"revertable": False, "restore": None}
    flow = client.get("/api/scans/compare/items", headers=h,
                      params={"from": ids[0], "to": ids[2], "kind": "regression", "net": "false"}).json()
    assert flow["total"] == 3
    assert client.get("/api/scans/compare", headers=h, params={"from": ids[2], "to": ids[0]}).status_code == 422
    assert client.get("/api/scans/compare", headers=h, params={"from": "nope", "to": ids[0]}).status_code == 404
    assert client.get("/api/scans/compare", headers=h).json()["to"] is not None  # defaults: latest vs previous


def test_apply_many_parallel_per_account(client, auth_headers, monkeypatch):
    import threading
    import time

    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import remediation_service as rs

    db = SessionLocal()
    try:
        accounts = [Account(id=str(uuid.uuid4()), name=f"par-{uuid.uuid4().hex[:6]}") for _ in range(3)]
        db.add_all(accounts)
        pids = []
        for a in accounts:
            for n in range(2):
                rid = str(uuid.uuid4())
                db.add(Resource(id=rid, arn=f"arn:aws:s3:::par-{rid}", account_id=a.id, resource_type="s3:bucket"))
                p = Proposal(resource_id=rid, arn=f"arn:aws:s3:::par-{rid}", source="rule", status="approved",
                             changes_json="[]")
                db.add(p)
                db.flush()
                pids.append(p.id)
        db.commit()

        active, peak, lock, seen = 0, 0, threading.Lock(), {}

        def fake_apply(s, prop, actor, auto_approve=False, defer_access_denied=False):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                seen.setdefault(s.get(Resource, prop.resource_id).account_id, set()).add(threading.current_thread().name)
            time.sleep(0.2)
            with lock:
                active -= 1
            if prop.arn.endswith(pids[0][-1]):
                raise rs.RemediationError(502, "boom")
            return prop

        monkeypatch.setattr(rs, "apply_proposal", fake_apply)
        calls = []
        out = rs.apply_many(db, pids, "tester", max_parallel=3, progress=lambda d, ok, ko: calls.append(d))
        assert out["applied"] + out["failed"] == 6 and out["accounts"] == 3
        assert peak == 3  # one worker per account, all accounts at once
        assert all(len(threads) == 1 for threads in seen.values())  # sequential inside an account
        assert calls == [1, 2, 3, 4, 5, 6]
    finally:
        db.close()


def test_scan_collects_regions_in_parallel(monkeypatch):
    import threading
    import time

    from app.models.account import Account
    from app.services import scanner

    acc = Account(id="x", name="regions", scan_regions="eu-west-1,eu-west-3,us-east-1,eu-central-1")
    active, peak, lock = 0, 0, threading.Lock()

    def fake_collect(session, account, region, report=None):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.15)
        with lock:
            active -= 1
        if region == "us-east-1":
            raise RuntimeError("denied")
        return [(f"arn:aws:s3:::b-{region}", {})]

    monkeypatch.setattr(scanner, "get_cached_session", lambda a: object())
    monkeypatch.setattr(scanner, "_collect_tagging_api", fake_collect)
    out = scanner._collect_account(acc)
    assert peak == 3 or peak == 4
    assert list(out["regions"]) == [r for r in acc.regions if r != "us-east-1"]  # configured order kept
    assert out["errors"][0]["region"] == "us-east-1"


def test_scan_progress_math():
    from types import SimpleNamespace

    import app.main  # noqa: F401  (configures all ORM mappers)
    from app.models.account import Account
    from app.services.scan_progress import ScanProgress

    accs = [Account(id="a1", name="one", scan_regions="eu-west-1,us-east-1"), Account(id="a2", name="two", scan_regions="eu-west-1")]
    p = ScanProgress(SimpleNamespace(id="s"), accs, True, {"pages": {"a1|eu-west-1|tags": 10}, "durations": [100.0]})
    seen = []
    p.phase("prepare", "done")
    p.phase("collect", "running")
    seen.append(p.snapshot()["percent"])
    p.account_started("a1")
    for n in range(1, 15):  # more pages than expected: never reaches 100 while running
        p.lane("a1", "eu-west-1", "tags", "r", n, n * 100)
        seen.append(p.snapshot()["percent"])
    p.lane("a1", "eu-west-1", "tags", "d")
    p.lane("a1", "us-east-1", "tags", "e", error="AccessDeniedException: not authorized")
    p.account_started("a2")
    p.account_collected("a2", False, "ExpiredToken: the security token included in the request is expired")
    p.account_collected("a1", True)
    p.account_done("a1", {"resources": 1400, "compliant": 700, "score_sum": 70000.0, "regressions": 0}, [])
    snap = p.snapshot()
    seen.append(snap["percent"])
    assert seen == sorted(seen) and max(seen) <= 99
    assert {e["cause"] for e in snap["errors"]} == {"AccessDenied", "AssumeRole"}
    assert snap["counters"]["pages"] == 14 and snap["counters"]["items_raw"] == 1400
    assert snap["counters"]["score_provisional"] == 50.0 and snap["eta_s"] is not None
    assert snap["accounts"][0]["status"] == "partial" and snap["accounts"][1]["status"] == "failed"
    assert p.snapshot("success")["percent"] == 100


def test_scan_center_endpoints(client, auth_headers, monkeypatch):
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import ScanRun
    from app.services import scanner

    def fake_collect(session, account, region, report=None):
        items = [(f"arn:aws:s3:::scan-center-{region}-{i}", {"Environment": "prod"}) for i in range(3)]
        if report:
            report(1, len(items))
        return items

    monkeypatch.setattr(scanner, "get_cached_session", lambda a: object())
    monkeypatch.setattr(scanner, "_collect_tagging_api", fake_collect)
    monkeypatch.setattr(scanner, "_collect_links", lambda s, a, r, report=None: {})
    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"sc-{uuid.uuid4().hex[:6]}", scan_regions="eu-west-1,eu-west-3")
        db.add(acc)
        scan = ScanRun(id=str(uuid.uuid4()), account_ids_json=json.dumps([acc.id]))
        db.add(scan)
        db.commit()
        scan_id, acc_id = scan.id, acc.id
    finally:
        db.close()
    scanner.run_scan(scan_id)

    h = auth_headers
    prog = client.get(f"/api/scans/{scan_id}/progress", headers=h).json()
    assert prog["status"] == "success"
    p = prog["progress"]
    assert p["v"] == 2 and p["percent"] == 100 and p["counters"]["resources"] == 6
    assert [ph["status"] for ph in p["phases"].values()][:3] == ["done", "done", "done"]
    assert all(cell[1] == "d" for cell in p["accounts"][0]["cells"])
    last_seq = p["feed"][-1]["seq"]
    assert client.get(f"/api/scans/{scan_id}/progress?since={last_seq}", headers=h).json()["progress"]["feed"] == []
    full = client.get(f"/api/scans/{scan_id}", headers=h).json()
    assert "previous" in full and full["top_regressions"] == []
    active = client.get("/api/scans/active", headers=h).json()
    assert "running" in active and active["last"] is not None
    est = client.get(f"/api/scans/estimate?account_ids={acc_id}", headers=h).json()
    assert est["accounts"] == 1 and est["regions"] == 2 and "eta_s" in est


def test_breakdowns(client, auth_headers):
    h = auth_headers
    _insert_resource({"Environment": "dev"})
    by_type = client.get("/api/reports/breakdown?by=type", headers=h).json()
    row = next(i for i in by_type["items"] if i["key"] == "ec2:instance")
    assert row["total"] >= 1 and row["non_compliant"] == row["total"] - row["compliant"]
    tags = client.get("/api/reports/breakdown?by=tag&resource_type=ec2:instance", headers=h).json()
    assert any(i["key"] == "Owner" for i in tags["items"])
    scoped = client.get("/api/reports/breakdown?by=type&violated_key=Owner", headers=h).json()
    assert scoped["total"] <= by_type["total"]
    assert client.get("/api/reports/breakdown?by=type&date=1999-01-01", headers=h).json()["available"] is False
    assert client.get("/api/reports/breakdown?by=nope", headers=h).status_code == 422


def test_discover_and_reevaluate(client, auth_headers):
    d = client.get("/api/taxonomy/discover", headers=auth_headers).json()
    assert any(k["key"] == "env" and k["mapped_to"] == "Environment" for k in d["keys"])
    r = client.post("/api/taxonomy/reevaluate?dry_run=true", headers=auth_headers).json()
    assert r["dry_run"] is True

    env = next(x for x in client.get("/api/taxonomy", headers=auth_headers).json()["dimensions"] if x["key"] == "Environment")
    obs = client.get(f"/api/taxonomy/dimensions/{env['id']}/observed", headers=auth_headers).json()
    prd = next(i for i in obs["items"] if i["value"] == "PRD")
    assert prd["status"] == "alias" and prd["maps_to"] == "prod"
    assert "env" in {k["key"] for k in obs["keys_seen"]}


def test_referential_step1(client, auth_headers):
    h = auth_headers
    dims = {d["key"]: d for d in client.get("/api/taxonomy", headers=h).json()["dimensions"]}
    env = dims["Environment"]

    obs = client.get("/api/taxonomy/observed?keys=env,Environment", headers=h).json()
    assert obs["resources_with_key"] >= 1 and obs["items"][0]["status"] == "unknown"

    prev = client.post("/api/taxonomy/format/preview", headers=h, json={
        "value_type": "email", "case_policy": "lower", "keys": ["Owner"]}).json()
    assert prev["error"] is None and prev["resources_fail"] >= 1  # "Team@Acme.io" is not lower-case
    bad = client.post("/api/taxonomy/format/preview", headers=h, json={
        "value_type": "regex", "pattern": "([", "keys": ["Owner"]}).json()
    assert bad["error"]

    body = {k: env[k] for k in ("key", "label", "description", "required", "severity", "value_type", "pattern",
                                "case_policy", "aliases", "applies_to", "ai_hint", "sort_order", "is_active")}
    r = client.put(f"/api/taxonomy/dimensions/{env['id']}", headers=h,
                   json=body | {"description": "Deployment stage of the workload.", "ignored_values": ["weird"]})
    assert r.status_code == 200 and r.json()["ignored_values"] == ["weird"]

    vals = client.get(f"/api/taxonomy/dimensions/{env['id']}/values", headers=h).json()["items"]
    prod, dev = next(v for v in vals if v["value"] == "prod"), next(v for v in vals if v["value"] == "dev")
    assert client.put(f"/api/taxonomy/values/{dev['id']}", headers=h, json={"value": "prod"}).status_code == 409
    r = client.post(f"/api/taxonomy/dimensions/{env['id']}/values/actions", headers=h,
                    json={"ids": [prod["id"]], "action": "deactivate"})
    assert r.json()["updated"] == 1

    comp = {c["dimension_id"]: c for c in client.get("/api/taxonomy/completeness", headers=h).json()}
    assert comp[env["id"]]["has_description"] is True and comp[env["id"]]["format_defined"] is True


def test_agents_and_settings(client, auth_headers):
    h = auth_headers
    agents = client.get("/api/agents", headers=h).json()
    assert agents and agents[0]["name"] == "Sentinel"
    r = client.post("/api/agents", headers=h, json={"name": "Bad cron", "schedule_cron": "not a cron"})
    assert r.status_code == 422
    r = client.put("/api/settings/platform", headers=h, json={"organization_name": "Acme", "four_eyes": True})
    assert r.status_code == 200 and r.json()["four_eyes"] is True
    assert client.get("/api/settings/public").json()["organization_name"] == "Acme"
    r = client.post("/api/settings/notifications", headers=h, json={"name": "x", "url": "https://10.0.0.1/hook"})
    assert r.status_code == 422


def test_agent_skills_detect_and_propose(client, auth_headers):
    import time

    h = auth_headers
    project = f"alpha-{uuid.uuid4().hex[:6]}"
    rid = _insert_resource({"Environment": "prod", "Project": project})
    a = client.post("/api/agents", headers=h, json={"name": f"Skilled {uuid.uuid4().hex[:4]}", "mode": "propose",
                                                    "engine": "rules", "schedule_cron": None}).json()
    spec = {"scope": [{"field": "tag", "key": "Project", "op": "equals", "value": project}],
            "checks": [{"field": "tag", "key": "BillingCode", "op": "equals", "value": "B-ALPHA"}],
            "fixes": [{"key": "BillingCode", "value": "B-ALPHA"}], "message": "Alpha bills to B-ALPHA", "confidence": 0.97}
    bad = client.post(f"/api/agents/{a['id']}/skills/preview", headers=h, json={"spec": {"checks": [{"field": "x"}]}})
    assert bad.status_code == 422 and bad.json()["detail"]["errors"]
    pv = client.post(f"/api/agents/{a['id']}/skills/preview", headers=h, json={"spec": spec}).json()["preview"]
    assert pv["matched"] == 1 and pv["violated"] == 1 and pv["fixable"] == 1
    assert pv["examples"][0]["changes"][0]["to"] == "B-ALPHA"
    sk = client.post(f"/api/agents/{a['id']}/skills", headers=h, json={
        "name": "Alpha billing", "description": "Le projet alpha est facturé sur B-ALPHA", "spec": spec,
        "chat": [{"role": "user", "content": "Le projet alpha est facturé sur B-ALPHA"}]}).json()
    assert sk["stats"]["violated"] == 1 and sk["chat"][0]["role"] == "user"
    assert next(x for x in client.get("/api/agents", headers=h).json() if x["id"] == a["id"])["skills"] == 1

    run = client.post(f"/api/agents/{a['id']}/run", headers=h, json={"skip_scan": True, "max_changes_per_run": 1000}).json()
    for _ in range(100):
        live = client.get(f"/api/agents/runs/{run['id']}", headers=h).json()
        if live["status"] != "running":
            break
        time.sleep(0.1)
    assert live["status"] == "success", live["steps"]
    assert live["progress"]["analyse"]["skills"][0]["violated"] == 1
    props = client.get(f"/api/remediation/proposals?status=pending&search={rid[:8]}", headers=h).json()["items"]
    change = next(c for p in props if p["resource_id"] == rid for c in p["changes"] if c["key"] == "BillingCode")
    assert change["source"] == "skill" and change["to"] == "B-ALPHA" and change["evidence"][0]["group"] == sk["id"]

    assert client.delete(f"/api/agents/{a['id']}/skills/{sk['id']}", headers=h).status_code == 200
    assert client.get(f"/api/agents/{a['id']}/skills", headers=h).json() == []
    r = client.post(f"/api/agents/{a['id']}/skills/assist", headers=h, json={"messages": [{"role": "user", "content": "x"}]})
    assert r.status_code in (502, 503)  # no model configured in tests


def test_skill_default_only_after_other_stages(client, auth_headers):
    from app.ai.engine import FALLBACK_CONFIDENCE, Engine
    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.services.skills import compile_spec

    rid = _insert_resource({"Environment": "prod"})  # name "web-1": no clue for BillingZone
    skill = compile_spec({"checks": [{"field": "tag", "key": "BillingZone", "op": "not_empty"}],
                          "fixes": [{"key": "BillingZone", "source": "name_token", "mapping": [{"from": "api", "to": "Z-API"}]},
                                    {"key": "BillingZone", "value": "Z-DEFAULT", "last_resort": True}]},
                         skill_id="sk-test", name="zone")
    db = SessionLocal()
    try:
        e = Engine(db, use_ai=False, skills=[skill])
        res = db.get(Resource, rid)
        sugg, pend, _ev = e.local(res)
        assert "BillingZone" not in {s.key for s in sugg} and "BillingZone" in pend.keys  # left to neighbours / AI
        fb = e.fallbacks(res, sugg)
        assert [(s.key, s.value, s.kind) for s in fb] == [("BillingZone", "Z-DEFAULT", "skill_default")]
        assert fb[0].confidence == FALLBACK_CONFIDENCE
    finally:
        db.close()


def test_autopilot_applies_every_source_above_threshold(client, auth_headers):
    import time

    h = auth_headers
    project = f"held-{uuid.uuid4().hex[:6]}"
    _insert_resource({"Environment": "prod", "Project": project})
    a = client.post("/api/agents", headers=h, json={"name": f"Held {uuid.uuid4().hex[:4]}", "mode": "autopilot", "dry_run": True,
                                                    "engine": "rules", "schedule_cron": None, "min_confidence": 0.55}).json()
    spec = {"scope": [{"field": "tag", "key": "Project", "op": "equals", "value": project}],
            "checks": [{"field": "tag", "key": "BillingCode", "op": "not_empty"}],
            "fixes": [{"key": "BillingCode", "value": "B-1"}], "confidence": 0.99}
    client.post(f"/api/agents/{a['id']}/skills", headers=h, json={"name": "billing", "spec": spec})
    four_eyes = client.get("/api/settings/platform", headers=h).json()["four_eyes"]
    client.put("/api/settings/platform", headers=h, json={"four_eyes": False})  # four-eyes holds everything (see test_four_eyes…)
    try:
        run = client.post(f"/api/agents/{a['id']}/run", headers=h, json={"skip_scan": True, "max_changes_per_run": 5}).json()
        for _ in range(100):
            live = client.get(f"/api/agents/runs/{run['id']}", headers=h).json()
            if live["status"] != "running":
                break
            time.sleep(0.1)
    finally:
        client.put("/api/settings/platform", headers=h, json={"four_eyes": four_eyes})
    assert live["status"] == "success", live["steps"]
    apply = live["progress"]["apply"]
    assert apply["dry_run"] and apply["total"] >= 1  # a skill fix above the threshold is applied in autopilot
    assert set(apply["held_by"]) <= {"below_threshold", "overwrite"}


def test_overlapping_scans_share_or_serialize(client, auth_headers, monkeypatch):
    import threading

    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource, ScanRun
    from app.services import scanner

    def fake_collect(session, account, region, report=None):
        return [(f"arn:aws:s3:::overlap-{account.id[:8]}-{i}", {"Environment": "prod"}) for i in range(20)]

    monkeypatch.setattr(scanner, "get_cached_session", lambda a: object())
    monkeypatch.setattr(scanner, "_collect_tagging_api", fake_collect)
    monkeypatch.setattr(scanner, "_collect_links", lambda s, a, r, report=None: {})
    db = SessionLocal()
    try:
        # Other tests leave hand-made ScanRun rows in "running": close them so they are not joined.
        db.query(ScanRun).filter(ScanRun.status == "running").update({"status": "failed"})
        acc, other = (Account(id=str(uuid.uuid4()), name=f"ov-{uuid.uuid4().hex[:6]}", scan_regions="eu-west-1") for _ in range(2))
        db.add_all([acc, other])
        db.commit()
        first, joined = scanner.join_or_start(db, [acc.id], "agent", "agent:A")
        assert not joined
        again, joined = scanner.join_or_start(db, [acc.id], "agent", "agent:B")
        assert joined and again.id == first.id  # same accounts: the second agent shares the running scan
        separate, joined = scanner.join_or_start(db, [acc.id, other.id], "agent", "agent:C")
        assert not joined  # wider scope: its own scan, overlapping on `acc`

        threads = [threading.Thread(target=scanner.run_scan, args=(s,)) for s in (first.id, separate.id)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        db.expire_all()
        assert {db.get(ScanRun, s).status for s in (first.id, separate.id)} == {"success"}
        assert db.query(Resource).filter(Resource.account_id == acc.id).count() == 20
        assert scanner.wait_for(db, first.id).status == "success"
    finally:
        db.close()


def test_connection_errors_never_waive_and_stop_after_three(client, auth_headers, monkeypatch):
    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import remediation_service as rs
    from app.services.apply_errors import classify

    assert classify("UnauthorizedSSOTokenError: The SSO session associated with this profile has expired")["cause"] == "AssumeRole"
    assert classify("AccessDenied: User x is not authorized to perform: sts:AssumeRole on resource: r")["cause"] == "AssumeRole"
    assert classify("EndpointConnectionError: Could not connect to the endpoint URL")["cause"] == "Network"
    assert classify("AccessDenied: arn:aws:sts::1:assumed-role/R/s is not authorized to perform: kms:TagResource")["cause"] == "AccessDenied"

    ids = [_insert_resource({"Environment": "prod"}) for _ in range(5)]
    db = SessionLocal()
    try:
        props = [Proposal(resource_id=rid, arn=db.get(Resource, rid).arn, source="rule", status="approved",
                          changes_json=json.dumps([{"op": "set", "key": "Owner", "to": "a@b.io", "from": None}])) for rid in ids]
        db.add_all(props)
        db.commit()
        pids = [p.id for p in props]

        def fail(s, res, changes, expected_before):
            raise rs.RemediationError(502, "AWS error: TokenRetrievalError: Token has expired and refresh failed")

        monkeypatch.setattr(rs, "_execute", fail)
        out = rs.apply_many(db, pids, "tester", max_parallel=1)
        assert out["unreachable"] == 3 and out["skipped"] == 2 and out["failed"] == 0 and len(out["aborted"]) == 1
        db.expire_all()
        assert all(db.get(Proposal, p).status == "approved" for p in pids)  # kept open for the next run
        assert not any(db.get(Resource, rid).waived for rid in ids)
    finally:
        db.close()


def test_apply_failures_classified_and_handled(client, auth_headers, monkeypatch):
    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import remediation_service as rs
    from app.services.apply_errors import classify

    assert classify("AccessDenied: User: x is not authorized to perform: cloudformation:UpdateStackSet on resource: y") \
        == {"cause": "AccessDenied", "action": "cloudformation:UpdateStackSet", "resource_policy": False}
    assert classify("InvalidRequestException: Editor id 'e-3HQ' is not valid.")["cause"] == "NotFound"
    assert classify("BadRequestException: Invalid input resource arn")["cause"] == "Unsupported"
    assert classify("ManagedRuleException: Tag related operations on the managed rule X is not allowed.")["cause"] == "Unsupported"
    assert classify('InvalidParameterValue: The stack "s" is in "DELETE_FAILED" state.')["cause"] == "InvalidState"

    gone_id = _insert_resource({"Environment": "prod"})
    odd_id = _insert_resource({"Environment": "prod"})
    denied_id = _insert_resource({"Environment": "prod"})
    slow_id = _insert_resource({"Environment": "prod"})
    db = SessionLocal()
    try:
        props = {rid: Proposal(resource_id=rid, arn=db.get(Resource, rid).arn, source="rule", status="approved",
                               changes_json=json.dumps([{"op": "set", "key": "Owner", "to": "a@b.io", "from": None}]))
                 for rid in (gone_id, odd_id, denied_id, slow_id)}
        db.add_all(props.values())
        db.commit()
        errors = {gone_id: "ResourceNotFoundException: Cannot find resource", odd_id: "BadRequestException: Invalid input resource arn",
                  denied_id: "AccessDeniedException: User: x is not authorized to perform: kms:TagResource on resource: k",
                  slow_id: "ThrottlingException: Rate exceeded"}

        def fail(s, res, changes, expected_before):
            raise rs.RemediationError(502, errors[res.id])

        monkeypatch.setattr(rs, "_execute", fail)
        for p in props.values():
            try:
                rs.apply_proposal(db, p, "tester")
            except rs.RemediationError:
                pass
        db.expire_all()
        gone, odd = db.get(Resource, gone_id), db.get(Resource, odd_id)
        assert gone.deleted_at is not None and gone.gone_reason == "not_found_on_aws"
        assert odd.waived and odd.waiver_by == "tagrail"
        denied, slow = db.get(Resource, denied_id), db.get(Resource, slow_id)
        assert denied.waived and denied.waiver_reason == "Remediation failed (AccessDenied): missing kms:TagResource"
        assert not slow.waived  # transient: retried next time
        assert props[gone_id].meta["failure"]["handled"] == "removed"
        import os
        with open(os.environ["TAGGING_ERROR_LOG"], encoding="utf-8") as f:
            journal = [json.loads(line) for line in f]
        mine = {e["resource_id"]: e for e in journal if e.get("resource_id") in (gone_id, odd_id)}
        assert mine[gone_id]["cause"] == "NotFound" and mine[gone_id]["handled"] == "removed"
        assert mine[odd_id]["cause"] == "Unsupported" and mine[odd_id]["changes"][0]["key"] == "Owner"
    finally:
        db.close()


def test_scan_supersedes_outdated_proposals(client, auth_headers):
    from datetime import datetime, timezone

    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource, ScanRun
    from app.models.remediation import Proposal
    from app.services import scanner
    from app.services.settings_service import get_platform_settings
    from app.services.taxonomy_service import load_taxonomy

    arn = lambda n: f"arn:aws:ec2:eu-west-1:123456789012:instance/i-stale{n}"  # noqa: E731
    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"stale-{uuid.uuid4().hex[:6]}", last_scan_at=datetime.now(timezone.utc))
        db.add(acc)
        db.commit()
        tax, settings = load_taxonomy(db), get_platform_settings(db)

        def scan(items):
            s = ScanRun(id=str(uuid.uuid4()))
            db.add(s)
            db.commit()
            agg = {"total": 0, "compliant": 0, "score_sum": 0, "discovered": 0, "fixed": 0,
                   "by_account": {}, "by_service": {}, "by_dimension": {}, "by_slice": {}}
            scanner._persist_account(db, s, tax, settings, acc, {"regions": {"eu-west-1": items}}, agg, [])

        base = {"Environment": "prod"}
        scan([(arn(n), base) for n in (1, 2, 3)])
        res = {r.arn: r for r in db.query(Resource).filter(Resource.account_id == acc.id)}
        props = {n: Proposal(resource_id=res[arn(n)].id, arn=arn(n), source="rule", status="pending",
                             before_tags_json=json.dumps(base),
                             changes_json=json.dumps([{"op": "set", "key": "Owner", "to": "a@b.io", "from": None}]))
                 for n in (1, 2, 3)}
        db.add_all(props.values())
        db.commit()
        scan([(arn(1), base), (arn(2), {"Environment": "dev"})])  # 2: tags changed, 3: deleted on AWS
        db.expire_all()
        assert props[1].status == "pending"
        assert props[2].status == "superseded" and props[2].meta["superseded_reason"] == "tags_changed"
        assert props[3].status == "superseded" and props[3].meta["superseded_reason"] == "deleted"
    finally:
        db.close()


def test_inventory_multi_value_filters_and_facets(client, auth_headers):
    from app.database import SessionLocal
    from app.models.inventory import Resource

    h = auth_headers
    tag = f"multi-{uuid.uuid4().hex[:6]}"
    ids = [_insert_resource({"Project": tag}) for _ in range(3)]
    db = SessionLocal()
    try:
        for rid, region in zip(ids, ("eu-west-1", "eu-west-3", "us-east-1")):
            db.get(Resource, rid).region = region
        db.commit()
    finally:
        db.close()
    r = client.get(f"/api/inventory/resources?search={tag}&region=eu-west-1&region=eu-west-3", headers=h).json()
    assert r["total"] == 2
    f = client.get(f"/api/inventory/facets?search={tag}&region=eu-west-1", headers=h).json()
    # A facet ignores its own filter (other regions stay selectable) but applies the others.
    assert {x["value"]: x["count"] for x in f["regions"]} == {"eu-west-1": 1, "eu-west-3": 1, "us-east-1": 1}
    assert sum(x["count"] for x in f["resource_types"]) == 1 and f["violated_keys"]

def test_out_of_scope_report(client, auth_headers):
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import ScanRun
    from app.services import scanner
    from app.services.settings_service import get_platform_settings
    from app.services.taxonomy_service import load_taxonomy

    h = auth_headers
    before = client.get("/api/settings/platform", headers=h).json()
    body = {k: before[k] for k in ("organization_name", "excluded_types", "excluded_arn_patterns", "ignored_tag_prefixes")}
    body["excluded_types"] = [*body["excluded_types"], "ecs:task-definition"]
    r = client.put("/api/settings/platform", headers=h, json=body | {
        "exclusion_reasons": {"ECS:Task-Definition": "Revisions inflate counts", "unknown:type": "dropped"}})
    assert r.json()["exclusion_reasons"] == {"ecs:task-definition": "Revisions inflate counts"}
    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"oos-{uuid.uuid4().hex[:6]}", last_scan_at=datetime.now(timezone.utc))
        db.add(acc)
        s = ScanRun(id=str(uuid.uuid4()))
        db.add(s)
        db.commit()
        agg = {"total": 0, "compliant": 0, "score_sum": 0, "discovered": 0, "fixed": 0,
               "by_account": {}, "by_service": {}, "by_dimension": {}, "by_slice": {}}
        td = "arn:aws:ecs:eu-west-1:123456789012:task-definition/app:"
        scanner._persist_account(db, s, load_taxonomy(db), get_platform_settings(db), acc,
                                 {"regions": {"eu-west-1": [(f"{td}{n}", {}) for n in (1, 2, 3)]}}, agg, [])
        s.excluded_json, s.status, s.finished_at = json.dumps(agg["excluded"]), "success", datetime.now(timezone.utc)
        db.commit()
        acc_id = acc.id
    finally:
        db.close()
    out = client.get(f"/api/reports/out-of-scope?account_id={acc_id}", headers=h).json()
    row = next(i for i in out["excluded"]["items"] if i["pattern"] == "ecs:task-definition")
    assert row["count"] == 3 and row["reason"] == "Revisions inflate counts" and row["types"][0]["type"] == "ecs:task-definition"
    assert "waived" in out and out["excluded"]["measured_accounts"] == 1
    client.put("/api/settings/platform", headers=h, json=body | {"excluded_types": before["excluded_types"]})


def test_remediation_filters_deleted_and_apply_all(client, auth_headers, monkeypatch):
    import time

    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import remediation_service as rs

    h = auth_headers
    marker = uuid.uuid4().hex[:6]
    ids = {k: _insert_resource(tags) for k, tags in
           {"prd": {"Environment": "prod"}, "none": {"Owner": "x@y.io"}, "gone": {"Environment": "dev"}}.items()}
    db = SessionLocal()
    try:
        for k, rid in ids.items():
            r = db.get(Resource, rid)
            r.name = f"flt-{marker}-{k}"
            db.add(Proposal(resource_id=rid, arn=r.arn, source="rule", status="pending", confidence=0.95 if k != "none" else 0.7,
                            before_tags_json=r.tags_json, created_by="agent:test",
                            changes_json=json.dumps([{"op": "set", "key": "Environment", "to": "dev", "from": None}]
                                                    if k == "none" else [{"op": "set", "key": "Owner", "to": "a@b.io", "from": None}])))
        gone = db.get(Resource, ids["gone"])
        gone.deleted_at, gone.compliant = datetime.now(timezone.utc), False
        db.commit()
    finally:
        db.close()
    base = f"search=flt-{marker}&tag_key=Environment"
    fac = client.get(f"/api/remediation/facets?status=pending&{base}", headers=h).json()
    values = {v["value"]: v for v in fac["tag_values"]}
    assert values["prod"]["count"] >= 1 and values["dev"]["proposed"] >= 1  # current value, else the proposed one
    only_prod = client.get(f"/api/remediation/proposals?status=pending&{base}&tag_value=prod", headers=h).json()
    assert {p["resource_id"] for p in only_prod["items"]} == {ids["prd"]}
    deleted = client.get(f"/api/remediation/proposals?status=deleted&search=flt-{marker}", headers=h).json()
    assert [p["resource_id"] for p in deleted["items"]] == [ids["gone"]] and deleted["items"][0]["resource"]["deleted_at"]
    assert client.get(f"/api/remediation/stats?search=flt-{marker}", headers=h).json()["by_status"]["deleted"] == 1

    monkeypatch.setattr(rs, "_execute", lambda s, res, changes, expected_before: (res.tags, res.tags))
    body = {"status": "pending", "search": f"flt-{marker}", "min_confidence": 0.9}
    pv = client.post("/api/remediation/apply-all/preview", headers=h, json=body).json()
    assert pv["total"] == 1  # "none" is below the threshold, "gone" was deleted on AWS
    job = client.post("/api/remediation/apply-all", headers=h, json=body).json()["job"]
    for _ in range(100):
        j = client.get(f"/api/jobs/{job['id']}", headers=h).json()
        if j["status"] != "running":
            break
        time.sleep(0.1)
    assert j["status"] == "success", j
    r = j["result"]
    assert r["applied"] == 1 and r["failed"] == 0 and r["recent"][0]["resource_id"] == ids["prd"]
    assert client.post(f"/api/jobs/{job['id']}/cancel", headers=h).status_code == 409


def test_latest_analysis_supersedes_previous(client, auth_headers):
    from datetime import timedelta

    from app.ai import jobs as ai_jobs
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services.evaluation import supersede_previous_analyses

    acc, other = str(uuid.uuid4()), str(uuid.uuid4())
    ids = [_insert_resource({"Environment": "prod"}) for _ in range(5)]
    db = SessionLocal()
    try:
        db.add_all([Account(id=a, name=f"sup-{a[:6]}") for a in (acc, other)])
        db.flush()
        for i, rid in enumerate(ids):
            db.get(Resource, rid).account_id = other if i == 4 else acc
        past = datetime.now(timezone.utc) - timedelta(hours=1)

        def prop(rid, key, **kw):
            p = Proposal(resource_id=rid, arn=db.get(Resource, rid).arn, source=kw.pop("source", "rule"),
                         status=kw.pop("status", "pending"), created_at=past, job_id="old-job",
                         changes_json=json.dumps([{"op": "set", "key": key, "to": "x", "from": None}]), **kw)
            db.add(p)
            return p

        p = [prop(ids[0], "Owner"), prop(ids[1], "Environment"), prop(ids[2], "Owner", status="approved"),
             prop(ids[3], "Owner", source="manual"), prop(ids[4], "Owner")]
        db.commit()
        job = ai_jobs.new_job(db, {"filter": {}}, 4, False, 0, "tester")
        # Agent targeting Environment only: proposals on other keys are not its business.
        assert supersede_previous_analyses(db, job.id, job.started_at, {"account_ids": [acc], "keys": ["Environment"]}) == 1
        db.commit()
        db.expire_all()
        assert [x.status for x in p] == ["pending", "superseded", "approved", "pending", "pending"]
        assert p[1].meta["superseded_reason"] == "newer_analysis" and p[1].meta["superseded_by_job"] == job.id
        # Full-scope analysis on the account: human decisions (approved, manual) and other accounts stay.
        assert supersede_previous_analyses(db, job.id, job.started_at, {"account_ids": [acc]}) == 1
        db.commit()
        db.expire_all()
        assert [x.status for x in p] == ["superseded", "superseded", "approved", "pending", "pending"]
        job.status, job.finished_at = "success", datetime.now(timezone.utc)
        db.commit()
        job_id = job.id
    finally:
        db.close()
    latest = client.get("/api/remediation/latest-analysis", headers=auth_headers).json()["job"]
    assert latest["id"] == job_id and latest["accounts"] == [] and latest["pending"] == 0


def test_dimension_partial_update(client, auth_headers):
    h = auth_headers
    key = f"Partial{uuid.uuid4().hex[:6]}"
    dim = client.post("/api/taxonomy/dimensions", headers=h, json={"key": key, "required": False, "severity": "low"}).json()
    r = client.put(f"/api/taxonomy/dimensions/{dim['id']}", headers=h, json={"key": key, "severity": "high"}).json()
    assert r["severity"] == "high" and r["required"] is False and "reevaluated" not in r  # unsent fields untouched
    r = client.put(f"/api/taxonomy/dimensions/{dim['id']}", headers=h, json={"key": key, "required": True}).json()
    assert r["required"] is True and r["severity"] == "high" and "reevaluated" in r  # compliance recomputed
    client.delete(f"/api/taxonomy/dimensions/{dim['id']}", headers=h)


def test_agents_room(client, auth_headers):
    import json as _json

    from app.models.agent import Agent, AgentRun
    from app.services.agent_room import state_of

    h = auth_headers
    a = client.post("/api/agents", headers=h, json={"name": f"Room {uuid.uuid4().hex[:4]}", "mode": "propose",
                                                    "engine": "rules", "schedule_cron": None}).json()
    room = client.get("/api/agents/room", headers=h).json()
    mine = next(x for x in room["agents"] if x["id"] == a["id"])
    assert mine["state"] == "sleeping" and mine["run"] is None and len(mine["usage_7d"]) == 7
    assert {"budget", "used", "remaining", "enabled"} <= set(room["ai"])
    assert "account_ids" not in mine  # only a count is exposed

    ag = Agent(enabled=True)
    run = AgentRun(status="running", progress_json=_json.dumps({"phase": "scan", "scan": {"joined": True}}))
    assert state_of(ag, True, run) == ("waiting", "scanning")
    run.progress_json = _json.dumps({"phase": "propose"})
    assert state_of(ag, True, run) == ("working", "thinking")
    run.status = "failed"
    assert state_of(ag, False, run) == ("error", None)
    ag.enabled = False
    assert state_of(ag, False, run) == ("disabled", None)

    fired = client.post(f"/api/agents/{a['id']}/fire", headers=h).json()
    assert fired["enabled"] is False
    assert client.post(f"/api/agents/{a['id']}/fire", headers=h).status_code == 200  # idempotent
    room = client.get("/api/agents/room", headers=h).json()
    assert next(x for x in room["agents"] if x["id"] == a["id"])["state"] == "disabled"
    assert client.post(f"/api/agents/{a['id']}/rehire", headers=h).json()["enabled"] is True
    from app.services import agent_service
    agent_service._RUNNING.add(a["id"])
    try:
        assert client.post(f"/api/agents/{a['id']}/fire", headers=h).status_code == 409  # busy agents finish first
    finally:
        agent_service._RUNNING.discard(a["id"])
    assert any(e["action"] == "agent.fire" for e in client.get("/api/audit?action=agent.fire", headers=h).json()["items"])
    viewer = client.post(f"/api/agents/{a['id']}/fire")
    assert viewer.status_code == 401
    client.delete(f"/api/agents/{a['id']}", headers=h)


def test_agent_targeted_run(client, auth_headers):
    import time

    h = auth_headers
    rid = _insert_resource({"Environment": "development"})  # alias of 'dev'; Owner etc. missing
    a = client.post("/api/agents", headers=h, json={"name": f"Targeted {uuid.uuid4().hex[:4]}", "mode": "propose",
                                                    "engine": "rules", "schedule_cron": None}).json()
    over = {"target_keys": ["Environment"], "skip_scan": True, "max_changes_per_run": 500}
    pv = client.post(f"/api/agents/{a['id']}/preview", headers=h, json=over).json()
    assert pv["resources"] >= 1 and {k["key"] for k in pv["by_key"]} == {"Environment"}
    run = client.post(f"/api/agents/{a['id']}/run", headers=h, json=over).json()
    for _ in range(50):
        live = client.get(f"/api/agents/runs/{run['id']}", headers=h).json()
        if live["status"] != "running":
            break
        time.sleep(0.1)
    assert live["status"] == "success", live["steps"]
    assert live["params"]["target_keys"] == ["Environment"] and live["live"]["job"]["total"] >= 1
    assert next(s for s in live["steps"] if s["step"] == "scan")["status"] == "skipped"
    props = client.get(f"/api/remediation/proposals?status=pending&search={rid[:8]}", headers=h).json()["items"]
    mine = [p for p in props if p["resource_id"] == rid]
    assert mine and {c["key"] for c in mine[0]["changes"]} == {"Environment"}  # only the targeted tag
    a2 = client.get("/api/agents", headers=h).json()
    assert next(x for x in a2 if x["id"] == a["id"])["target_keys"] == []  # overrides do not change the agent

    # The run left a real trace: tools called per resource, the proposal, and a decision path per resource.
    tr = client.get(f"/api/agents/runs/{run['id']}/trace?phase=local", headers=h).json()
    assert tr["summary"]["available"] and {p["phase"] for p in tr["summary"]["phases"]} >= {"analyse", "local", "proposal"}
    assert any(s["name"] == "rules.deterministic" and s["resource_id"] == rid for s in tr["items"])
    res = client.get(f"/api/agents/runs/{run['id']}/trace/resources?outcome=rule", headers=h).json()
    assert res["counts"]["rule"] >= 1 and any(i["resource_id"] == rid for i in res["items"])
    path = client.get(f"/api/agents/runs/{run['id']}/trace/resources/{rid}", headers=h).json()
    names = [s["name"] for s in path["spans"]]
    assert names[0] == "rules.evaluate" and names[-1] == "proposal.save" and path["resource"]["id"] == rid


def test_copilot_plans_preview_then_validate(client, auth_headers):
    from datetime import timedelta

    import pytest

    from app.ai.copilot import _plan_id
    from app.database import SessionLocal
    from app.models.ai import CopilotPlan
    from app.services import copilot_plans as cp

    h = auth_headers
    _ensure_dimension(client, h, "BillingCode")
    project = f"plan-{uuid.uuid4().hex[:6]}"
    a = _insert_resource({"Project": project, "Team": "fin"})
    _insert_resource({"Project": project, "Team": "fin", "BillingCode": "OLD"})
    _insert_resource({"Project": project, "Team": "ops"})
    db = SessionLocal()
    try:
        scope = {"tags": [f"project={project}", "Team=FIN"]}  # keys and values are matched case-insensitively
        with pytest.raises(cp.PlanError) as bad:
            cp.tag_plan(db, "admin@test.local", scope, [{"op": "set", "key": "Environment", "value": "banana"}])
        assert bad.value.status_code == 422
        plan = cp.tag_plan(db, "admin@test.local", scope, [{"op": "set", "key": "BillingCode", "value": "B-7"}])
        s = plan.summary
        assert s["matched"] == 2 and s["resources"] == 1 and s["skipped"] == {"has_valid_value": 1}
        forced = cp.tag_plan(db, "admin@test.local", scope, [{"op": "set", "key": "BillingCode", "value": "B-7"}],
                             overwrite=True)
        assert forced.summary["resources"] == 2 and forced.summary["overwrites"] == 1
        assert _plan_id({"content": [{"text": json.dumps(cp.brief(plan))}]}) == plan.id
        waive = cp.exemption_plan(db, "admin@test.local", {"tags": [f"Project={project}", "Team=ops"]}, lift=False,
                                  reason="sandbox")
        stranger = cp.tag_plan(db, "someone@else", scope, [{"op": "set", "key": "BillingCode", "value": "B-8"}])
        old = cp.tag_plan(db, "admin@test.local", scope, [{"op": "set", "key": "BillingCode", "value": "B-8"}])
        old.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
        ids = (plan.id, forced.id, waive.id, stranger.id, old.id)
    finally:
        db.close()
    plan_id, forced_id, waive_id, stranger_id, old_id = ids

    card = client.get(f"/api/ai/plans/{plan_id}", headers=h).json()
    assert card["status"] == "draft" and card["items"][0]["resource_id"] == a
    assert card["summary"]["groups"] == [{"key": "BillingCode", "op": "set", "from": None, "to": "B-7", "count": 1}]
    assert client.get(f"/api/ai/plans/{stranger_id}", headers=h).status_code == 404  # only its author sees a plan
    assert client.post(f"/api/ai/plans/{old_id}/apply", headers=h, json={"mode": "propose"}).status_code == 410

    r = client.post(f"/api/ai/plans/{plan_id}/apply", headers=h, json={"mode": "propose"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "proposed" and r.json()["result"]["proposals"] == 1
    assert client.post(f"/api/ai/plans/{plan_id}/apply", headers=h, json={"mode": "propose"}).status_code == 409
    props = client.get(f"/api/remediation/proposals?status=pending&search={a[:8]}", headers=h).json()["items"]
    mine = next(p for p in props if p["resource_id"] == a)
    assert mine["meta"]["plan_id"] == plan_id and mine["changes"][0]["to"] == "B-7"

    r = client.post(f"/api/ai/plans/{forced_id}/apply", headers=h, json={"mode": "propose", "exclude": [a]})
    assert r.json()["result"] == {"mode": "propose", "excluded": 1, "proposals": 1, "stale": 0}
    r = client.post(f"/api/ai/plans/{waive_id}/apply", headers=h, json={"mode": "apply"})
    assert r.json()["status"] == "done" and r.json()["result"]["resources"] == 1
    assert client.get("/api/audit?action=copilot", headers=h).json()["total"] >= 3


def test_regression_revert_preview_four_eyes_and_rbac(client, auth_headers, monkeypatch):
    import time
    from datetime import timedelta

    from app.database import SessionLocal
    from app.models.audit import AuditEvent
    from app.models.inventory import Resource, ResourceEvent
    from app.models.remediation import Proposal
    from app.models.user import Permission, Role
    from app.services import remediation_service as rs, tagger

    h = auth_headers
    four_eyes = client.get("/api/settings/platform", headers=h).json()["four_eyes"]
    past = datetime.now(timezone.utc) - timedelta(hours=2)
    before = {"Environment": "dev", "Owner": "a@b.io", "Team": "x"}
    cases = {"ok": {"Owner": "a@b.io"}, "conflict": {"Owner": "a@b.io", "Environment": "prod"},
             "superseded": {"Owner": "a@b.io"}, "invalid": {"Owner": "a@b.io"}, "deleted": {"Owner": "a@b.io"}}
    rids, events = {k: _insert_resource(t) for k, t in cases.items()}, {}
    db = SessionLocal()
    try:
        for k in cases:
            b = before | ({"Environment": "not-a-stage"} if k == "invalid" else {})
            e = ResourceEvent(resource_id=rids[k], kind="regression", at=past, before_tags_json=json.dumps(b),
                              after_tags_json=json.dumps({"Owner": "a@b.io"}), actor="arn:aws:iam::1:user/bob",
                              detail_json=json.dumps({"reason": "tags_changed", "removed_keys": ["Environment", "Team"],
                                                      "changed_keys": [], "new_violations": ["Environment"]}))
            db.add(e)
            db.flush()
            events[k] = e.id
        db.add(ResourceEvent(resource_id=rids["superseded"], kind="fixed", at=past + timedelta(minutes=30)))
        db.get(Resource, rids["deleted"]).deleted_at = datetime.now(timezone.utc)
        role = Role(id=str(uuid.uuid4()), name=f"proposer-{uuid.uuid4().hex[:6]}", label="Proposer")
        role.permissions = db.query(Permission).filter(Permission.resource == "remediation",
                                                       Permission.action.in_(("read", "propose"))).all()
        db.add(role)
        db.commit()
        role_name = role.name
    finally:
        db.close()

    ids = list(events.values())
    pv = client.post("/api/remediation/regressions/revert/preview", headers=h, json={"event_ids": ids}).json()
    status = {it["event_id"]: it for it in pv["items"]}
    assert {k: status[e]["status"] for k, e in events.items()} == {
        "ok": "ok", "conflict": "conflict", "superseded": "superseded", "invalid": "invalid_before", "deleted": "deleted"}
    assert pv["will_apply"] == 2
    assert all(c["key"] == "Environment" for it in pv["items"] for c in it["changes"])  # "Team" is not in the taxonomy
    assert status[events["ok"]]["changes"] == [{"key": "Environment", "from": None, "to": "dev", "valid": True, "current": None}]

    def listed() -> dict:  # what the Regressions tab shows for each event
        rows = client.get("/api/reports/regressions?days=1&limit=1000", headers=h).json()
        return {k: next(r for r in rows if r["id"] == e) for k, e in events.items()}

    rows = listed()
    assert {k: (r["revertable"], r["revert_status"], r["restore"]) for k, r in rows.items()} == {
        "ok": (True, "ok", None), "conflict": (False, "conflict", None), "superseded": (False, "superseded", None),
        "invalid": (True, "invalid_before", None), "deleted": (False, "deleted", None)}

    aws = {rids["ok"]: {"Owner": "a@b.io"}}
    applied_calls = []
    monkeypatch.setattr(rs, "_session_for", lambda db, res: (object(), None))
    monkeypatch.setattr(tagger, "get_current_tags", lambda s, a, region, arn: dict(next(
        t for rid, t in aws.items() if arn.endswith(rid[:8]))))
    monkeypatch.setattr(tagger, "apply", lambda s, a, region, arn, set_tags, remove, current=None:
                        applied_calls.append((arn, set_tags, remove)))

    # Four-eyes: pending proposals, the author cannot approve them.
    client.put("/api/settings/platform", headers=h, json={"four_eyes": True})
    r = client.post("/api/remediation/regressions/revert", headers=h, json={"event_ids": [events["ok"]], "apply": True}).json()
    assert r["applied"] is False and r["needs_approval"] is True and r["job"] is None and len(r["proposals"]) == 1
    p = client.get(f"/api/remediation/proposals/{r['proposals'][0]}", headers=h).json()
    assert p["status"] == "pending" and p["source"] == "regression_revert"
    assert client.post(f"/api/remediation/proposals/{p['id']}/approve", headers=h).status_code == 403
    assert client.get("/api/remediation/proposals?source=regression_revert", headers=h).json()["total"] >= 1
    assert listed()["ok"]["restore"] == {"proposal_id": p["id"], "state": "pending"}

    # Without four-eyes: applied through the tagger, previous proposal superseded.
    client.put("/api/settings/platform", headers=h, json={"four_eyes": False})
    try:
        r = client.post("/api/remediation/regressions/revert", headers=h,
                        json={"event_ids": [events["ok"], events["conflict"]], "apply": True}).json()
        assert r["applied"] is True and [s["status"] for s in r["skipped"]] == ["conflict"]
        for _ in range(100):
            j = client.get(f"/api/jobs/{r['job']['id']}", headers=h).json()
            if j["status"] != "running":
                break
            time.sleep(0.1)
        assert j["status"] == "success" and j["result"]["applied"] == 1, j
        assert applied_calls == [(applied_calls[0][0], {"Environment": "dev"}, [])]
        assert client.get(f"/api/remediation/proposals/{p['id']}", headers=h).json()["status"] == "superseded"
        db = SessionLocal()
        try:
            assert db.query(ResourceEvent).filter(ResourceEvent.resource_id == rids["ok"],
                                                  ResourceEvent.kind == "remediated").count() == 1
            assert db.get(Resource, rids["ok"]).tags["Environment"] == "dev"
            assert db.query(AuditEvent).filter(AuditEvent.action == "remediation.regression_revert").count() >= 2
            assert db.get(Proposal, r["proposals"][0]).status == "applied"
        finally:
            db.close()
        # Restored: a newer "remediated" event now supersedes the regression.
        again = client.post("/api/remediation/regressions/revert/preview", headers=h, json={"event_ids": [events["ok"]]}).json()
        assert again["items"][0]["status"] == "superseded"
        assert listed()["ok"]["restore"] == {"proposal_id": r["proposals"][0], "state": "restored"}
        db = SessionLocal()
        try:  # a restore stopped by the live "from" check on AWS shows as a conflict
            db.add(Proposal(resource_id=rids["conflict"], arn="arn:x", source="regression_revert", status="failed",
                            error="Conflict: tags changed on AWS", changes_json="[]", before_tags_json="{}",
                            meta_json=json.dumps({"event_id": events["conflict"]})))
            db.commit()
        finally:
            db.close()
        assert listed()["conflict"]["restore"]["state"] == "conflict"
        assert client.post("/api/remediation/regressions/revert", headers=h,
                           json={"event_ids": [events["ok"]]}).status_code == 409
    finally:
        client.put("/api/settings/platform", headers=h, json={"four_eyes": four_eyes})

    # RBAC: propose without apply.
    email = f"prop-{uuid.uuid4().hex[:6]}@example.com"
    assert client.post("/api/users", headers=h, json={"email": email, "username": email.split("@")[0], "full_name": "P",
                                                       "password": "Proposer-Test-123", "role": role_name}).status_code == 201
    tok = client.post("/api/auth/login", json={"username": email, "password": "Proposer-Test-123"}).json()["access_token"]
    ph = {"Authorization": f"Bearer {tok}"}
    pv = client.post("/api/remediation/regressions/revert/preview", headers=ph, json={"event_ids": [events["invalid"]]}).json()
    assert pv["needs_approval"] is True and pv["can_apply"] is False
    assert client.post("/api/remediation/regressions/revert", headers=ph,
                       json={"event_ids": [events["invalid"]], "apply": True}).status_code == 403
    assert client.post("/api/remediation/regressions/revert", headers=ph, json={"event_ids": [events["invalid"]]}).status_code == 409
    r = client.post("/api/remediation/regressions/revert", headers=ph,
                    json={"event_ids": [events["invalid"]], "include_invalid": True}).json()
    assert r["applied"] is False and len(r["proposals"]) == 1  # invalid old values only on explicit opt-in


def test_copilot_plan_restores_open_regressions(client, auth_headers):
    from datetime import timedelta

    import pytest

    from app.database import SessionLocal
    from app.models.inventory import Resource, ResourceEvent
    from app.services import copilot_plans as cp, waivers

    h = auth_headers
    project = f"rev-{uuid.uuid4().hex[:6]}"
    now = {"Owner": "a@b.io", "Project": project}
    rids = {k: _insert_resource(now | ({"Environment": "prod"} if k == "conflict" else {}))
            for k in ("ok", "conflict", "closed", "waived")}
    past = datetime.now(timezone.utc) - timedelta(hours=2)
    db = SessionLocal()
    try:
        for k, rid in rids.items():
            db.add(ResourceEvent(resource_id=rid, kind="regression", at=past, actor="arn:aws:iam::1:user/bob",
                                 before_tags_json=json.dumps(now | {"Environment": "dev"}), after_tags_json=json.dumps(now),
                                 closed_at=datetime.now(timezone.utc) if k == "closed" else None,
                                 detail_json=json.dumps({"reason": "tags_changed", "removed_keys": ["Environment"],
                                                         "changed_keys": []})))
        waivers.waive(db.get(Resource, rids["waived"]), "sandbox", "admin@test.local")
        db.commit()
        plan = cp.regression_plan(db, "admin@test.local", {"tags": [f"Project={project}"]})
        s = plan.summary
        assert plan.kind == "revert" and s["matched"] == 3  # the closed regression is left out
        assert [i["resource_id"] for i in plan.items] == [rids["ok"]]
        assert s["skipped"] == {"conflict": 1, "waived": 1}
        assert plan.items[0]["changes"][0] == {"op": "set", "key": "Environment", "from": None, "to": "dev",
                                                    "source": "regression_revert", "confidence": 1.0, "valid": True,
                                                    "overwrite": False}
        with pytest.raises(cp.PlanError) as none:
            cp.regression_plan(db, "admin@test.local", {"tags": [f"Project={project}", "Environment=prod"]})
        assert none.value.status_code == 404
        plan_id = plan.id
    finally:
        db.close()

    r = client.post(f"/api/ai/plans/{plan_id}/apply", headers=h, json={"mode": "propose"})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["status"] == "proposed" and res["result"]["proposals"] == 1 and res["result"]["stale"] == 0
    p = client.get(f"/api/remediation/proposals/{res['result']['proposal_ids'][0]}", headers=h).json()
    assert p["source"] == "regression_revert" and p["status"] == "pending" and p["resource_id"] == rids["ok"]
    assert client.get("/api/audit?action=copilot.plan_revert", headers=h).json()["total"] >= 1


def test_users_privilege_escalation_guards(client, auth_headers):
    h = auth_headers

    def make(role: str, status: int = 201) -> str:
        email = f"{role}-{uuid.uuid4().hex[:6]}@example.com"
        r = client.post("/api/users", headers=h, json={"email": email, "username": email.split("@")[0],
                                                        "password": "Escalate-Test-123", "role": role})
        assert r.status_code == status, r.text
        return email if status == 201 else ""

    def login(email: str) -> dict:
        tok = client.post("/api/auth/login", json={"username": email, "password": "Escalate-Test-123"}).json()["access_token"]
        return {"Authorization": f"Bearer {tok}"}

    def uid(email: str) -> str:
        return next(u["id"] for u in client.get("/api/users", headers=h, params={"search": email}).json()["users"])

    make("no-such-role", 422)  # unknown role no longer creates a role-less user silently
    admin_h = login(make("admin"))
    sa_email, viewer_email, other_admin = make("super_admin"), make("viewer"), make("admin")
    assert client.put(f"/api/users/{uid(viewer_email)}", headers=h, json={"role": "nope"}).status_code == 422

    body = {"email": f"x-{uuid.uuid4().hex[:6]}@example.com", "username": f"x-{uuid.uuid4().hex[:6]}",
            "password": "Escalate-Test-123"}
    assert client.post("/api/users", headers=admin_h, json=body | {"role": "super_admin"}).status_code == 403
    assert client.put(f"/api/users/{uid(viewer_email)}", headers=admin_h, json={"role": "super_admin"}).status_code == 403
    for change in ({"password": "Hijacked-Test-123"}, {"is_active": False}, {"email": "evil@example.com"}):
        assert client.put(f"/api/users/{uid(sa_email)}", headers=admin_h, json=change).status_code == 403
    login(sa_email)  # password unchanged

    # Allowed: grant roles within the admin's own permissions, manage peers.
    assert client.post("/api/users", headers=admin_h, json=body | {"role": "operator"}).status_code == 201
    assert client.put(f"/api/users/{uid(viewer_email)}", headers=admin_h, json={"role": "auditor"}).status_code == 200
    assert client.put(f"/api/users/{uid(other_admin)}", headers=admin_h, json={"full_name": "Peer"}).status_code == 200
    # A super admin granted via the API gets full access, and loses it when demoted.
    sa_refresh = client.post("/api/auth/login", json={"username": sa_email, "password": "Escalate-Test-123"}).json()["refresh_token"]
    assert client.put(f"/api/users/{uid(sa_email)}", headers=h, json={"role": "viewer"}).status_code == 200
    assert client.get("/api/users", headers=login(sa_email)).status_code == 403
    assert client.post("/api/auth/refresh", json={"refresh_token": sa_refresh}).status_code == 401  # sessions revoked
    assert client.put(f"/api/users/{uid(viewer_email)}", headers=h, json={"email": other_admin}).status_code == 409


def test_federated_login_cannot_take_over_accounts(client, auth_headers, monkeypatch):
    from jose import jwt as jose_jwt

    from app.core import idp as idp_mod
    from app.database import SessionLocal
    from app.models.user import User
    from app.routers import auth as auth_mod

    h = auth_headers
    email = f"idp-admin-{uuid.uuid4().hex[:6]}@example.com"
    assert client.post("/api/users", headers=h, json={"email": email, "username": email.split("@")[0],
                                                      "password": "Escalate-Test-123", "role": "admin"}).status_code == 201
    admin_h = {"Authorization": "Bearer " + client.post(
        "/api/auth/login", json={"username": email, "password": "Escalate-Test-123"}).json()["access_token"]}
    issuer = "https://idp.example.com"
    cfg = {"oidc_enabled": True, "oidc_issuer": issuer, "oidc_client_id": "tagrail", "oidc_admin_group": "tw-admins",
           "ldap_enabled": True, "ldap_url": "ldaps://ldap.example.com", "ldap_base_dn": "dc=example,dc=com"}
    assert client.put("/api/settings/identity", headers=admin_h, json=cfg).status_code == 403  # admin cannot point to its IdP
    assert client.put("/api/settings/identity", headers=h, json=cfg).status_code == 200

    def set_superuser(user_email: str) -> None:
        db = SessionLocal()
        db.query(User).filter(User.email == user_email).one().is_superuser = True
        db.commit()
        db.close()

    # Group mapping: exact match (or DN first RDN), never substring, empty groups never match.
    assert idp_mod.map_groups_to_role(["not-tw-admins-really"], "tw-admins", None, None) == "viewer"
    assert idp_mod.map_groups_to_role(["anything"], "", " ", None) == "viewer"
    assert idp_mod.map_groups_to_role(["x=tw-admins"], "tw-admins", None, None) == "viewer"  # RDN parsing is LDAP-only
    assert idp_mod.map_groups_to_role(["CN=tw-admins,OU=g"], "tw-admins", None, None, dn=True) == "admin"
    assert idp_mod.ldap_authenticate_with_config("bob", "", "ldap://x", None, None, "dc=x", "(uid={username})",
                                                 "a", "o", "au") is None  # empty password = anonymous bind

    # ── LDAP ──
    ldap_reply: dict = {}
    monkeypatch.setattr(auth_mod, "ldap_authenticate_with_config", lambda **kw: dict(ldap_reply))
    ldap_reply.update(email="admin@test.local", full_name="x", username="evil", role="viewer", dn="uid=evil,dc=example,dc=com")
    r = client.post("/api/auth/login/ldap", json={"username": "evil", "password": "pw"})
    assert r.status_code == 409, r.text  # never merged with the local super admin
    ldap_email = f"ldap-{uuid.uuid4().hex[:6]}@example.com"
    ldap_reply.update(email=ldap_email, username="ldapuser", role="admin", dn="uid=ldapuser,dc=example,dc=com")
    assert client.post("/api/auth/login/ldap", json={"username": "ldapuser", "password": "pw"}).json()["user"]["roles"][0]["name"] == "admin"
    set_superuser(ldap_email)
    ldap_reply.update(role="viewer")
    u = client.post("/api/auth/login/ldap", json={"username": "ldapuser2", "password": "pw"}).json()["user"]
    assert u["is_superuser"] is False and [r["name"] for r in u["roles"]] == ["viewer"]  # role recomputed each login
    # An IdP can never mint the system actor "tagrail" (automatic waivers) nor any bare / malformed address.
    for bad in ("tagrail", "Tagrail", "", "a b@x", "a@b@c"):
        ldap_reply.update(email=bad, username="sys", role="viewer", dn=f"uid=sys-{uuid.uuid4().hex[:6]},dc=example,dc=com")
        assert client.post("/api/auth/login/ldap", json={"username": "sys", "password": "pw"}).status_code == 400, bad
    ldap_reply.update(email="bob@ldap", dn=f"uid=bob-{uuid.uuid4().hex[:6]},dc=example,dc=com")
    assert client.post("/api/auth/login/ldap", json={"username": "bob", "password": "pw"}).status_code == 200  # fallback

    # ── OIDC ──
    seen: dict = {}

    async def fake_authorize(self, state, nonce, verifier):
        seen.update(nonce=nonce, verifier=verifier)
        return f"{issuer}/authorize?state={state}"

    userinfo: dict = {}
    id_extra: dict = {}  # extra id_token claims

    async def fake_exchange(self, code, verifier):
        assert verifier == seen["verifier"]
        tok = jose_jwt.encode({"iss": issuer, "aud": "tagrail", "nonce": seen["nonce"], "sub": userinfo.get("sub"), **id_extra}, "k")
        return {"id_token": tok, "access_token": "at"}

    async def fake_userinfo(self, access_token):
        return dict(userinfo)

    monkeypatch.setattr(idp_mod.OIDCClient, "authorization_url", fake_authorize)
    monkeypatch.setattr(idp_mod.OIDCClient, "exchange_code", fake_exchange)
    monkeypatch.setattr(idp_mod.OIDCClient, "get_userinfo", fake_userinfo)

    def oidc_login(**info):
        userinfo.clear()
        userinfo.update(info)
        state = client.get("/api/auth/oidc/authorize").json()["state"]
        return client.post("/api/auth/oidc/callback", json={"code": "c", "state": state})

    assert client.post("/api/auth/oidc/callback", json={"code": "c", "state": "forged"}).status_code == 400
    assert oidc_login(sub="s-evil", email="admin@test.local", email_verified=True).status_code == 409
    oidc_email = f"oidc-{uuid.uuid4().hex[:6]}@example.com"
    assert oidc_login(sub="s-1", email=oidc_email, email_verified=False).status_code == 403
    r = oidc_login(sub="s-1", email=oidc_email, email_verified=True, groups=["tw-admins"])
    assert r.status_code == 200 and r.json()["user"]["roles"][0]["name"] == "admin", r.text
    set_superuser(oidc_email)
    u = oidc_login(sub="s-1", email=oidc_email, email_verified=True, groups=["tw-admins-x"]).json()["user"]
    assert u["is_superuser"] is False and [r["name"] for r in u["roles"]] == ["viewer"]
    # Groups only in the id_token (Okta groups claim filter): used when userinfo has no such claim, never over it.
    id_extra["groups"] = ["tw-admins"]
    assert [r["name"] for r in oidc_login(sub="s-1", email=oidc_email, email_verified=True).json()["user"]["roles"]] == ["admin"]
    u = oidc_login(sub="s-1", email=oidc_email, email_verified=True, groups=[]).json()["user"]
    assert [r["name"] for r in u["roles"]] == ["viewer"]
    id_extra.clear()
    # Same e-mail, other subject: a second identity cannot take over the first one.
    assert oidc_login(sub="s-2", email=oidc_email, email_verified=True).status_code == 409
    assert oidc_login(sub="s-sys", email="tagrail", email_verified=True).status_code == 400
    assert oidc_login(sub="s-list", email=["x@y.z"], email_verified=True).status_code == 400

    assert client.put("/api/settings/identity", headers=h, json={}).status_code == 200  # back to defaults


def test_overview_account_list_ignores_account_filter(client, auth_headers):
    """The dashboard card lists every account (with its AWS id) even when the page is filtered on one of them."""
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource

    db = SessionLocal()
    try:
        a1, a2 = (Account(id=str(uuid.uuid4()), name=f"ov-{n}-{uuid.uuid4().hex[:4]}", aws_account_id=f"11112222333{n}")
                  for n in (1, 2))
        db.add_all([a1, a2])
        for acc, ok, rtype in ((a1, True, "ec2:instance"), (a1, False, "ec2:instance"), (a2, True, "s3:bucket")):
            rid = str(uuid.uuid4())
            db.add(Resource(id=rid, account_id=acc.id, arn=f"arn:aws:ec2:eu-west-1:{acc.aws_account_id}:x/{rid[:8]}",
                            region="eu-west-1", service=rtype.split(":")[0], resource_type=rtype, resource_id=rid[:8],
                            tags_json="{}", compliant=ok, score=100.0 if ok else 0.0))
        db.commit()
        ids = (a1.id, a2.id)
    finally:
        db.close()

    ov = client.get(f"/api/reports/overview?account_id={ids[0]}", headers=auth_headers).json()
    by = {a["account_id"]: a for a in ov["by_account"]}
    assert by[ids[0]]["total"] == 2 and by[ids[0]]["rate"] == 50.0 and by[ids[0]]["aws_account_id"] == "111122223331"
    assert by[ids[1]]["total"] == 1  # the other account stays visible
    assert sum(s["total"] for s in ov["by_service"]) == 2  # the rest of the page stays filtered
    typed = client.get("/api/reports/overview?resource_type=s3:bucket", headers=auth_headers).json()
    assert ids[0] not in {a["account_id"] for a in typed["by_account"]}


def test_account_trends_series_delta_and_rbac(client, auth_headers):
    from datetime import timedelta

    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import ScanRun
    from app.models.user import Permission, Role

    h = auth_headers
    now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    db = SessionLocal()
    try:
        a1, a2, a3 = (Account(id=str(uuid.uuid4()), name=f"tr-{n}-{uuid.uuid4().hex[:4]}", aws_account_id=f"11112222333{n}")
                      for n in (1, 2, 3))
        db.add_all([a1, a2, a3])

        def scan(days_ago: float, accs: dict, status="success"):
            by_acc = {a.id: {"name": a.name, "total": t, "compliant": c, "score": sc} for a, (t, c, sc, _) in accs.items()}
            slices = {f"{a.id}|ec2:instance": [t, c, sc * t, iac, 0] for a, (t, c, sc, iac) in accs.items()}
            db.add(ScanRun(id=str(uuid.uuid4()), status=status, started_at=now - timedelta(days=days_ago),
                           by_account_json=json.dumps(by_acc), by_slice_json=json.dumps(slices)))

        scan(10, {a1: (10, 5, 70.0, 2), a2: (20, 10, 60.0, 0)})
        scan(6, {a1: (10, 6, 72.0, 2)}, status="partial")  # a2 missing → null, never 0
        scan(1, {a1: (10, 8, 85.0, 5), a2: (20, 14, 75.0, 10)})
        scan(0.9, {a2: (20, 15, 76.0, 10)}, status="partial")  # same day: a1 keeps the earlier scan
        scan(0, {a3: (4, 4, 100.0, 4)})  # a3: a single day of history
        db.commit()
        ids = (a1.id, a2.id, a3.id)
    finally:
        db.close()

    body = client.get("/api/reports/trends/accounts?days=30", headers=h)
    assert body.status_code == 200, body.text
    data = body.json()
    rows = {a["account_id"]: a for a in data["accounts"]}
    d = data["dates"]
    r1, r2, r3 = (rows[i] for i in ids)
    assert r1["aws_account_id"] == "111122223331"
    assert r2["rate"][d.index((now - timedelta(days=6)).date().isoformat())] is None
    assert r1["last"]["rate"] == 80.0 and r1["last"]["iac"] == 50.0
    assert r2["last"]["rate"] == 75.0 and r2["last"]["score"] == 76.0
    # Δ: last point ≤ J-7 before the latest one.
    assert r1["delta_7d"] == {"rate": 30.0, "score": 15.0, "iac": 30.0, "vs": (now - timedelta(days=10)).date().isoformat()}
    assert r3["delta_7d"] is None and r3["last"]["rate"] == 100.0 and sum(v is not None for v in r3["rate"]) == 1

    # Parity with /trends?account_id=: same values on every day the account has a point.
    for acc in ids:
        for p in client.get(f"/api/reports/trends?days=30&account_id={acc}", headers=h).json():
            if p["compliance_rate"] is None:
                continue
            i = d.index(p["date"])
            assert (rows[acc]["rate"][i], rows[acc]["score"][i], rows[acc]["iac"][i]) == \
                (p["compliance_rate"], p["score"], p["iac_rate"])

    typed = {a["account_id"]: a for a in client.get("/api/reports/trends/accounts?resource_type=ec2:instance",
                                                     headers=h).json()["accounts"]}
    assert typed[a1.id]["last"]["rate"] == 80.0 and typed[a1.id]["last"]["score"] == 85.0
    s3 = client.get("/api/reports/trends/accounts?resource_type=s3:bucket", headers=h).json()["accounts"]
    assert all(v is None for a in s3 if a["account_id"] in ids for v in a["rate"])

    # 403 without reports:read.
    db = SessionLocal()
    try:
        perm = db.query(Permission).filter_by(resource="inventory", action="read").one()
        db.add(Role(id=str(uuid.uuid4()), name="no-reports", label="No reports", permissions=[perm]))
        db.commit()
    finally:
        db.close()
    email = f"norep-{uuid.uuid4().hex[:6]}@example.com"
    r = client.post("/api/users", headers=h, json={"email": email, "username": email.split("@")[0],
                                                    "password": "NoReports-Test-123", "role": "no-reports"})
    assert r.status_code == 201, r.text
    tok = client.post("/api/auth/login", json={"username": email, "password": "NoReports-Test-123"}).json()["access_token"]
    assert client.get("/api/reports/trends/accounts", headers={"Authorization": f"Bearer {tok}"}).status_code == 403
