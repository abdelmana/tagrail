import pytest

from app.services.skills import SkillError, Subject, compile_spec, normalize_spec


def subject(tags: dict, name: str = "billing-api-prod", rtype: str = "lambda:function") -> Subject:
    return Subject(rtype, rtype.split(":")[0], "eu-west-1", "acme-nonprod", f"arn:aws:x:::{name}", name, tags)


def test_compile_reports_every_problem():
    with pytest.raises(SkillError) as e:
        compile_spec({"scope": [{"field": "nope", "op": "equals"}], "checks": [{"field": "tag", "op": "equals"}],
                      "fixes": [{"key": "aws:x", "value": "1"}, {"key": "A", "source": "name", "pattern": "(["}],
                      "confidence": 2})
    msgs = " ".join(e.value.errors)
    for part in ("unknown field", "needs a key", "invalid tag key", "invalid regex", "confidence"):
        assert part in msgs
    with pytest.raises(SkillError, match="nested quantifiers"):
        compile_spec({"checks": [{"field": "name", "op": "matches", "value": "(a+)+$"}]})
    compile_spec({"checks": [{"field": "name", "op": "matches", "value": ".*(prod|pprod).*"}]})


def test_scope_check_and_constant_fix():
    s = compile_spec({
        "scope": [{"field": "tag", "key": "project", "op": "equals", "value": "ALPHA"},  # case-insensitive key/value
                  {"field": "resource_type", "op": "glob", "value": "lambda:*"}],
        "checks": [{"field": "tag", "key": "CostCenter", "op": "equals", "value": "CC100"}],
        "fixes": [{"key": "CostCenter", "value": "CC100"}], "message": "Alpha is billed to CC100",
    }, name="alpha")
    assert not s.run(subject({"Project": "beta"})).applies
    assert not s.run(subject({"Project": "alpha"}, rtype="s3:bucket")).applies
    ok = s.run(subject({"Project": "alpha", "CostCenter": "CC100"}))
    assert ok.applies and not ok.violated
    bad = s.run(subject({"Project": "alpha", "CostCenter": "CC999"}))
    assert bad.violated and bad.resolves and bad.keys == ["CostCenter"]
    assert bad.changes == [{"op": "set", "key": "CostCenter", "from": "CC999", "to": "CC100"}]


def test_mapping_name_and_template_fixes():
    s = compile_spec({
        "checks": [{"field": "tag", "key": "CostCenter", "op": "not_empty"}, {"field": "tag", "key": "App", "op": "exists"},
                   {"field": "tag", "key": "Stack", "op": "exists"}],
        "fixes": [
            {"key": "CostCenter", "source": "tag", "source_key": "Project", "mapping": [{"from": "alpha", "to": "CC100"}]},
            {"key": "App", "source": "name", "pattern": r"^([a-z]+)-", "group": 1, "transform": "upper"},
            {"key": "Stack", "source": "template", "template": "{tag:Project}-{region}"},
        ],
    })
    hit = s.run(subject({"Project": "alpha", "CostCenter": ""}))
    assert {c["key"]: c["to"] for c in hit.changes} == {"CostCenter": "CC100", "App": "BILLING", "Stack": "alpha-eu-west-1"}
    assert hit.resolves
    unmapped = s.run(subject({"Project": "gamma"}, name="x"))
    assert unmapped.violated and not unmapped.resolves  # gamma has no mapping, the name has no prefix


def test_fixes_only_skill_and_llm_acceptance():
    s = compile_spec({"fixes": [{"key": "Environment", "value": "prod"}],
                      "scope": [{"field": "account", "op": "contains", "value": "prod"}]})
    assert s.run(subject({"Environment": "prod"})).violated is False
    assert s.run(subject({})).changes[0]["to"] == "prod"
    owner = compile_spec({"checks": [{"field": "tag", "key": "Owner", "op": "matches", "value": r"[a-z.]+@acme\.io"}],
                          "ai_guidance": "Owner is the e-mail of the team lead of the Project."})
    sub = subject({"Owner": "bob"})
    assert owner.run(sub).violated and not owner.run(sub).changes
    assert owner.accepts(sub, "Owner", "bob@acme.io") and not owner.accepts(sub, "Owner", "bob@gmail.com")


def test_cascade_and_last_resort_default():
    s = compile_spec({
        "checks": [{"field": "tag", "key": "Environment", "op": "not_empty"}],
        "fixes": [
            {"key": "Environment", "source": "name_token", "mapping": [{"from": "prod", "to": "prd"}, {"from": "dev", "to": "dev"}]},
            {"key": "Environment", "source": "template", "template": "{account}", "mapping": [{"from": "lab", "to": "poc"}]},
            {"key": "Environment", "value": "npd", "last_resort": True},
        ],
    })
    by_name = s.run(subject({}, name="orders-prod-api"))
    assert by_name.changes == [{"op": "set", "key": "Environment", "from": None, "to": "prd"}] and not by_name.fallback
    assert s.run(subject({}, name="orders-prod-dev")).changes == []  # two different tokens: ambiguous
    nothing = s.run(subject({}, name="orders-api"))
    assert nothing.violated and not nothing.changes and not nothing.resolves
    assert nothing.fallback == [{"op": "set", "key": "Environment", "from": None, "to": "npd"}]  # only after AI
    lab = Subject("s3:bucket", "s3", "eu-west-1", "lab", "arn", "data", {})
    assert s.run(lab).changes[0]["to"] == "poc"
    assert s.run(subject({"Environment": "dev"})).violated is False
    with pytest.raises(SkillError, match="last-resort"):
        compile_spec({"fixes": [{"key": "A", "value": "x", "last_resort": True}]})


def test_normalize_spec_drops_unknown_fields():
    n = normalize_spec({"scope": [{"field": "tag", "key": "A", "op": "exists", "evil": "x"}],
                        "fixes": [{"key": "B", "value": "1", "mapping": {"a": "b"}, "code": "import os"}], "x": 1})
    assert n["scope"] == [{"field": "tag", "key": "A", "op": "exists"}]
    assert n["fixes"][0] == {"key": "B", "value": "1", "mapping": [{"from": "a", "to": "b"}]}
    assert "x" not in n
