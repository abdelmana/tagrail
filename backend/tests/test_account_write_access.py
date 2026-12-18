import json
import uuid

import pytest


def _no_aws(*_a, **_kw):
    raise AssertionError("AWS must not be called for a read-only account")


def _read_only_proposal(status: str = "approved") -> tuple[str, str, str]:
    """(account_id, resource_id, proposal_id) on a read-only account."""
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.models.remediation import Proposal

    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"ro-{uuid.uuid4().hex[:6]}", write_enabled=False)
        rid = str(uuid.uuid4())
        arn = f"arn:aws:ec2:eu-west-1:123456789012:instance/i-{rid[:8]}"
        res = Resource(id=rid, arn=arn, account_id=acc.id, region="eu-west-1", service="ec2", resource_type="ec2:instance",
                       name="ro-1", tags_json=json.dumps({}))
        prop = Proposal(id=str(uuid.uuid4()), resource_id=rid, arn=arn, status=status, before_tags_json="{}",
                        changes_json=json.dumps([{"op": "set", "key": "Owner", "from": None, "to": "team@acme.io"}]))
        db.add_all([acc, res, prop])
        db.commit()
        return acc.id, rid, prop.id
    finally:
        db.close()


@pytest.fixture
def no_aws(monkeypatch):
    from app.services import remediation_service, tagger

    monkeypatch.setattr(tagger, "aws_client", _no_aws)
    monkeypatch.setattr(remediation_service, "get_cached_session", _no_aws)


def test_tagger_refuses_read_only_account(client, no_aws):
    from app.models.account import Account
    from app.services import apply_errors, tagger

    with pytest.raises(tagger.TagError) as e:
        tagger.apply(None, Account(name="ro", write_enabled=False), "eu-west-1", "arn:x", {"Owner": "a"}, [])
    assert apply_errors.classify(str(e.value))["cause"] == "ReadOnly"


def test_apply_and_apply_many_refused_without_aws_call(client, no_aws):
    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.models.remediation import Proposal
    from app.services import remediation_service as rs

    _, rid, pid = _read_only_proposal()
    db = SessionLocal()
    try:
        with pytest.raises(rs.RemediationError) as e:
            rs.apply_proposal(db, db.get(Proposal, pid), "tester")
        assert e.value.status_code == 409 and "ReadOnlyAccount" in str(e.value.detail)
        db.expire_all()
        prop, res = db.get(Proposal, pid), db.get(Resource, rid)
        assert prop.status == "approved" and not res.waived  # stays open, the resource is not blamed

        out = rs.apply_many(db, [pid], "tester")
        assert out["applied"] == 0 and out["failed"] == 0 and out["read_only"] == 1 and not out["aborted"]
        assert out["read_only_accounts"][0]["account_id"] == res.account_id
        assert "ReadOnlyAccount" in out["read_only_accounts"][0]["error"]
        db.expire_all()
        assert db.get(Proposal, pid).status == "approved"
    finally:
        db.close()


def test_write_access_toggle_is_audited(client, auth_headers):
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.audit import AuditEvent

    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"wa-{uuid.uuid4().hex[:6]}")
        db.add(acc)
        db.commit()
        acc_id = acc.id
        assert acc.write_enabled is True  # default: unchanged behaviour for existing accounts
    finally:
        db.close()

    url = f"/api/accounts/{acc_id}/write-access"
    assert client.post(url, json={"write_enabled": False}).status_code == 401
    r = client.post(url, json={"write_enabled": False}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["account"]["write_enabled"] is False
    listed = client.get("/api/accounts", headers=auth_headers).json()["accounts"]
    assert next(a for a in listed if a["id"] == acc_id)["write_enabled"] is False

    db = SessionLocal()
    try:
        logs = db.query(AuditEvent).filter(AuditEvent.action == "account.write_access", AuditEvent.target_id == acc_id).all()
        assert len(logs) == 1 and json.loads(logs[0].detail_json)["write_enabled"] is False
    finally:
        db.close()


def test_account_can_be_created_read_only_in_one_call(client, auth_headers):
    from app.database import SessionLocal
    from app.models.audit import AuditEvent

    body = {"name": f"ro-new-{uuid.uuid4().hex[:6]}", "type": "local_profile", "profile_name": "p", "write_enabled": False}
    r = client.post("/api/accounts", json=body, headers=auth_headers)
    assert r.status_code == 201 and r.json()["account"]["write_enabled"] is False
    acc_id = r.json()["account"]["id"]

    db = SessionLocal()
    try:
        logs = db.query(AuditEvent).filter(AuditEvent.action == "account.create", AuditEvent.target_id == acc_id).all()
        assert len(logs) == 1 and json.loads(logs[0].detail_json)["write_enabled"] is False
        assert db.query(AuditEvent).filter(AuditEvent.action == "account.write_access", AuditEvent.target_id == acc_id).count() == 0
    finally:
        db.close()

    default = client.post("/api/accounts", json={**body, "name": body["name"] + "-rw", "write_enabled": None}, headers=auth_headers)
    assert default.status_code == 422  # explicit null is rejected, omitted stays writable
    rw = client.post("/api/accounts", json={k: v for k, v in body.items() if k != "write_enabled"} | {"name": body["name"] + "-rw"},
                     headers=auth_headers)
    assert rw.status_code == 201 and rw.json()["account"]["write_enabled"] is True


def test_read_only_covers_every_entry_of_the_same_aws_account(client, no_aws):
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.services import remediation_service as rs

    aws_id = str(uuid.uuid4().int)[:12]
    db = SessionLocal()
    try:
        ro = Account(id=str(uuid.uuid4()), name=f"ro-{uuid.uuid4().hex[:6]}", aws_account_id=aws_id, write_enabled=False)
        rw = Account(id=str(uuid.uuid4()), name=f"rw-{uuid.uuid4().hex[:6]}", aws_account_id=aws_id)
        db.add_all([ro, rw])
        db.commit()
        res = Resource(id=str(uuid.uuid4()), arn="arn:x", account_id=rw.id, region="eu-west-1")
        with pytest.raises(rs.RemediationError) as e:
            rs.ensure_writable(db, res)
        assert "ReadOnlyAccount" in str(e.value.detail)
    finally:
        db.close()
