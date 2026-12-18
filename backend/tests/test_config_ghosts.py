"""Ghost records of the Tagging API: ARNs AWS Config reports deleted leave the inventory and the rate. No AWS call."""
import json
import uuid
from datetime import datetime, timezone

REGION = "eu-west-1"
ACC = "123456789012"


def ec2(n: int) -> str:
    return f"arn:aws:ec2:{REGION}:{ACC}:instance/i-{n:04d}"


def test_config_naming_learns_type_and_id_rule():
    from app.services.scanner import config_naming

    keys = {
        ec2(1): ("AWS::EC2::Instance", "i-0001"),
        ec2(2): ("AWS::EC2::Instance", "i-0002"),
        f"arn:aws:lambda:{REGION}:{ACC}:function:api": ("AWS::Lambda::Function", "api"),
        f"arn:aws:ecs:{REGION}:{ACC}:task-definition/app:3": ("AWS::ECS::TaskDefinition",
                                                               f"arn:aws:ecs:{REGION}:{ACC}:task-definition/app:3"),
        # Two Config types behind one ARN type: never checked.
        f"arn:aws:elasticloadbalancing:{REGION}:{ACC}:loadbalancer/app/a/1": ("AWS::ElasticLoadBalancingV2::LoadBalancer", "x"),
        f"arn:aws:elasticloadbalancing:{REGION}:{ACC}:loadbalancer/b": ("AWS::ElasticLoadBalancing::LoadBalancer", "b"),
        # No rule maps the ARN to this id: never checked.
        f"arn:aws:sqs:{REGION}:{ACC}:queue1": ("AWS::SQS::Queue", "https://sqs/queue1"),
    }
    naming = config_naming(keys)
    assert naming["ec2:instance"] == ("AWS::EC2::Instance", "id")
    assert naming["lambda:function"] == ("AWS::Lambda::Function", "id")
    assert naming["ecs:task-definition"] == ("AWS::ECS::TaskDefinition", "arn")
    assert "elasticloadbalancing:loadbalancer" not in naming and not any(t.startswith("sqs:") for t in naming)


def test_confirm_deleted_needs_positive_evidence(monkeypatch):
    from app.services import scanner

    index = scanner.ConfigIndex({}, {ec2(1): ("AWS::EC2::Instance", "i-0001")})
    calls = []

    class FakeConfig:
        def list_discovered_resources(self, **kw):
            calls.append(kw)
            deleted = {"i-0002": datetime(2026, 11, 30, tzinfo=timezone.utc)}
            return {"resourceIdentifiers": [
                {"resourceType": kw["resourceType"], "resourceId": i, **({"resourceDeletionTime": deleted[i]} if i in deleted else {})}
                for i in kw["resourceIds"] if i != "i-0004"]}  # i-0004: never recorded by Config

    monkeypatch.setattr(scanner, "aws_client", lambda *a, **k: FakeConfig())
    items = [(ec2(n), {}) for n in (1, 2, 3, 4, 5)] + [
        (f"arn:aws:ec2:eu-west-3:{ACC}:instance/i-9999", {}),  # another region
        (f"arn:aws:s3:::bucket", {}),  # type unknown to Config here
    ]
    gone = scanner._confirm_deleted(None, None, REGION, items, index, skip={ec2(5)})
    assert gone == {ec2(2): "2026-11-30T00:00:00+00:00"}
    assert len(calls) == 1 and calls[0]["includeDeletedResources"] is True
    assert sorted(calls[0]["resourceIds"]) == ["i-0002", "i-0003", "i-0004"]  # current (1), skipped (5) not asked


def test_scan_drops_config_ghosts_and_revives_recreated(client):
    from app.database import SessionLocal
    from app.models.account import Account
    from app.models.inventory import Resource, ResourceEvent, ScanRun
    from app.services import scanner
    from app.services.settings_service import get_platform_settings
    from app.services.taxonomy_service import load_taxonomy

    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"ghost-{uuid.uuid4().hex[:6]}", last_scan_at=datetime.now(timezone.utc))
        db.add(acc)
        db.commit()
        tax, settings = load_taxonomy(db), get_platform_settings(db)

        def scan(items, gone=None, config_arns=None):
            s = ScanRun(id=str(uuid.uuid4()))
            db.add(s)
            db.commit()
            agg = {"total": 0, "compliant": 0, "score_sum": 0, "discovered": 0, "fixed": 0,
                   "by_account": {}, "by_service": {}, "by_dimension": {}, "by_slice": {}}
            scanner._persist_account(db, s, tax, settings, acc, {"regions": {REGION: items}, "gone": gone or {},
                                                                 "config_arns": config_arns or set()}, agg, [])
            db.expire_all()
            return agg["by_account"][acc.id]["total"], agg["excluded"][acc.id]

        items = [(ec2(n), {"Environment": "prod"}) for n in (1, 2, 3)]
        assert scan(items)[0] == 3
        total, excluded = scan(items + [(ec2(4), {})], gone={ec2(2): "2026-11-30T00:00:00+00:00", ec2(4): "x"})
        assert total == 2 and excluded[scanner.CONFIG_DELETED] == {"ec2:instance": 2}
        res = {r.arn: r for r in db.query(Resource).filter(Resource.account_id == acc.id)}
        assert ec2(4) not in res  # a ghost never seen before is not created
        r2 = res[ec2(2)]
        assert r2.deleted_at is not None and r2.gone_reason == scanner.CONFIG_GONE_REASON
        ev = db.query(ResourceEvent).filter(ResourceEvent.resource_id == r2.id, ResourceEvent.kind == "deleted").one()
        assert json.loads(ev.detail_json)["reason"] == scanner.CONFIG_GONE_REASON

        # Still listed by the Tagging API, already confirmed: skipped without a new check.
        total, excluded = scan(items)
        assert total == 2 and excluded[scanner.CONFIG_DELETED] == {"ec2:instance": 1}
        # AWS Config records it again (recreated under the same ARN): back in the inventory.
        total, _ = scan(items, config_arns={ec2(1), ec2(2), ec2(3)})
        r2 = db.get(Resource, r2.id)
        assert total == 3 and r2.deleted_at is None and r2.gone_reason is None
        assert db.query(ResourceEvent).filter(ResourceEvent.resource_id == r2.id, ResourceEvent.kind == "reappeared").count() == 1
    finally:
        db.close()
