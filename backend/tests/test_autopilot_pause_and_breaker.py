import json
import time
import uuid

import pytest

from test_api import _insert_resource


def _proposals(n: int) -> list[str]:
    """n approved proposals on one writable account (nothing is sent to AWS: apply_proposal is monkeypatched)."""
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.models.remediation import Proposal

    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"br-{uuid.uuid4().hex[:6]}")
        db.add(acc)
        ids = []
        for _ in range(n):
            rid = str(uuid.uuid4())
            arn = f"arn:aws:ec2:eu-west-1:123456789012:instance/i-{rid[:8]}"
            db.add(Resource(id=rid, arn=arn, account_id=acc.id, region="eu-west-1", service="ec2",
                            resource_type="ec2:instance", name=rid[:8], tags_json="{}"))
            prop = Proposal(id=str(uuid.uuid4()), resource_id=rid, arn=arn, status="approved", before_tags_json="{}",
                            changes_json=json.dumps([{"op": "set", "key": "Owner", "from": None, "to": "team@acme.io"}]))
            db.add(prop)
            ids.append(prop.id)
        db.commit()
        return ids
    finally:
        db.close()


@pytest.fixture
def fake_apply(monkeypatch):
    """Replace the AWS write by a scripted outcome: errors[i] is raised for the i-th attempt (None = success)."""
    from app.services import remediation_service as rs

    calls: list[str] = []

    def install(errors: list[str | None]):
        calls.clear()
        def apply_proposal(_db, prop, _actor, auto_approve=False, defer_access_denied=False):
            i = len(calls)
            calls.append(prop.id)
            err = errors[i] if i < len(errors) else None
            if err:
                raise rs.RemediationError(502, err)
            return prop
        monkeypatch.setattr(rs, "apply_proposal", apply_proposal)
        return calls

    return install


DENIED = "AccessDenied: User is not authorized to perform: tag:TagResources"


def test_breaker_stops_the_run_on_access_denied_rate(client, fake_apply):
    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import remediation_service as rs

    ids = _proposals(15)
    calls = fake_apply([DENIED] * 15)
    db = SessionLocal()
    try:
        out = rs.apply_many(db, ids, "tester", max_parallel=1)
        assert len(calls) == rs.ACCESS_DENIED_MIN_ATTEMPTS  # nothing else sent once the breaker fired
        [trip] = out["access_denied"]
        assert trip["denied"] == trip["attempted"] == rs.ACCESS_DENIED_MIN_ATTEMPTS and trip["account"].startswith("br-")
        assert "AccessDenied" in trip["error"] and not out["aborted"]
        assert out["failed"] == 10 and out["skipped"] == 5
        db.expire_all()
        assert all(db.get(Proposal, pid).status == "approved" for pid in ids)  # broken role: everything stays open
        assert not any(db.get(Resource, db.get(Proposal, pid).resource_id).waived for pid in ids)  # and nothing is waived
    finally:
        db.close()


def test_breaker_stops_only_the_denied_account(client, monkeypatch):
    """Account A refuses every write, account B is healthy: A stops at the threshold, B is fully applied."""
    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import remediation_service as rs

    ids_a, ids_b = _proposals(15), _proposals(15)
    denied_ids, calls = set(ids_a), []

    def apply_proposal(_db, prop, _actor, auto_approve=False, defer_access_denied=False):
        calls.append(prop.id)
        if prop.id in denied_ids:
            raise rs.RemediationError(502, DENIED)
        prop.status = "applied"
        return prop
    monkeypatch.setattr(rs, "apply_proposal", apply_proposal)
    db = SessionLocal()
    try:
        # B's successes come first in the batch: a shared counter would have kept A under the 50 % rate.
        out = rs.apply_many(db, ids_b + ids_a, "tester", max_parallel=2)
        account_a = db.get(Resource, db.get(Proposal, ids_a[0]).resource_id).account_id
        assert [t["account_id"] for t in out["access_denied"]] == [account_a]
        assert out["applied"] == 15 and out["failed"] == rs.ACCESS_DENIED_MIN_ATTEMPTS and out["skipped"] == 5
        assert sum(pid in denied_ids for pid in calls) == rs.ACCESS_DENIED_MIN_ATTEMPTS
        db.expire_all()
        assert all(db.get(Proposal, pid).status == "approved" for pid in ids_a)  # A stays open for a retry
        assert not any(db.get(Resource, db.get(Proposal, pid).resource_id).waived for pid in ids_a)  # and is not waived
    finally:
        db.close()


def test_breaker_ignores_low_rate_and_connection_errors(client, fake_apply):
    from app.database import SessionLocal
    from app.services import remediation_service as rs

    # 4 AccessDenied out of 12 writes (33 %) stays under the threshold.
    ids = _proposals(12)
    fake_apply([DENIED, None, None] * 4)
    db = SessionLocal()
    try:
        out = rs.apply_many(db, ids, "tester", max_parallel=1)
        assert out["access_denied"] is None and out["applied"] == 8 and out["failed"] == 4
    finally:
        db.close()

    # Connection errors stop the account through their own breaker, not the AccessDenied one.
    ids = _proposals(5)
    fake_apply(["Could not connect to the endpoint URL"] * 5)
    db = SessionLocal()
    try:
        out = rs.apply_many(db, ids, "tester", max_parallel=1)
        assert out["access_denied"] is None and len(out["aborted"]) == 1
    finally:
        db.close()


def test_guards_are_configurable(client, auth_headers, fake_apply):
    """Settings › Platform drives both per-account breakers; a partial save keeps them; out-of-range values are refused."""
    from app.database import SessionLocal
    from app.services import remediation_service as rs

    form = client.get("/api/settings/platform", headers=auth_headers).json()
    assert (form["apply_denied_min_attempts"], form["apply_denied_max_rate_pct"], form["apply_max_connection_errors"])         == (rs.ACCESS_DENIED_MIN_ATTEMPTS, rs.ACCESS_DENIED_MAX_RATE_PCT, rs.MAX_CONNECTION_ERRORS)
    bad = client.put("/api/settings/platform", headers=auth_headers, json=form | {"apply_denied_max_rate_pct": 5})
    assert bad.status_code == 422
    try:
        r = client.put("/api/settings/platform", headers=auth_headers,
                       json=form | {"apply_denied_min_attempts": 4, "apply_max_connection_errors": 2})
        assert r.status_code == 200 and r.json()["apply_denied_min_attempts"] == 4
        partial = client.put("/api/settings/platform", headers=auth_headers, json={"four_eyes": form["four_eyes"]}).json()
        assert partial["apply_denied_min_attempts"] == 4 and partial["apply_max_connection_errors"] == 2

        db = SessionLocal()
        try:
            calls = fake_apply([DENIED] * 15)
            out = rs.apply_many(db, _proposals(15), "tester", max_parallel=1)
            assert len(calls) == 4 and out["access_denied"][0]["attempted"] == 4
            assert out["guards"]["apply_denied_min_attempts"] == 4  # shown with the stop message
            calls = fake_apply(["Could not connect to the endpoint URL"] * 5)
            out = rs.apply_many(db, _proposals(5), "tester", max_parallel=1)
            assert len(calls) == 2 and len(out["aborted"]) == 1
        finally:
            db.close()
    finally:
        client.put("/api/settings/platform", headers=auth_headers, json=form)


def test_pause_endpoint_is_protected_and_audited(client, auth_headers):
    from app.database import SessionLocal
    from app.models.audit import AuditEvent

    assert client.post("/api/settings/autopilot-pause", json={"paused": True}).status_code == 401
    try:
        r = client.post("/api/settings/autopilot-pause", json={"paused": True}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["autopilot_paused"] is True and r.json()["autopilot_paused_by"]
        # The settings form does not carry the switch: saving it never resumes the autopilots.
        form = client.get("/api/settings/platform", headers=auth_headers).json()
        saved = client.put("/api/settings/platform", headers=auth_headers, json=form | {"autopilot_paused": False}).json()
        assert saved["autopilot_paused"] is True
    finally:
        r = client.post("/api/settings/autopilot-pause", json={"paused": False}, headers=auth_headers)
    assert r.json()["autopilot_paused"] is False and r.json()["autopilot_paused_by"] is None
    db = SessionLocal()
    try:
        logs = db.query(AuditEvent).filter(AuditEvent.action == "settings.autopilot_pause").order_by(AuditEvent.at).all()
        assert [json.loads(e.detail_json)["paused"] for e in logs[-2:]] == [True, False]
    finally:
        db.close()


def test_paused_autopilot_falls_back_to_propose(client, auth_headers, monkeypatch):
    from app.services import remediation_service

    def no_aws(*_a, **_k):
        raise AssertionError("a paused autopilot must not apply anything")

    monkeypatch.setattr(remediation_service, "apply_many", no_aws)
    h = auth_headers
    project = f"pa-{uuid.uuid4().hex[:6]}"
    _insert_resource({"Environment": "prod", "Project": project})
    a = client.post("/api/agents", headers=h, json={"name": f"Paused {uuid.uuid4().hex[:4]}", "mode": "autopilot",
                                                    "dry_run": False, "engine": "rules", "schedule_cron": None,
                                                    "min_confidence": 0.5}).json()
    spec = {"scope": [{"field": "tag", "key": "Project", "op": "equals", "value": project}],
            "checks": [{"field": "tag", "key": "BillingCode", "op": "not_empty"}],
            "fixes": [{"key": "BillingCode", "value": "B-1"}], "confidence": 0.99}
    client.post(f"/api/agents/{a['id']}/skills", headers=h, json={"name": "billing", "spec": spec})
    client.post("/api/settings/autopilot-pause", json={"paused": True}, headers=h)
    try:
        run = client.post(f"/api/agents/{a['id']}/run", headers=h, json={"skip_scan": True, "max_changes_per_run": 5}).json()
        for _ in range(100):
            live = client.get(f"/api/agents/runs/{run['id']}", headers=h).json()
            if live["status"] != "running":
                break
            time.sleep(0.1)
    finally:
        client.post("/api/settings/autopilot-pause", json={"paused": False}, headers=h)
    assert live["status"] == "success", live["steps"]
    apply = live["progress"]["apply"]
    assert apply["autopilot_paused"] and apply["total"] == 0 and apply["applied"] == 0
    assert set(apply["held_by"]) == {"autopilot_paused"} and apply["held"] == live["proposals_created"] >= 1
    assert any(s["step"] == "apply" and "paused" in s["message"] for s in live["steps"])


def test_isolated_access_denied_is_still_waived(client, monkeypatch):
    """Below the breaker threshold, an AccessDenied keeps its usual handling: failed proposal, resource waived."""
    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import remediation_service as rs

    ids = _proposals(3)

    def execute(_db, res, _changes, expected_before=None):
        if res.id == db.get(Proposal, ids[0]).resource_id:
            raise rs.RemediationError(502, DENIED)
        return {}, {"Owner": "team@acme.io"}

    monkeypatch.setattr(rs, "ensure_writable", lambda *_a: None)
    monkeypatch.setattr(rs, "_execute", execute)
    monkeypatch.setattr(rs, "reevaluate_resource", lambda *_a: None)
    db = SessionLocal()
    try:
        out = rs.apply_many(db, ids, "tester", max_parallel=1)
        assert out["access_denied"] is None and out["applied"] == 2 and out["failed"] == 1
        db.expire_all()
        prop = db.get(Proposal, ids[0])
        assert prop.status == "failed" and db.get(Resource, prop.resource_id).waived
    finally:
        db.close()


def test_pause_stops_a_run_already_applying(client, auth_headers, monkeypatch):
    from app.services import agent_service, remediation_service

    seen = {}

    def fake_apply_many(_db, ids, _actor, *, progress=None, cancel=None, **_kw):
        client.post("/api/settings/autopilot-pause", json={"paused": True}, headers=auth_headers)
        progress(1, 1, 0)
        seen["cancelled"] = cancel.is_set()
        return {"applied": 1, "failed": 0, "skipped": len(ids) - 1, "unreachable": 0, "errors": [], "read_only": 0,
                "read_only_accounts": [], "accounts": 1, "cancelled": True, "aborted": [], "access_denied": None}

    monkeypatch.setattr(remediation_service, "apply_many", fake_apply_many)
    monkeypatch.setattr(agent_service, "PAUSE_CHECK_S", 0)
    h = auth_headers
    project = f"pl-{uuid.uuid4().hex[:6]}"
    _insert_resource({"Environment": "prod", "Project": project})
    a = client.post("/api/agents", headers=h, json={"name": f"Live {uuid.uuid4().hex[:4]}", "mode": "autopilot",
                                                    "dry_run": False, "engine": "rules", "schedule_cron": None,
                                                    "min_confidence": 0.5}).json()
    spec = {"scope": [{"field": "tag", "key": "Project", "op": "equals", "value": project}],
            "checks": [{"field": "tag", "key": "BillingCode", "op": "not_empty"}],
            "fixes": [{"key": "BillingCode", "value": "B-1"}], "confidence": 0.99, "auto_apply": True}
    client.post(f"/api/agents/{a['id']}/skills", headers=h, json={"name": "billing", "spec": spec})
    try:
        run = client.post(f"/api/agents/{a['id']}/run", headers=h, json={"skip_scan": True, "max_changes_per_run": 5}).json()
        for _ in range(100):
            live = client.get(f"/api/agents/runs/{run['id']}", headers=h).json()
            if live["status"] != "running":
                break
            time.sleep(0.1)
    finally:
        client.post("/api/settings/autopilot-pause", json={"paused": False}, headers=h)
    assert live["status"] == "success", live["steps"]
    assert seen.get("cancelled") is True and live["progress"]["apply"]["autopilot_paused"]
    assert any(s["step"] == "apply" and "paused during the run" in s["message"] for s in live["steps"])
