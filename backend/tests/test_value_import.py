import json
import uuid

from app.services.rules_engine import DimensionSpec
from app.services.value_import import diff, mapping as mp
from app.services.value_import.parse import decode, parse


def _cands(text: str, case_policy: str = "exact"):
    t = parse(text)[0]
    m, _ = mp.guess(t)
    return t, diff.candidates(t, m, mp.default_transforms(case_policy))


def test_parse_mixed_separators_list():
    t, c = _cands("a, b;c\nd\te")
    assert t.meta["format"] == "list" and [x["value"] for x in c] == ["a", "b", "c", "d", "e"]


def test_parse_csv_cp1252_semicolon_with_header():
    text, enc = decode("code;libellé\nfin;Finances\nrh;Ressources humaines\n".encode("cp1252"))
    assert enc == "cp1252"
    t = parse(text)[0]
    assert t.header and t.meta["delimiter"] == ";" and t.names == ["code", "libellé"]
    m, _ = mp.guess(t)
    assert m["value"] == 0 and m["label"] == 1
    c = diff.candidates(t, m, mp.default_transforms("exact"))
    assert [(x["value"], x["label"]) for x in c] == [("fin", "Finances"), ("rh", "Ressources humaines")]


def test_parse_unpredictable_json_finds_array():
    doc = {"meta": {"total": 2}, "data": {"results": [{"attributes": {"shortName": "APP1", "displayName": "Billing"}},
                                                        {"attributes": {"shortName": "APP2", "displayName": "CRM"}}]}}
    tables = parse(json.dumps(doc))
    t = tables[0]
    assert t.name == "data.results" and t.names == ["attributes.shortName", "attributes.displayName"]
    m, _ = mp.guess(t)
    assert t.names[m["value"]] == "attributes.shortName" and t.names[m["label"]] == "attributes.displayName"


def test_heuristic_reads_a_catalog_for_the_chosen_dimension():
    """Each row is an application carrying the dimension as a nested tag: the id is not a value, the app name not a label."""
    apps = [{"id": i, "uuid": f"{i:08d}-0000-4000-8000-000000000000", "display_name": f"App {i} - BU{i % 2}",
             "tags": {"CostCenter": ["fin", "hr", "ops"][i % 3], "Owner": f"team{i}"}} for i in range(1, 13)]
    t = parse(json.dumps({"applications": apps}))[0]
    ctx = mp.DimContext(names={"CostCenter"}, value_type="enum", existing={"fin"}, observed={"ops"})
    m, _ = mp.guess(t, ctx)
    assert t.names[m["value"]] == "tags.CostCenter" and m["label"] is None
    items = diff.candidates(t, m, mp.default_transforms("exact"))
    assert sorted(i["value"] for i in items) == ["fin", "hr", "ops"]
    tf = mp.clean_transforms({"extract": r"- (BU\d)$"})
    assert mp.transform("App 3 - BU1", tf) == ["BU1"] and mp.transform("no match", tf) == []


def test_ai_plan_is_validated_and_applied(client, auth_headers, monkeypatch):
    from app.ai import llm, value_import as ai_import

    h = auth_headers
    key = f"cc-{uuid.uuid4().hex[:6]}"
    dim = client.post("/api/taxonomy/dimensions", headers=h, json={"key": key, "value_type": "enum"}).json()
    src = json.dumps({"items": [{"id": 1, "name": "Billing - FIN"}, {"id": 2, "name": "Payroll - HR"}]})
    imp = client.post(f"/api/taxonomy/dimensions/{dim['id']}/imports", headers=h, data={"text": src}).json()

    plan = {"table": "items", "value_column": "name", "extract_regex": r"- (\w+)$", "case": "lower",
            "confidence": 0.9, "explanation": "Codes after the dash."}

    class FakeAgent:
        def __init__(self, **kw):
            pass

        def __call__(self, prompt, structured_output_model):
            assert "Billing" in prompt and key in prompt
            return type("R", (), {"structured_output": structured_output_model(**plan)})()

    monkeypatch.setattr(ai_import, "Agent", FakeAgent)
    monkeypatch.setattr(llm, "build_model", lambda *a, **k: object())
    monkeypatch.setattr(llm, "ensure_budget", lambda *a, **k: 10000)
    monkeypatch.setattr(llm, "record", lambda *a, **k: None)
    monkeypatch.setattr(llm, "usage_from_result", lambda r: {})
    r = client.post(f"/api/taxonomy/imports/{imp['id']}/ai-analyze", headers=h)
    assert r.status_code == 200, r.text
    st = r.json()["structure"]
    assert st["ai"]["columns"] == {"value": "name"} and [x["value"] for x in st["sample"]] == ["fin", "hr"]

    plan["value_column"] = "nope"
    assert client.post(f"/api/taxonomy/imports/{imp['id']}/ai-analyze", headers=h).status_code == 422
    plan.update(value_column="name", extract_regex="(a+)+$")
    assert client.post(f"/api/taxonomy/imports/{imp['id']}/ai-analyze", headers=h).status_code == 422  # ReDoS refused


def test_diff_never_overwrites_by_default():
    dim = DimensionSpec(key="env", value_type="enum", case_policy="exact")
    existing = [
        {"id": "1", "value": "prod", "label": "Production", "description": "", "parent": "", "aliases": [], "is_active": True},
        {"id": "2", "value": "old", "label": "", "description": "", "parent": "", "aliases": [], "is_active": False},
        {"id": "3", "value": "dev", "label": "", "description": "", "parent": "", "aliases": ["development"], "is_active": True},
    ]
    t = parse("value,label\nprod,PRODUCTION\nProd,\nold,\ndev,Dev env\ndevelopment,\nqa,Quality\nqa,Other")[0]
    items = {i["key"]: i for i in diff.build(dim, diff.candidates(t, {"value": 0, "label": 1}, mp.default_transforms("exact")),
                                              existing, None)}
    assert items["prod"]["status"] == "conflict" and items["prod"]["decision"] == "skip"
    assert items["Prod"]["status"] == "variant" and items["Prod"]["decision"] == "alias" and items["Prod"]["target"] == "prod"
    assert items["old"]["status"] == "inactive" and items["old"]["decision"] == "skip"
    assert items["dev"]["status"] == "fill" and items["dev"]["decision"] == "skip"
    assert items["development"]["status"] == "same"
    assert items["qa"]["status"] == "new" and items["qa"]["rows"] == [7, 8] and "duplicate_diverges" in items["qa"]["warnings"]


def test_value_import_end_to_end(client, auth_headers):
    h = auth_headers
    key = f"imp-{uuid.uuid4().hex[:6]}"
    dim = client.post("/api/taxonomy/dimensions", headers=h, json={"key": key, "value_type": "enum"}).json()
    client.post(f"/api/taxonomy/dimensions/{dim['id']}/values", headers=h,
                json={"items": [{"value": "prod", "label": "Production"}, {"value": "dev"}]})

    r = client.post(f"/api/taxonomy/dimensions/{dim['id']}/imports", headers=h,
                    data={"text": "value,label\nprod,Prod env\nProd,\ndev,Development\nqa,Quality\nuat,"})
    assert r.status_code == 201, r.text
    imp = r.json()
    assert imp["stats"]["status"] == {"conflict": 1, "variant": 1, "fill": 1, "new": 2}
    base = f"/api/taxonomy/imports/{imp['id']}"

    # Viewer cannot apply.
    email = f"viewer-{uuid.uuid4().hex[:6]}@example.com"
    client.post("/api/users", headers=h, json={"email": email, "username": email.split("@")[0],
                                               "password": "Viewer-Test-123", "role": "viewer"})
    vh = {"Authorization": "Bearer " + client.post("/api/auth/login", json={"username": email, "password": "Viewer-Test-123"}).json()["access_token"]}
    assert client.post(f"{base}/apply", headers=vh, json={}).status_code == 403
    assert client.get(base, headers=vh).status_code == 200

    # Fill dev's empty label; an update must be confirmed by its count.
    assert client.patch(f"{base}/items", headers=h, json={"decision": "update", "keys": ["dev"]}).json()["changed"] == 1
    assert client.post(f"{base}/apply", headers=h, json={}).status_code == 422
    r = client.post(f"{base}/apply", headers=h, json={"confirm_updates": 1})
    assert r.status_code == 200, r.text
    assert r.json()["result"] == {"created": 2, "aliases": 1, "updates": 1, "reactivated": 0, "stale": 0}

    vals = {v["value"]: v for v in client.get(f"/api/taxonomy/dimensions/{dim['id']}/values", headers=h).json()["items"]}
    assert set(vals) == {"prod", "dev", "qa", "uat"}  # no duplicate "Prod"
    assert vals["prod"]["label"] == "Production" and "Prod" in vals["prod"]["aliases"]  # conflict kept, variant → alias
    assert vals["dev"]["label"] == "Development" and vals["qa"]["label"] == "Quality"
    assert client.post(f"{base}/apply", headers=h, json={}).status_code == 409  # applied once only

    r = client.post(f"{base}/revert", headers=h)
    assert r.status_code == 200 and r.json()["revert"]["deleted"] == 2, r.text
    vals = {v["value"]: v for v in client.get(f"/api/taxonomy/dimensions/{dim['id']}/values", headers=h).json()["items"]}
    assert set(vals) == {"prod", "dev"} and vals["dev"]["label"] == "" and vals["prod"]["aliases"] == []

    # Structure change: force a plain list, then discard.
    r = client.post(f"/api/taxonomy/dimensions/{dim['id']}/imports", headers=h, data={"text": "a, b\nc, d"})
    imp2 = r.json()
    assert imp2["structure"]["format"] == "csv"
    r = client.put(f"/api/taxonomy/imports/{imp2['id']}/structure", headers=h, json={"as_list": True})
    assert r.json()["stats"]["total"] == 4
    assert client.post(f"/api/taxonomy/imports/{imp2['id']}/discard", headers=h).json()["status"] == "discarded"
