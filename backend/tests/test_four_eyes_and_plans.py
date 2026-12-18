import time
import uuid

import pytest

from test_api import _ensure_dimension, _insert_resource


def _set_four_eyes(value: bool) -> bool:
    from app.database import SessionLocal
    from app.services.settings_service import get_platform_settings

    db = SessionLocal()
    try:
        s = get_platform_settings(db)
        previous, s.four_eyes = s.four_eyes, value
        db.commit()
        return previous
    finally:
        db.close()


def test_autopilot_falls_back_to_propose_under_four_eyes(client, auth_headers, monkeypatch):
    from app.services import remediation_service

    def no_aws(*_a, **_k):
        raise AssertionError("autopilot must not apply anything under four-eyes")

    monkeypatch.setattr(remediation_service, "apply_many", no_aws)
    h = auth_headers
    project = f"fe-{uuid.uuid4().hex[:6]}"
    _insert_resource({"Environment": "prod", "Project": project})
    a = client.post("/api/agents", headers=h, json={"name": f"FourEyes {uuid.uuid4().hex[:4]}", "mode": "autopilot",
                                                    "dry_run": False, "engine": "rules", "schedule_cron": None,
                                                    "min_confidence": 0.5}).json()
    spec = {"scope": [{"field": "tag", "key": "Project", "op": "equals", "value": project}],
            "checks": [{"field": "tag", "key": "BillingCode", "op": "not_empty"}],
            "fixes": [{"key": "BillingCode", "value": "B-1"}], "confidence": 0.99}
    client.post(f"/api/agents/{a['id']}/skills", headers=h, json={"name": "billing", "spec": spec})
    previous = _set_four_eyes(True)
    try:
        run = client.post(f"/api/agents/{a['id']}/run", headers=h, json={"skip_scan": True, "max_changes_per_run": 5}).json()
        for _ in range(100):
            live = client.get(f"/api/agents/runs/{run['id']}", headers=h).json()
            if live["status"] != "running":
                break
            time.sleep(0.1)
    finally:
        _set_four_eyes(previous)
    assert live["status"] == "success", live["steps"]
    apply = live["progress"]["apply"]
    assert apply["four_eyes"] and apply["total"] == 0 and apply["applied"] == 0
    assert set(apply["held_by"]) == {"four_eyes"} and apply["held"] == live["proposals_created"] >= 1
    assert live["auto_applied"] == 0 and live["failed"] == 0
    assert any(s["step"] == "apply" and "Four-eyes" in s["message"] for s in live["steps"])


def test_copilot_plan_cannot_be_applied_twice(client, auth_headers, monkeypatch):
    from app.database import SessionLocal
    from app.models.ai import CopilotPlan
    from app.models.remediation import Proposal
    from app.models.user import User
    from app.services import copilot_plans as cp

    _ensure_dimension(client, auth_headers, "BillingCode")
    project = f"dbl-{uuid.uuid4().hex[:6]}"
    rid = _insert_resource({"Project": project, "Team": "fin"})
    db1, db2 = SessionLocal(), SessionLocal()
    try:
        plan = cp.tag_plan(db1, "admin@test.local", {"tags": [f"Project={project}"]},
                           [{"op": "set", "key": "BillingCode", "value": "B-9"}])
        user1 = db1.query(User).filter(User.email == "admin@test.local").one()
        user2 = db2.query(User).filter(User.email == "admin@test.local").one()
        # Second click: a session that loaded the plan while it was still a draft.
        stale = db2.get(CopilotPlan, plan.id)
        assert stale.status == "draft"

        cp.apply_plan(db1, plan, user1, "propose", [], None)
        assert plan.status == "proposed"
        with pytest.raises(cp.PlanError) as again:
            cp.apply_plan(db2, stale, user2, "propose", [], None)
        assert again.value.status_code == 409
        assert db1.query(Proposal).filter(Proposal.resource_id == rid, Proposal.status == "pending").count() == 1

        # A failure before anything is launched gives the plan back to its author.
        other = cp.tag_plan(db1, "admin@test.local", {"tags": [f"Project={project}"]},
                            [{"op": "set", "key": "Owner", "value": "a@b.io"}])

        def boom(*_a, **_k):
            raise RuntimeError("job queue down")

        monkeypatch.setattr(cp, "_start_apply", boom)
        with pytest.raises(RuntimeError):
            cp.apply_plan(db1, other, user1, "apply", [], None)
        db1.refresh(other)
        assert other.status == "draft" and other.job_id is None
    finally:
        db1.close()
        db2.close()
