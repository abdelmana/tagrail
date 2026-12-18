"""Automatic waivers: structured origin/cause, default review date, KPIs including them, bulk lift by cause.
Nothing is sent to AWS (remediation_service._execute is simulated) and no AI job runs (ai.jobs.start is simulated)."""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

DENIED = ("AccessDeniedException: User: arn:aws:sts::123456789012:assumed-role/tagrail-writer/s is not authorized "
          "to perform: kms:TagResource on resource: arn:aws:kms:eu-west-1:123456789012:key/k")


@pytest.fixture
def aws(monkeypatch):
    from app.services import remediation_service as rs

    def execute(_db, res, changes, expected_before):
        raise rs.RemediationError(502, DENIED)

    monkeypatch.setattr(rs, "_execute", execute)


@pytest.fixture
def jobs(monkeypatch):
    from app.ai import jobs as ai_jobs

    calls = []

    def start(_db, scope, actor, lang):
        calls.append(scope)
        return type("Job", (), {"id": "job-1"})()

    monkeypatch.setattr(ai_jobs, "start", start)
    return calls


def _seed(n=2):
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.models.remediation import Proposal

    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"aw-{uuid.uuid4().hex[:6]}", aws_account_id=str(uuid.uuid4().int)[:12])
        db.add(acc)
        out = {"acc": acc.id, "rids": [], "pids": []}
        for i in range(n):
            rid = str(uuid.uuid4())
            arn = f"arn:aws:kms:eu-west-1:123456789012:key/{uuid.uuid4().hex}"
            db.add(Resource(id=rid, arn=arn, account_id=acc.id, region="eu-west-1", service="kms", resource_type="kms:key",
                            name=f"key-{i}", tags_json="{}", compliant=False, score=40.0))
            prop = Proposal(id=str(uuid.uuid4()), resource_id=rid, arn=arn, status="approved", source="rule",
                            changes_json=json.dumps([{"op": "set", "key": "Owner", "from": None, "to": "team-a"}]),
                            before_tags_json="{}", decided_by="reviewer@example.com")
            db.add(prop)
            out["rids"].append(rid)
            out["pids"].append(prop.id)
        db.commit()
        return out
    finally:
        db.close()


def test_failure_waives_with_origin_cause_and_review_date(client, auth_headers, aws):
    from app.database import SessionLocal
    from app.models.inventory import Resource

    s = _seed(1)
    assert client.post(f"/api/remediation/proposals/{s['pids'][0]}/apply", headers=auth_headers).status_code == 502
    db = SessionLocal()
    try:
        r = db.get(Resource, s["rids"][0])
        assert r.waived and r.waiver_origin == "tagrail" and r.waiver_cause == "AccessDenied"
        until = r.waiver_until if r.waiver_until.tzinfo else r.waiver_until.replace(tzinfo=timezone.utc)
        assert timedelta(days=29) < until - datetime.now(timezone.utc) <= timedelta(days=30)
    finally:
        db.close()

    # A human waiver keeps no default review date and has no cause.
    rid = _seed(1)["rids"][0]
    body = client.post(f"/api/inventory/resources/{rid}/waive", json={"reason": "legacy stack"}, headers=auth_headers).json()
    assert body["waiver_origin"] == "user" and body["waiver_cause"] is None and body["waiver_until"] is None


def test_legacy_rows_derive_origin_and_cause():
    from app.models.inventory import Resource
    from app.services import waivers

    legacy = Resource(waived=True, waiver_by="tagrail", waiver_reason="Not taggable on AWS: InvalidParameterException")
    assert waivers.origin(legacy) == "tagrail" and waivers.cause(legacy) == "Unsupported"
    legacy.waiver_reason = "Remediation failed (InvalidState): resource busy"
    assert waivers.cause(legacy) == "InvalidState"
    human = Resource(waived=True, waiver_by="alice@example.com", waiver_reason="Remediation failed (Other): x")
    assert waivers.origin(human) == "user" and waivers.cause(human) is None


def test_kpis_include_auto_waivers_and_bulk_lift(client, auth_headers, aws, jobs):
    from app.database import SessionLocal
    from app.models.audit import AuditEvent
    from app.models.inventory import Resource, ResourceEvent
    from app.services import report_service

    s = _seed(3)
    for pid in s["pids"][:2]:
        client.post(f"/api/remediation/proposals/{pid}/apply", headers=auth_headers)
    human = s["rids"][2]
    client.post(f"/api/inventory/resources/{human}/waive", json={"reason": "accepted"}, headers=auth_headers)

    db = SessionLocal()
    try:
        k = report_service.live_kpis(db, account_id=s["acc"])
    finally:
        db.close()
    assert k["total"] == 0 and k["waived"] == 3 and k["auto_waived"] == 2
    assert k["compliance_rate"] is None and k["compliance_rate_with_auto"] == 0.0 and k["score_with_auto"] == 40.0

    summary = client.get("/api/inventory/waivers", params={"account_id": s["acc"]}, headers=auth_headers).json()
    assert summary["causes"] == [{"cause": "AccessDenied", "count": 2, "retryable": True}]

    scope = {"cause": "AccessDenied", "account_id": s["acc"]}
    preview = client.post("/api/inventory/waivers/lift-preview", json=scope, headers=auth_headers).json()
    assert preview["total"] == 2 and preview["retryable"] and preview["types"] == [{"type": "kms:key", "count": 2}]
    assert preview["accounts"][0]["name"].startswith("aw-")

    assert client.post("/api/inventory/waivers/lift", json=scope | {"expected": 5}, headers=auth_headers).status_code == 409
    out = client.post("/api/inventory/waivers/lift", json=scope | {"expected": 2}, headers=auth_headers).json()
    assert out == {"lifted": 2, "proposals_job_id": "job-1", "proposals_error": None}
    assert jobs[-1]["use_ai"] is False and sorted(jobs[-1]["resource_ids"]) == sorted(s["rids"][:2])

    db = SessionLocal()
    try:
        lifted = [db.get(Resource, rid) for rid in s["rids"][:2]]
        assert all(not r.waived and r.waiver_origin is None and r.waiver_until is None for r in lifted)
        assert db.get(Resource, human).waived  # human waivers are never lifted in bulk
        ev = db.query(ResourceEvent).filter(ResourceEvent.resource_id == s["rids"][0], ResourceEvent.kind == "waiver_lifted").one()
        assert json.loads(ev.detail_json)["cause"] == "AccessDenied"
        entry = db.query(AuditEvent).filter(AuditEvent.action == "inventory.waivers_lift").order_by(AuditEvent.at.desc()).first()
        assert entry is not None and json.loads(entry.detail_json)["lifted"] == 2
    finally:
        db.close()


def test_lift_requires_waive_permission(client):
    r = client.post("/api/inventory/waivers/lift", json={"cause": "AccessDenied", "expected": 1})
    assert r.status_code in (401, 403)


def _backfill_module():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "app" / "migrations" / "versions" / "0017_waiver_backfill.py"
    spec = importlib.util.spec_from_file_location("waiver_backfill_0017", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_backfill_keeps_lift_preview_and_gives_a_review_date(client, auth_headers):
    """Rows waived before the structured columns get them stored; lift-preview (SQL) finds what the derivation
    (Python) found, automatic waivers without a date get J+30, human ones are untouched."""
    from app.database import SessionLocal, engine
    from app.models.inventory import Resource
    from app.services import waivers

    s = _seed(6)
    reasons = ["Not taggable on AWS: InvalidParameterException", "Remediation failed (AccessDenied): x",
               "Remediation failed (AccessDenied): y", "Remediation failed (InvalidState): busy", "something else"]
    db = SessionLocal()
    try:
        for rid, reason in zip(s["rids"], reasons):
            r = db.get(Resource, rid)
            r.waived, r.waiver_by, r.waiver_reason = True, "tagrail", reason  # legacy: no origin, cause nor date
        human = db.get(Resource, s["rids"][5])
        human.waived, human.waiver_by, human.waiver_reason = True, "alice@example.com", "Remediation failed (Other): z"
        db.commit()
        before = {c["cause"]: c["count"] for c in waivers.summary(db, s["acc"])["causes"]}
    finally:
        db.close()
    assert before == {"Unsupported": 1, "AccessDenied": 2, "InvalidState": 1, "Other": 1}

    mod = _backfill_module()
    with engine.begin() as conn:
        assert mod.backfill(conn) >= 6
    with engine.begin() as conn:
        assert mod.backfill(conn) == 0  # idempotent

    db = SessionLocal()
    try:
        after = {c: waivers.lift_preview(db, c, s["acc"])["total"] for c in before}
        assert after == before
        rows = {rid: db.get(Resource, rid) for rid in s["rids"]}
        auto = [rows[rid] for rid in s["rids"][:5]]
        assert all(r.waiver_origin == "tagrail" and r.waiver_until is not None for r in auto)
        until = auto[0].waiver_until if auto[0].waiver_until.tzinfo else auto[0].waiver_until.replace(tzinfo=timezone.utc)
        assert timedelta(days=29) < until - datetime.now(timezone.utc) <= timedelta(days=30)
        h = rows[s["rids"][5]]
        assert h.waiver_origin == "user" and h.waiver_cause is None and h.waiver_until is None
        assert waivers.lift_preview(db, "Other", s["acc"])["total"] == 1  # never the human waiver
    finally:
        db.close()


def test_lift_preview_is_rate_limited(client, auth_headers):
    from app.routers import _common
    from app.services import waivers

    _common._WINDOWS.clear()
    try:
        scope = {"cause": "AccessDenied"}
        codes = [client.post("/api/inventory/waivers/lift-preview", json=scope, headers=auth_headers).status_code
                 for _ in range(waivers.LIFT_PREVIEWS_PER_MINUTE + 1)]
        assert codes[:-1] == [200] * waivers.LIFT_PREVIEWS_PER_MINUTE and codes[-1] == 429
    finally:
        _common._WINDOWS.clear()
