from app.services.rules_engine import (
    DimensionSpec, RuleSpec, Taxonomy, ValueSpec, apply_changes, deterministic_changes, evaluate, inverse_changes,
    parse_arn, validate_value,
)


def _tax() -> Taxonomy:
    return Taxonomy(
        dimensions=[
            DimensionSpec(key="Environment", severity="high", value_type="enum", case_policy="lower",
                          aliases=["env"], values=[ValueSpec("prod", aliases=("prd", "production")), ValueSpec("dev")]),
            DimensionSpec(key="Owner", value_type="email", case_policy="lower"),
            DimensionSpec(key="BusinessUnit", value_type="enum", values=[ValueSpec("Retail"), ValueSpec("Energy")]),
            DimensionSpec(key="Team", value_type="enum", parent_key="BusinessUnit",
                          values=[ValueSpec("shop", parent="Retail"), ValueSpec("grid", parent="Energy")]),
            DimensionSpec(key="CostCenter", required=False, derive_from="BusinessUnit"),
            DimensionSpec(key="DataClass", applies_to=["s3:*"], value_type="enum",
                          values=[ValueSpec("public"), ValueSpec("restricted")]),
        ],
        rules=[
            RuleSpec("r1", "No placeholder", "forbidden_value", config={"key": "Owner", "values": ["tbd@x.io"]}),
            RuleSpec("r2", "Restricted needs CC", "requires",
                     config={"if": {"key": "DataClass", "in": ["restricted"]}, "then_required": ["CostCenter"]}),
        ],
    )


GOOD = {"Environment": "prod", "Owner": "team@acme.io", "BusinessUnit": "Retail", "Team": "shop"}


def test_compliant_resource():
    ev = evaluate(_tax(), "ec2:instance", GOOD)
    assert ev.compliant and ev.score == 100


def test_missing_and_scope():
    ev = evaluate(_tax(), "ec2:instance", {"Environment": "prod"})
    keys = {v.key for v in ev.violations}
    assert keys == {"Owner", "BusinessUnit", "Team"}
    assert "DataClass" not in keys  # applies only to s3
    assert 0 <= ev.score < 100


def test_case_and_alias_fixes():
    tags = {**GOOD, "Environment": "PRD"}
    ev = evaluate(_tax(), "ec2:instance", tags)
    fixes = deterministic_changes(tags, ev)
    assert {"key": "Environment", "to": "prod"}.items() <= fixes[0].items()
    assert evaluate(_tax(), "ec2:instance", apply_changes(tags, fixes)).compliant


def test_free_text_catalogue_variant_fixed():
    tax = Taxonomy(dimensions=[DimensionSpec(key="Application", values=[ValueSpec("crm", aliases=("crm-v2",))])], rules=[])
    assert evaluate(tax, "ec2:instance", {"Application": "anything"}).compliant
    tags = {"Application": "CRM-V2"}
    fixes = deterministic_changes(tags, evaluate(tax, "ec2:instance", tags))
    assert {"key": "Application", "to": "crm"}.items() <= fixes[0].items()


def test_key_alias_renamed():
    tags = {k: v for k, v in GOOD.items() if k != "Environment"} | {"env": "dev"}
    ev = evaluate(_tax(), "ec2:instance", tags)
    changes = deterministic_changes(tags, ev)
    ops = {(c["op"], c["key"]) for c in changes}
    assert ("set", "Environment") in ops and ("remove", "env") in ops
    assert evaluate(_tax(), "ec2:instance", apply_changes(tags, changes)).compliant


def test_hierarchy_mismatch_and_parent_fix():
    ev = evaluate(_tax(), "ec2:instance", {**GOOD, "Team": "grid"})
    assert any(v.code == "hierarchy_mismatch" for v in ev.violations)
    tags = {k: v for k, v in GOOD.items() if k != "BusinessUnit"}
    ev = evaluate(_tax(), "ec2:instance", tags)
    bu = next(v for v in ev.violations if v.key == "BusinessUnit")
    assert bu.fix == "Retail" and bu.fix_kind == "hierarchy_parent"


def test_rules_forbidden_and_requires_with_derived_fix():
    ev = evaluate(_tax(), "ec2:instance", {**GOOD, "Owner": "TBD@x.io"})
    assert any(v.code == "forbidden_value" for v in ev.violations)
    ev = evaluate(_tax(), "s3:bucket", {**GOOD, "DataClass": "restricted"})
    req = next(v for v in ev.violations if v.code == "rule_requires")
    assert req.key == "CostCenter" and req.fix == "Retail" and req.fix_kind == "derived"


def test_ignored_prefixes_and_inverse():
    ev = evaluate(_tax(), "ec2:instance", {**GOOD, "aws:cloudformation:stack-name": "x"})
    assert ev.compliant
    changes = [{"op": "set", "key": "A", "from": None, "to": "1"}, {"op": "set", "key": "B", "from": "x", "to": "y"}]
    back = apply_changes(apply_changes({"B": "x"}, changes), inverse_changes(changes))
    assert back == {"B": "x"}


def test_validate_value_and_parse_arn():
    tax = _tax()
    assert validate_value(tax, "Environment", "production") == (True, "prod")
    assert validate_value(tax, "Environment", "nope")[0] is False
    assert validate_value(tax, "Owner", "Bad") [0] is False
    p = parse_arn("arn:aws:ec2:eu-west-1:123456789012:instance/i-0abc")
    assert p["type"] == "ec2:instance" and p["id"] == "i-0abc" and p["region"] == "eu-west-1"
    assert parse_arn("arn:aws:s3:::my-bucket")["type"] == "s3:bucket"
    assert parse_arn("arn:aws:lambda:us-east-1:1:function:fn")["type"] == "lambda:function"
    assert parse_arn("arn:aws:logs:eu-west-1:1:log-group:/aws/lambda/x:*")["type"] == "logs:log-group"
    assert parse_arn("arn:aws:secretsmanager:eu-west-1:1:secret:ftps/app-AbC")["type"] == "secretsmanager:secret"
    assert parse_arn("arn:aws:ecs:eu-west-1:1:task-definition/app:3")["type"] == "ecs:task-definition"


def _app_tax(enforcement: str) -> Taxonomy:
    return Taxonomy([DimensionSpec(key="App", value_type="enum", enforcement=enforcement, aliases=["application"],
                                   values=[ValueSpec("crm"), ValueSpec("erp")])])


def test_enforcement_presence_and_info():
    presence = _app_tax("presence")
    ev = evaluate(presence, "ec2:instance", {"App": "vtom"})
    assert ev.compliant and ev.score == 100 and [w.code for w in ev.warnings] == ["invalid_value"]
    ev = evaluate(presence, "ec2:instance", {"App": "CRM"})
    assert ev.compliant and deterministic_changes({"App": "CRM"}, ev)[0]["to"] == "crm"  # case fix still proposed
    for tags in ({}, {"App": ""}, {"App": "NA"}, {"App": " n/a "}):
        assert not evaluate(presence, "ec2:instance", tags).compliant, tags
    assert evaluate(presence, "ec2:instance", {"application": "crm"}).compliant  # key alias tolerated

    info = _app_tax("info")
    ev = evaluate(info, "ec2:instance", {})
    assert ev.compliant and [w.code for w in ev.warnings] == ["missing"]

    strict = _app_tax("strict")
    assert not evaluate(strict, "ec2:instance", {"App": "vtom"}).compliant
    assert not evaluate(strict, "ec2:instance", {"App": "NA"}).compliant
    assert validate_value(strict, "App", "na")[0] is False


def test_empty_values_are_configurable():
    free = Taxonomy([DimensionSpec(key="Owner")], empty_values=("tbd",))
    assert not evaluate(free, "ec2:instance", {"Owner": "TBD"}).compliant
    assert evaluate(free, "ec2:instance", {"Owner": "NA"}).compliant
    listed = Taxonomy([DimensionSpec(key="Scm", value_type="enum", values=[ValueSpec("none")])])
    assert evaluate(listed, "ec2:instance", {"Scm": "none"}).compliant  # an explicit referential value wins


def test_iac_classification():
    from app.services.iac import DEFAULT_RULES, classify, validate_rules

    rules = validate_rules([
        {"key": "iac:terraform", "op": "equals", "value": "false", "result": "manual"},
        {"key": "iac:terraform", "op": "equals", "value": "TRUE", "result": "iac", "tool": "Terraform",
         "source_key": "iac:terraform:scm"},
        *DEFAULT_RULES,
    ])
    assert classify({"iac:terraform": "True", "iac:terraform:scm": "https://git/x"}, rules) == \
        ("iac", "Terraform", "https://git/x")
    assert classify({"iac:terraform": "false", "aws:cloudformation:stack-name": "s"}, rules) == ("manual", None, None)
    assert classify({"aws:cloudformation:stack-name": "s"}, rules)[:2] == ("iac", "CloudFormation")
    assert classify({"managedby": "Terraform Cloud"}, rules)[:2] == ("iac", "Terraform")
    assert classify({"iac:terraform:scm": "javascript:alert(1)", "iac:terraform": "true"}, rules)[2] is None
    assert classify({"Name": "x"}, rules) == (None, None, None)
