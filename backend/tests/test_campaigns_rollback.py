"""Campaigns view and mass rollback: nothing is sent to AWS (remediation_service._execute is simulated)."""
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest


def _change(key, frm, to, level=None):
    c = {"op": "set", "key": key, "from": frm, "to": to}
    if level:
        c["evidence"] = [{"level": level, "group": "g", "value": to, "count": 3, "total": 4}]
    return c


@pytest.fixture
def fake_aws(monkeypatch):
    """AWS = the inventory tags; same Conflict check as the real write."""
    from app.services import remediation_service as rs
    from app.services.rules_engine import apply_changes

    calls: list[str] = []

    def execute(_db, res, changes, expected_before):
        calls.append(res.id)
        current = json.loads(res.tags_json or "{}")
        for c in changes:
            if expected_before is not None and current.get(c["key"]) != c.get("from"):
                raise rs.RemediationError(409, f"Conflict: tag '{c['key']}' changed on AWS since the proposal.")
        return current, apply_changes(current, changes)

    monkeypatch.setattr(rs, "_execute", execute)
    return calls


def _seed():
    """One apply job: ok (2 proposals on the same resource), drift, read-only account, deleted resource."""
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.models.remediation import Job, Proposal

    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        job = Job(id=str(uuid.uuid4()), kind="apply", status="success", total=5, created_by="ops@example.com",
                  result_json=json.dumps({"applied": 5}), finished_at=now)
        acc = Account(id=str(uuid.uuid4()), name=f"cp-{uuid.uuid4().hex[:6]}")
        ro = Account(id=str(uuid.uuid4()), name=f"cp-ro-{uuid.uuid4().hex[:6]}", write_enabled=False)
        db.add_all([job, acc, ro])
        out = {"job": job.id, "acc": acc.id}

        def res(name, tags, account=acc, deleted=False):
            rid = str(uuid.uuid4())
            db.add(Resource(id=rid, arn=f"arn:aws:ec2:eu-west-1:123456789012:instance/i-{rid[:8]}", account_id=account.id,
                            region="eu-west-1", service="ec2", resource_type="ec2:instance", name=name,
                            tags_json=json.dumps(tags), deleted_at=now if deleted else None))
            return rid

        def prop(rid, changes, minutes, job_id=job.id):
            p = Proposal(id=str(uuid.uuid4()), resource_id=rid, arn=f"arn:{rid}", status="applied", source="neighbour",
                         changes_json=json.dumps(changes), applied_by="ops@example.com", applied_job_id=job_id,
                         applied_at=now - timedelta(minutes=minutes), before_tags_json="{}")
            db.add(p)
            return p.id

        out["res_ok"] = res("ok", {"Owner": "b", "Env": "dev"})
        out["p_old"] = prop(out["res_ok"], [_change("Owner", None, "a", "group")], 10)
        out["p_new"] = prop(out["res_ok"], [_change("Owner", "a", "b", "stack"), _change("Env", "x", "dev")], 5)
        out["p_drift"] = prop(res("drift", {"Owner": "changed-by-hand"}), [_change("Owner", None, "a", "group")], 5)
        out["p_ro"] = prop(res("ro", {"Owner": "a"}, account=ro), [_change("Owner", None, "a")], 5)
        out["p_del"] = prop(res("del", {"Owner": "a"}, deleted=True), [_change("Owner", None, "a")], 5)
        db.commit()
        return out
    finally:
        db.close()


def _wait(client, h, job_id):
    for _ in range(100):
        j = client.get(f"/api/jobs/{job_id}", headers=h).json()
        if j["status"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("job still running")


def test_campaign_preview_and_mass_rollback(client, auth_headers, fake_aws):
    from app.database import SessionLocal
    from app.models.audit import AuditEvent
    from app.models.inventory import Resource, ResourceEvent
    from app.models.remediation import Proposal

    h = auth_headers
    s = _seed()
    camp = next(c for c in client.get("/api/remediation/campaigns", headers=h).json()["items"] if c["id"] == s["job"])
    assert camp["type"] == "job" and camp["linked"] is True and camp["applied"] == 5 and camp["rolled_back"] == 0

    pv = client.post("/api/remediation/rollback/preview", headers=h, json={"job_id": s["job"]}).json()
    assert pv["will_rollback"] == 2 and pv["total"] == 5
    assert pv["by_status"] == {"ok": 2, "drift": 1, "read_only": 1, "deleted": 1}
    assert pv["by_evidence"] == {"group": 1, "stack": 1}
    first = next(x for x in pv["sample"] if x["proposal_id"] == s["p_new"])
    assert {"key": "Owner", "current": "b", "restore": "a"} in first["changes"]

    # Stale preview: refused, nothing written.
    tok = pv["token"]
    assert client.post("/api/remediation/rollback", headers=h, json={"job_id": s["job"], "expected": 3, "token": tok}).status_code == 409
    assert client.post("/api/remediation/rollback", headers=h,
                       json={"job_id": s["job"], "expected": 2, "token": "0" * 64}).status_code == 409  # same size, other set
    assert fake_aws == []

    r = client.post("/api/remediation/rollback", headers=h, json={"job_id": s["job"], "expected": 2, "token": tok})
    assert r.status_code == 202, r.text
    j = _wait(client, h, r.json()["job"]["id"])
    assert j["kind"] == "rollback" and j["result"]["applied"] == 2 and j["result"]["failed"] == 0
    assert fake_aws == [s["res_ok"], s["res_ok"]]  # latest proposal undone first, the deleted / read-only never touched

    db = SessionLocal()
    try:
        assert db.get(Proposal, s["p_new"]).status == db.get(Proposal, s["p_old"]).status == "rolled_back"
        assert db.get(Proposal, s["p_drift"]).status == "applied"
        assert json.loads(db.get(Resource, s["res_ok"]).tags_json) == {"Env": "x"}
        ev = db.query(ResourceEvent).filter(ResourceEvent.resource_id == s["res_ok"], ResourceEvent.kind == "rolled_back").all()
        assert len(ev) == 2 and all(json.loads(e.detail_json)["rollback_job_id"] == j["id"] for e in ev)
        assert db.query(AuditEvent).filter(AuditEvent.action == "remediation.mass_rollback", AuditEvent.target_id == j["id"]).count() == 1
        assert db.query(AuditEvent).filter(AuditEvent.action == "remediation.mass_rollback_refused").count() >= 1
    finally:
        db.close()

    items = client.get("/api/remediation/campaigns", headers=h).json()["items"]
    camp = next(c for c in items if c["id"] == s["job"])
    assert camp["applied"] == 3 and camp["rolled_back"] == 2
    assert any(c["type"] == "rollback" and c["id"] == j["id"] and c["rolled_back"] == 2 for c in items)
    assert any(x["id"] == j["id"] for x in client.get("/api/jobs?kind=rollback", headers=h).json()["items"])


def test_rollback_by_filter_and_rbac(client, auth_headers, fake_aws):
    h = auth_headers
    s = _seed()
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    # A filter rollback needs a period.
    assert client.post("/api/remediation/rollback/preview", headers=h, json={"evidence": ["group"]}).status_code == 422
    assert client.post("/api/remediation/rollback/preview", headers=h,
                       json={"applied_from": since, "evidence": ["bogus"]}).status_code == 422
    pv = client.post("/api/remediation/rollback/preview", headers=h,
                     json={"applied_from": since, "evidence": ["group"], "account_id": s["acc"]}).json()
    assert {x["proposal_id"] for x in pv["sample"]} == {s["p_old"], s["p_drift"]}
    # p_old sits under a later proposal (Owner=b on the inventory) that is not in the scope: drift, never overwritten.
    assert pv["will_rollback"] == 0 and pv["by_status"] == {"drift": 2}

    # RBAC: a viewer can preview but not roll back.
    email = f"view-{uuid.uuid4().hex[:6]}@example.com"
    assert client.post("/api/users", headers=h, json={"email": email, "username": email.split("@")[0], "full_name": "V",
                                                       "password": "Viewer-Test-123", "role": "viewer"}).status_code == 201
    tok = client.post("/api/auth/login", json={"username": email, "password": "Viewer-Test-123"}).json()["access_token"]
    vh = {"Authorization": f"Bearer {tok}"}
    assert client.post("/api/remediation/rollback/preview", headers=vh, json={"job_id": s["job"]}).status_code == 200
    assert client.post("/api/remediation/rollback", headers=vh,
                       json={"job_id": s["job"], "expected": 2, "token": "0" * 64}).status_code == 403
    # LIKE wildcards in the search are literal.
    assert client.post("/api/remediation/rollback/preview", headers=h,
                       json={"applied_from": since, "search": "_", "account_id": s["acc"]}).json()["total"] == 0
    assert fake_aws == []


def test_apply_job_links_the_proposals_it_applies(client, monkeypatch):
    import threading

    from test_autopilot_pause_and_breaker import _proposals

    from app.database import SessionLocal
    from app.models.remediation import Proposal
    from app.services import apply_campaign, remediation_service as rs

    monkeypatch.setattr(rs, "apply_proposal", lambda _db, prop, *_a, **_k: prop)  # no AWS call
    ids = _proposals(3)
    db = SessionLocal()
    try:
        apply_campaign.run(db, ids, "tester", auto_approve=False, max_parallel=1, progress=lambda *a, **k: None,
                           cancel=threading.Event(), job_id="job-link-test")
        db.expire_all()
        assert {db.get(Proposal, pid).applied_job_id for pid in ids} == {"job-link-test"}
    finally:
        db.close()


def _set_limits(**values):
    from app.database import SessionLocal
    from app.services.settings_service import get_platform_settings

    db = SessionLocal()
    try:
        s = get_platform_settings(db)
        before = {k: getattr(s, k) for k in values}
        for k, v in values.items():
            setattr(s, k, v)
        db.commit()
        return before
    finally:
        db.close()


@pytest.mark.skipif(os.environ.get("DATABASE_URL", "").startswith("postgresql"), reason="SQLite-only cap")
def test_rollback_workers_capped_under_sqlite(client, fake_aws, monkeypatch):
    """SQLite serializes writes: the accounts are rolled back at most `rollback_sqlite_workers` at a time."""
    import threading

    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import campaigns, remediation_service as rs

    assert campaigns.workers(5, 4, {"sqlite": True, "rollback_sqlite_workers": 2}) == (2, True)
    assert campaigns.workers(5, 4, {"sqlite": False, "rollback_sqlite_workers": 2}) == (4, False)
    assert campaigns.workers(1, 4, {"sqlite": True, "rollback_sqlite_workers": 2}) == (1, False)

    running, peak, lock = [0], [0], threading.Lock()
    execute = rs._execute

    def slow(*a, **kw):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1
        return execute(*a, **kw)

    monkeypatch.setattr(rs, "_execute", slow)
    db = SessionLocal()
    before = _set_limits(rollback_sqlite_workers=1)
    try:
        ids = []
        for _ in range(3):
            acc = Account(id=str(uuid.uuid4()), name=f"cap-{uuid.uuid4().hex[:6]}")
            rid = str(uuid.uuid4())
            db.add_all([acc, Resource(id=rid, arn=f"arn:aws:ec2:eu-west-1:1:instance/i-{rid[:8]}", account_id=acc.id,
                                      region="eu-west-1", service="ec2", resource_type="ec2:instance",
                                      tags_json=json.dumps({"Owner": "a"}))])
            p = Proposal(id=str(uuid.uuid4()), resource_id=rid, arn=f"arn:{rid}", status="applied", source="rule",
                         changes_json=json.dumps([_change("Owner", None, "a")]), before_tags_json="{}")
            db.add(p)
            ids.append(p.id)
        db.commit()
        out = campaigns.run(db, ids, "tester", "job-cap", {}, max_parallel=4, progress=lambda *a: None,
                            cancel=threading.Event())
        assert out["applied"] == 3 and out["failed"] == 0 and peak[0] == 1
        assert (out["guards"]["workers"], out["guards"]["max_parallel"], out["guards"]["sqlite_capped"]) == (1, 4, True)
    finally:
        _set_limits(**before)
        db.close()


def test_rollback_preview_is_rate_limited(client, auth_headers):
    """Each preview loads up to 4,000 rows: beyond the configured number per user and minute, 429."""
    from app.routers import _common

    s = _seed()
    before = _set_limits(rollback_preview_per_minute=2)
    _common._WINDOWS.clear()
    try:
        form = client.get("/api/settings/platform", headers=auth_headers).json()
        assert form["rollback_preview_per_minute"] == 2
        assert form["sqlite"] is not os.environ["DATABASE_URL"].startswith("postgresql")
        codes = [client.post("/api/remediation/rollback/preview", headers=auth_headers, json={"job_id": s["job"]}).status_code
                 for _ in range(3)]
        assert codes == [200, 200, 429]
        assert client.put("/api/settings/platform", headers=auth_headers, json=form | {"rollback_sqlite_workers": 9}).status_code == 422
        r = client.put("/api/settings/platform", headers=auth_headers, json=form | {"rollback_sqlite_workers": 1})
        assert r.status_code == 200 and r.json()["rollback_sqlite_workers"] == 1
        partial = client.put("/api/settings/platform", headers=auth_headers, json={"four_eyes": form["four_eyes"]}).json()
        assert partial["rollback_sqlite_workers"] == 1 and partial["rollback_preview_per_minute"] == 2
    finally:
        _set_limits(**before)
        _common._WINDOWS.clear()
