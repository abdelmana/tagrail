"""AWS errors page: failures stored in database, groups, fix snippets, retry, CSV. Nothing is sent to AWS
(remediation_service._execute is simulated)."""
import json
import uuid

import pytest

KMS_DENIED = ("AccessDeniedException: User: arn:aws:sts::123456789012:assumed-role/tagrail-writer/botocore-session-1 "
              "is not authorized to perform: kms:TagResource on resource: arn:aws:kms:eu-west-1:123456789012:key/{key} "
              "because no resource-based policy allows the kms:TagResource action")
NOT_FOUND = "ResourceNotFoundException: Cannot find resource"


@pytest.fixture
def aws(monkeypatch):
    """errors[resource_id] = message raised by the next write; otherwise the write succeeds."""
    from app.services import remediation_service as rs
    from app.services.rules_engine import apply_changes

    errors: dict[str, str] = {}

    def execute(_db, res, changes, expected_before):
        if res.id in errors:
            raise rs.RemediationError(502, errors[res.id])
        current = json.loads(res.tags_json or "{}")
        return current, apply_changes(current, changes)

    monkeypatch.setattr(rs, "_execute", execute)
    return errors


def _seed(rtype="kms:key", read_only=False):
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource
    from app.models.remediation import Proposal

    db = SessionLocal()
    try:
        # Distinct AWS account per seed: a read-only entry makes every entry of the same AWS account read-only.
        acc = Account(id=str(uuid.uuid4()), name=f"err-{uuid.uuid4().hex[:6]}", aws_account_id=str(uuid.uuid4().int)[:12],
                      write_enabled=not read_only)
        rid, key = str(uuid.uuid4()), uuid.uuid4().hex
        arn = f"arn:aws:kms:eu-west-1:123456789012:key/{key}"
        db.add_all([acc, Resource(id=rid, arn=arn, account_id=acc.id, region="eu-west-1", service=rtype.split(":")[0],
                                  resource_type=rtype, name=f"=cmd|{key[:6]}", tags_json="{}")])
        prop = Proposal(id=str(uuid.uuid4()), resource_id=rid, arn=arn, status="approved", source="rule",
                        changes_json=json.dumps([{"op": "set", "key": "Owner", "from": None, "to": "team-a"}]),
                        before_tags_json="{}", decided_by="reviewer@example.com")
        db.add(prop)
        db.commit()
        return {"acc": acc.id, "rid": rid, "pid": prop.id, "key": key}
    finally:
        db.close()


def _apply(client, h, pid):
    return client.post(f"/api/remediation/proposals/{pid}/apply", headers=h)


def test_details_and_counterpart():
    from app.services.apply_errors import details
    from app.services.aws_errors import counterpart

    d = details(KMS_DENIED.format(key="k"))
    assert d == {"policy": "resource", "principal": "arn:aws:iam::123456789012:role/tagrail-writer", "policy_arn": None}
    scp = details("User: arn:aws:sts::1:assumed-role/r/s is not authorized to perform: SNS:TagResource on resource: x "
                  "with an explicit deny in a service control policy: arn:aws:organizations::111122223333:policy/o-a/p-b")
    assert scp["policy"] == "scp" and scp["policy_arn"] == "arn:aws:organizations::111122223333:policy/o-a/p-b"
    assert details("ThrottlingException: Rate exceeded") == {"policy": None, "principal": None, "policy_arn": None}
    assert counterpart("kms:TagResource") == "kms:UntagResource"
    assert counterpart("sagemaker:AddTags") == "sagemaker:RemoveTags"
    assert counterpart("kinesis:AddTagsToStream") == "kinesis:RemoveTagsFromStream"
    assert counterpart("codebuild:UpdateProject") is None


def test_failure_stored_grouped_fixed_and_retried(client, auth_headers, aws):
    from app.database import SessionLocal
    from app.models.inventory import Resource, ResourceEvent
    from app.models.remediation import ApplyError, Proposal

    h = auth_headers
    s = _seed()
    aws[s["rid"]] = KMS_DENIED.format(key=s["key"])
    assert _apply(client, h, s["pid"]).status_code == 502
    db = SessionLocal()
    try:
        e = db.query(ApplyError).filter(ApplyError.resource_id == s["rid"]).one()
        assert (e.cause, e.missing_action, e.policy, e.handled, e.account_id) == \
            ("AccessDenied", "kms:TagResource", "resource", "waived", s["acc"])
        assert e.principal == "arn:aws:iam::123456789012:role/tagrail-writer" and e.resolved_at is None
        assert db.get(Resource, s["rid"]).waiver_by == "tagrail"
    finally:
        db.close()

    q = {"account_id": s["acc"]}
    g = client.get("/api/remediation/errors/groups", headers=h, params=q).json()
    assert g["kpi"]["open"] == 1 and g["kpi"]["by_cause"] == {"AccessDenied": 1}
    [grp] = g["items"]
    assert (grp["cause"], grp["action"], grp["policy"], grp["open"], grp["retryable"]) == \
        ("AccessDenied", "kms:TagResource", "resource", 1, 1)
    by_type = client.get("/api/remediation/errors/groups", headers=h, params=q | {"group_by": "type"}).json()["items"]
    assert [x["resource_type"] for x in by_type] == ["kms:key"]

    fix = client.get("/api/remediation/errors/fix", headers=h,
                     params=q | {"cause": "AccessDenied", "action": "kms:TagResource"}).json()
    assert fix["kind"] == "kms_key_policy" and fix["role_known"]
    statement = json.loads(fix["snippets"][0]["code"])
    assert statement["Principal"] == {"AWS": "arn:aws:iam::123456789012:role/tagrail-writer"}
    assert "kms:TagResource" in statement["Action"] and statement["Resource"] == "*"
    assert s["key"] in fix["snippets"][1]["code"]

    rows = client.get("/api/remediation/errors", headers=h, params=q).json()
    assert rows["total"] == 1 and rows["items"][0]["proposal_status"] == "failed"

    csv = client.get("/api/remediation/errors/export.csv", headers=h, params=q)
    assert csv.status_code == 200 and "kms:TagResource" in csv.text and "'=cmd|" in csv.text  # CSV injection escaped

    pv = client.post("/api/remediation/errors/retry/preview", headers=h, json=q).json()
    assert pv["will_retry"] == 1 and pv["waived"] == 1 and not pv["needs_approval"]
    bad = client.post("/api/remediation/errors/retry", headers=h, json=q | {"expected": 1, "token": "0" * 64})
    assert bad.status_code == 409

    del aws[s["rid"]]  # the key policy was fixed on AWS
    r = client.post("/api/remediation/errors/retry", headers=h, json=q | {"expected": 1, "token": pv["token"]})
    assert r.status_code == 202 and r.json()["job"]
    for _ in range(100):
        if client.get(f"/api/jobs/{r.json()['job']['id']}", headers=h).json()["status"] != "running":
            break
    db = SessionLocal()
    try:
        assert db.get(Proposal, s["pid"]).status == "applied"
        res = db.get(Resource, s["rid"])
        assert not res.waived and res.waiver_by is None
        ev = db.query(ResourceEvent).filter(ResourceEvent.resource_id == s["rid"], ResourceEvent.kind == "remediated").one()
        assert json.loads(ev.detail_json)["waiver_lifted"].startswith("Remediation failed (AccessDenied)")
        assert db.query(ApplyError).filter(ApplyError.resource_id == s["rid"]).one().resolution == "succeeded"
    finally:
        db.close()
    g = client.get("/api/remediation/errors/groups", headers=h, params=q | {"status": "all"}).json()
    assert g["kpi"]["open"] == 0 and g["items"][0]["resolved"] == 1


def test_newer_failure_supersedes_and_retry_rules(client, auth_headers, aws):
    from app.database import SessionLocal
    from app.models.remediation import ApplyError, Proposal
    from app.services import aws_errors, remediation_service as rs

    h = auth_headers
    s = _seed(rtype="backup:backup-plan")
    db = SessionLocal()
    try:
        prop = db.get(Proposal, s["pid"])
        aws[s["rid"]] = "ThrottlingException: Rate exceeded"
        with pytest.raises(rs.RemediationError):
            rs.apply_proposal(db, prop, "ops@example.com")
        aws[s["rid"]] = NOT_FOUND
        prop.status = "approved"
        db.commit()
        with pytest.raises(rs.RemediationError):
            rs.apply_proposal(db, prop, "ops@example.com")
        rows = db.query(ApplyError).filter(ApplyError.resource_id == s["rid"]).order_by(ApplyError.at).all()
        assert [(e.cause, e.resolution) for e in rows] == [("Throttling", "superseded"), ("NotFound", "deleted")]
        assert aws_errors.groups(db, aws_errors.ErrorFilter(account_id=s["acc"]), "cause")["kpi"]["open"] == 0
    finally:
        db.close()
    assert client.post("/api/remediation/errors/retry/preview", headers=h,
                       json={"cause": "NotFound"}).status_code == 422

    ro = _seed(read_only=True)
    db = SessionLocal()
    try:
        prop = db.get(Proposal, ro["pid"])
        aws[ro["rid"]] = KMS_DENIED.format(key=ro["key"])
        prop_status = prop.status
        with pytest.raises(rs.RemediationError):
            rs.apply_proposal(db, prop, "ops@example.com")  # refused by Tagrail: ReadOnly, the proposal stays open
        assert prop_status == db.get(Proposal, ro["pid"]).status
    finally:
        db.close()
    pv = client.post("/api/remediation/errors/retry/preview", headers=h, json={"account_id": ro["acc"]}).json()
    assert pv["will_retry"] == 0 and pv["excluded"] == {"read_only": 1}


def test_retry_under_four_eyes_reopens_without_applying(client, auth_headers, aws):
    from app.database import SessionLocal
    from app.models.remediation import Proposal

    h = auth_headers
    s = _seed()
    aws[s["rid"]] = KMS_DENIED.format(key=s["key"])
    _apply(client, h, s["pid"])
    del aws[s["rid"]]
    four_eyes = client.get("/api/settings/platform", headers=h).json()["four_eyes"]
    client.put("/api/settings/platform", headers=h, json={"four_eyes": True})
    try:
        q = {"account_id": s["acc"]}
        pv = client.post("/api/remediation/errors/retry/preview", headers=h, json=q).json()
        assert pv["needs_approval"]
        r = client.post("/api/remediation/errors/retry", headers=h, json=q | {"expected": 1, "token": pv["token"]}).json()
        assert r["needs_approval"] and r["job"] is None
        db = SessionLocal()
        try:
            p = db.get(Proposal, s["pid"])
            assert p.status == "pending" and p.decided_by is None
        finally:
            db.close()
    finally:
        client.put("/api/settings/platform", headers=h, json={"four_eyes": four_eyes})


def test_import_journal_is_idempotent(tmp_path):
    from app.database import SessionLocal
    from app.models.remediation import ApplyError
    from app.services import aws_errors

    s = _seed()
    lines = [{"at": f"2026-10-0{d}T10:00:00+00:00", "cause": c, "resource_id": s["rid"], "proposal_id": s["pid"],
              "arn": f"arn:x:{d}", "error": msg, "resource_type": "kms:key", "aws_account_id": "123456789012"}
             for d, c, msg in ((1, "Other", "InternalServiceException:"), (2, "AccessDenied", KMS_DENIED.format(key="k")))]
    path = tmp_path / "journal.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n", encoding="utf-8")
    db = SessionLocal()
    try:
        assert aws_errors.import_journal(db, str(path))["added"] == 2
        assert aws_errors.import_journal(db, str(path))["added"] == 0
        rows = db.query(ApplyError).filter(ApplyError.resource_id == s["rid"]).order_by(ApplyError.at).all()
        assert [(e.cause, e.resolution, e.account_id) for e in rows] == \
            [("Other", "superseded", s["acc"]), ("AccessDenied", None, s["acc"])]
        assert rows[1].principal == "arn:aws:iam::123456789012:role/tagrail-writer"
    finally:
        db.close()


def _reference_groups(db, f, group_by):
    """The former row-by-row aggregation: the SQL version must give the same groups and totals."""
    from collections import Counter
    from datetime import datetime, timedelta, timezone

    from app.models.remediation import ApplyError
    from app.services.apply_errors import RETRYABLE_CAUSES
    from app.services.aws_errors import NONE, _aware, is_open, query

    month = datetime.now(timezone.utc) - timedelta(days=30)
    kpi = {"open": 0, "resources": set(), "accounts": set(), "resolved_30d": 0, "by_cause": Counter()}
    out = {}
    for e, r in query(db, f, "all").order_by(ApplyError.at.desc()):
        opened = is_open(e, r)
        if opened:
            kpi["open"] += 1
            kpi["resources"].add(e.resource_id or e.arn or "")
            kpi["accounts"].add(e.account_id or "")
            kpi["by_cause"][e.cause] += 1
        elif e.resolved_at and _aware(e.resolved_at) >= month:
            kpi["resolved_30d"] += 1
        if (f.status == "open" and not opened) or (f.status == "resolved" and opened):
            continue
        k = {"account": (e.account_id,), "type": (e.resource_type,)}.get(group_by, (e.cause, e.missing_action))
        g = out.setdefault(k, {"key": "|".join(x or NONE for x in k), "open": 0, "resolved": 0, "retryable": 0,
                               "res": set(), "acc": set(), "types": Counter(), "causes": Counter(), "pol": Counter()})
        g["open" if opened else "resolved"] += 1
        g["retryable"] += opened and e.cause in RETRYABLE_CAUSES
        g["res"].add(e.resource_id or e.arn or "")
        g["acc"].add(e.account_id or "")
        g["types"][e.resource_type or ""] += 1
        g["causes"][e.cause] += 1
        if e.policy:
            g["pol"][e.policy] += 1
    items = sorted(({"key": g["key"], "open": g["open"], "resolved": g["resolved"], "retryable": g["retryable"],
                     "resources": len(g["res"]), "accounts": len(g["acc"]),
                     "types": [{"type": t, "count": n} for t, n in g["types"].most_common(3)],
                     "causes": dict(g["causes"]), "policy": (g["pol"].most_common(1) or [(None, 0)])[0][0]}
                    for g in out.values()), key=lambda g: (-g["open"], -g["resolved"]))
    return items, {"open": kpi["open"], "resources": len(kpi["resources"]), "accounts": len(kpi["accounts"]),
                   "resolved_30d": kpi["resolved_30d"], "by_cause": dict(kpi["by_cause"])}


def test_groups_aggregated_in_sql_match_row_by_row():
    from datetime import datetime, timedelta, timezone

    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.models.remediation import ApplyError
    from app.services import aws_errors

    s, t = _seed(), _seed(rtype="sns:topic")
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        extra = [Resource(id=str(uuid.uuid4()), arn=f"arn:aws:sns:eu-west-1:123456789012:t{uuid.uuid4().hex[:8]}",
                          account_id=s["acc"], region="eu-west-1", service="sns", resource_type="sns:topic",
                          tags_json="{}", deleted_at=now if i == 0 else None) for i in range(3)]
        db.add_all(extra)
        db.flush()
        identity = {"cause": "AccessDenied", "missing_action": "sns:TagResource", "policy": "identity"}

        def err(acc, rid, hours, rtype="sns:topic", **kw):
            db.add(ApplyError(at=now - timedelta(hours=hours), account_id=acc, resource_id=rid, resource_type=rtype,
                              arn=f"arn:aws:sns:eu-west-1:123456789012:{uuid.uuid4().hex[:8]}", **kw))

        err(s["acc"], extra[1].id, 1, **identity)
        err(s["acc"], extra[1].id, 9, **identity, resolved_at=now - timedelta(hours=1), resolution="superseded")
        err(s["acc"], extra[2].id, 2, **identity, principal="arn:aws:iam::123456789012:role/w")
        err(s["acc"], s["rid"], 3, rtype="kms:key", cause="AccessDenied", missing_action="kms:TagResource",
            policy="resource", resolved_at=now - timedelta(days=5), resolution="succeeded")
        err(s["acc"], extra[0].id, 4, cause="Throttling")  # resource deleted since: no longer open
        err(s["acc"], None, 5, cause="Other")  # resource unknown: counted by ARN
        err(t["acc"], t["rid"], 6, **identity, resolved_at=now - timedelta(days=40), resolution="succeeded")
        err(t["acc"], t["rid"], 7, cause="AccessDenied", missing_action="sns:TagResource", policy="scp",
            resolved_at=now - timedelta(days=41), resolution="succeeded")
        db.commit()
        for status in ("open", "resolved", "all"):
            for flt in ({}, {"account_id": s["acc"]}, {"cause": "AccessDenied", "action": "sns:TagResource"},
                        {"resource_type": "none"}, {"days": 1}):
                f = aws_errors.ErrorFilter(status=status, **flt)
                for by in ("cause", "account", "type"):
                    got = aws_errors.groups(db, f, by)
                    items, kpi = _reference_groups(db, f, by)
                    assert got["kpi"] == kpi, (status, flt, by)
                    fields = items[0].keys() if items else ()
                    assert [{k: g[k] for k in fields} for g in got["items"]] == items, (status, flt, by)

        mine = aws_errors.groups(db, aws_errors.ErrorFilter(account_id=s["acc"], status="all"), "cause")
        assert mine["kpi"] == {"open": 3, "resources": 3, "accounts": 1, "resolved_30d": 1,
                               "by_cause": {"AccessDenied": 2, "Other": 1}}
        sns = next(g for g in mine["items"] if g["action"] == "sns:TagResource")
        assert (sns["open"], sns["resolved"], sns["resources"], sns["retryable"]) == (2, 0, 2, 2)

        fix = aws_errors.fix(db, aws_errors.ErrorFilter(account_id=s["acc"], cause="AccessDenied",
                                                        action="sns:TagResource"))
        assert (fix["kind"], fix["count"], fix["principals"]) == ("iam_policy", 2, ["arn:aws:iam::123456789012:role/w"])
        assert json.loads(fix["snippets"][0]["code"])["Statement"][0]["Resource"] == \
            ["arn:aws:sns:eu-west-1:123456789012:*"]
        tie = aws_errors.fix(db, aws_errors.ErrorFilter(account_id=t["acc"], status="resolved"))
        assert (tie["cause"], tie["count"], tie["policy"]) == ("AccessDenied", 2, "identity")  # tie: most recent wins
    finally:
        db.close()


def test_stored_and_journaled_messages_are_scrubbed(client, auth_headers, aws, tmp_path, monkeypatch):
    from app.config import get_settings
    from app.database import SessionLocal
    from app.models.inventory import Resource
    from app.models.remediation import ApplyError, Proposal

    journal = tmp_path / "errors.jsonl"
    monkeypatch.setattr(get_settings(), "tagging_error_log", str(journal))
    s = _seed()
    secret = "AKIAABCDEFGHIJKLMNOP"
    aws[s["rid"]] = KMS_DENIED.format(key=s["key"]) + f" (request credentials {secret}, token=hunter2)"
    assert _apply(client, auth_headers, s["pid"]).status_code == 502
    db = SessionLocal()
    try:
        e = db.query(ApplyError).filter(ApplyError.resource_id == s["rid"]).one()
        assert secret not in e.error and "hunter2" not in e.error and "[masked]" in e.error
        # ARNs are kept: the principal and the fix snippets are read from the message.
        assert e.principal == "arn:aws:iam::123456789012:role/tagrail-writer" and "123456789012" in e.error
        assert secret not in (db.get(Proposal, s["pid"]).error or "")
        assert secret not in (db.get(Resource, s["rid"]).waiver_reason or "")
    finally:
        db.close()
    logged = journal.read_text(encoding="utf-8")
    assert s["rid"] in logged and secret not in logged and "hunter2" not in logged
