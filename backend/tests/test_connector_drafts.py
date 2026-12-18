"""A connector sync opens a reviewed draft and never writes values; the validated mapping is reused next time."""
import json
import uuid

from app.routers import taxonomy as taxonomy_router
from app.services import connector_service


def _setup(client, h, monkeypatch, payload: dict):
    monkeypatch.setattr(taxonomy_router, "validate_url", lambda url: url)
    calls = {"n": 0}

    def fake_request(method, url, headers=None, json_body=None, timeout=None, verify=True):
        calls["n"] += 1
        calls["verify"] = verify
        assert method == "GET" and headers["Authorization"] == "Bearer s3cret"
        return 200, json.dumps(payload["body"]).encode("utf-8")

    monkeypatch.setattr(connector_service, "safe_request", fake_request)
    key = f"cn-{uuid.uuid4().hex[:6]}"
    dim = client.post("/api/taxonomy/dimensions", headers=h, json={"key": key, "value_type": "enum"}).json()
    client.post(f"/api/taxonomy/dimensions/{dim['id']}/values", headers=h,
                json={"items": [{"value": "fin", "label": "Finance"}, {"value": "hr"}]})
    conn = client.post("/api/taxonomy/connectors", headers=h, json={
        "name": "CMDB", "dimension_id": dim["id"], "url": "https://cmdb.example.com/api/apps",
        "headers": {"Authorization": "Bearer s3cret"}, "value_field": "code", "label_field": "name",
    }).json()
    return dim, conn, calls


def _values(client, h, dim):
    return {v["value"]: v for v in client.get(f"/api/taxonomy/dimensions/{dim['id']}/values", headers=h).json()["items"]}


def test_sync_opens_a_draft_and_never_overwrites(client, auth_headers, monkeypatch):
    h = auth_headers
    payload = {"body": {"meta": {"n": 3}, "data": [{"code": "fin", "name": "Finances (renamed)"},
                                                   {"code": "HR", "name": "Human resources"},
                                                   {"code": "ops", "name": "Operations"}]}}
    dim, conn, _calls = _setup(client, h, monkeypatch, payload)

    test = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h, params={"dry_run": True}).json()
    assert test["ok"] and test["tables"][0]["rows"] == 3 and "code" in test["tables"][0]["columns"]

    r = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["ok"] and not res["reused"]
    # Even with the legacy "replace" mode, nothing is written before a human validates the draft.
    assert set(_values(client, h, dim)) == {"fin", "hr"} and _values(client, h, dim)["fin"]["label"] == "Finance"
    imp = client.get(f"/api/taxonomy/imports/{res['import_id']}", headers=h).json()
    assert imp["source_kind"] == "connector" and imp["connector_id"] == conn["id"] and imp["status"] == "draft"
    assert imp["stats"]["status"] == {"conflict": 1, "variant": 1, "new": 1}  # fin relabelled, HR ≈ hr, ops new
    assert "s3cret" not in json.dumps(imp)

    listed = {c["id"]: c for c in client.get("/api/taxonomy/connectors", headers=h).json()}
    assert listed[conn["id"]]["draft_id"] == res["import_id"] and listed[conn["id"]]["last_status"] == "draft"

    # A reader does not see the raw remote rows.
    email = f"viewer-{uuid.uuid4().hex[:6]}@example.com"
    client.post("/api/users", headers=h, json={"email": email, "username": email.split("@")[0],
                                               "password": "Viewer-Test-123", "role": "viewer"})
    vh = {"Authorization": "Bearer " + client.post("/api/auth/login", json={"username": email, "password": "Viewer-Test-123"}).json()["access_token"]}
    ro = client.get(f"/api/taxonomy/imports/{res['import_id']}", headers=vh).json()["structure"]
    assert ro["rows"] == [] and ro["columns"] == [] and imp["structure"]["rows"]

    # Same data again: the open draft is returned, not duplicated.
    again = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h).json()
    assert again["import_id"] == res["import_id"] and again["reused"]

    r = client.post(f"/api/taxonomy/imports/{res['import_id']}/apply", headers=h, json={})
    assert r.status_code == 200, r.text
    vals = _values(client, h, dim)
    assert set(vals) == {"fin", "hr", "ops"} and vals["fin"]["label"] == "Finance" and "HR" in vals["hr"]["aliases"]


def test_validated_mapping_is_reused_until_the_source_changes_shape(client, auth_headers, monkeypatch):
    h = auth_headers
    payload = {"body": [{"id": 1, "code": "fin", "name": "Finance"}, {"id": 2, "code": "ops", "name": "Operations"}]}
    dim, conn, _calls = _setup(client, h, monkeypatch, payload)
    first = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h).json()
    base = f"/api/taxonomy/imports/{first['import_id']}"
    st = client.get(base, headers=h).json()["structure"]
    assert st["columns"][st["mapping"]["value"]] == "code"  # the connector's value_field seeds the mapping
    # The reviewer validates a custom reading: upper-case the codes.
    st = client.put(f"{base}/structure", headers=h,
                    json={"mapping": st["mapping"], "transforms": {**st["transforms"], "case": "upper"}}).json()["structure"]
    assert client.post(f"{base}/apply", headers=h, json={}).status_code == 200
    vals = _values(client, h, dim)
    assert "OPS" in vals and "FIN" in vals["fin"]["aliases"]  # FIN ≈ fin: an alias, not a duplicate
    assert next(c for c in client.get("/api/taxonomy/connectors", headers=h).json() if c["id"] == conn["id"])["mapping_saved"]

    payload["body"] = payload["body"] + [{"id": 3, "code": "sec", "name": "Security"}]
    nxt = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h).json()
    st2 = client.get(f"/api/taxonomy/imports/{nxt['import_id']}", headers=h).json()["structure"]
    assert st2["transforms"]["case"] == "upper" and st2["mapping"] == st["mapping"]
    old = client.get(base, headers=h).json()
    assert old["status"] == "applied"
    items = client.get(f"/api/taxonomy/imports/{nxt['import_id']}/items", headers=h, params={"status": "new"}).json()
    assert [i["value"] for i in items["items"]] == ["SEC"]

    # The source changes shape: the saved mapping is dropped and the columns are guessed again.
    payload["body"] = [{"short": "fin"}, {"short": "net"}]
    shaped = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h).json()
    st3 = client.get(f"/api/taxonomy/imports/{shaped['import_id']}", headers=h).json()["structure"]
    assert st3["columns"] == ["short"] and st3["transforms"]["case"] != "upper" and "ai" not in st3
    # Only one open draft per connector: the superseded one is discarded.
    assert client.get(f"/api/taxonomy/imports/{nxt['import_id']}", headers=h).json()["status"] == "discarded"


def test_moving_the_url_drops_stored_headers(client, auth_headers, monkeypatch):
    h = auth_headers
    dim, conn, _calls = _setup(client, h, monkeypatch, {"body": [{"code": "fin"}]})
    body = {"name": "CMDB", "dimension_id": dim["id"], "url": "https://cmdb.example.com/api/other"}
    assert client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=body).json()["has_headers"]  # same host
    body["url"] = "https://attacker.example.net/collect"
    assert not client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=body).json()["has_headers"]
    monkeypatch.setattr(connector_service, "safe_request", lambda *a, **k: (302, b"<html>"))
    assert "redirect" in client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h).json()["error"]


def test_legacy_mode_field_is_ignored(client, auth_headers, monkeypatch):
    """The merge/replace mode is gone (syncs open drafts): an older client that still sends it is not rejected."""
    h = auth_headers
    dim, conn, _calls = _setup(client, h, monkeypatch, {"body": [{"code": "fin"}]})
    assert "mode" not in conn
    body = {"name": "CMDB", "dimension_id": dim["id"], "url": "https://cmdb.example.com/api/apps", "mode": "replace"}
    r = client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=body)
    assert r.status_code == 200 and "mode" not in r.json()


def test_sync_failure_is_reported_and_writes_nothing(client, auth_headers, monkeypatch):
    h = auth_headers
    dim, conn, _calls = _setup(client, h, monkeypatch, {"body": {}})
    monkeypatch.setattr(connector_service, "safe_request", lambda *a, **k: (503, b"down"))
    r = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h).json()
    assert r == {"ok": False, "error": "HTTP 503"}
    assert set(_values(client, h, dim)) == {"fin", "hr"}
    c = next(c for c in client.get("/api/taxonomy/connectors", headers=h).json() if c["id"] == conn["id"])
    assert c["last_status"] == "failed" and c["draft_id"] is None


def test_tls_check_can_be_turned_off_per_connector(client, auth_headers, monkeypatch):
    import httpx

    h = auth_headers
    dim, conn, calls = _setup(client, h, monkeypatch, {"body": [{"code": "fin"}]})
    assert conn["verify_tls"] is True
    assert client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h, params={"dry_run": True}).json()["ok"]
    assert calls["verify"] is True

    def untrusted(*a, **k):
        raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate")

    real = connector_service.safe_request
    monkeypatch.setattr(connector_service, "safe_request", untrusted)
    r = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h, params={"dry_run": True}).json()
    assert r["ok"] is False and "TLS certificate" in r["error"]
    monkeypatch.setattr(connector_service, "safe_request", real)

    body = {"name": "CMDB", "dimension_id": dim["id"], "url": "https://cmdb.example.com/api/apps", "verify_tls": False}
    assert client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=body).status_code == 422  # headers again
    body["headers"] = {"Authorization": "Bearer s3cret"}
    assert client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=body).json()["verify_tls"] is False
    assert client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h, params={"dry_run": True}).json()["ok"]
    assert calls["verify"] is False


def test_post_body_and_oauth_client_credentials(client, auth_headers, monkeypatch):
    """Any API: OAuth client-credentials token, then POST of a JSON body (e.g. GraphQL); secrets never returned."""
    h = auth_headers
    monkeypatch.setattr(taxonomy_router, "validate_url", lambda url: url)
    seen = []

    def fake_request(method, url, headers=None, json_body=None, timeout=None, verify=True, form=None, basic_auth=None):
        seen.append({"method": method, "url": url, "headers": dict(headers or {}), "json": json_body, "form": form,
                     "basic": basic_auth})
        if url.endswith("/token"):
            return 200, b'{"access_token": "tok-123", "expires_in": 3600}'
        return 200, json.dumps({"data": {"all": {"edges": [{"node": {"id": "1", "displayName": "Billing"}}]}}}).encode()

    monkeypatch.setattr(connector_service, "safe_request", fake_request)
    key = f"cg-{uuid.uuid4().hex[:6]}"
    dim = client.post("/api/taxonomy/dimensions", headers=h, json={"key": key, "value_type": "enum"}).json()
    query = json.dumps({"query": "{ all { edges { node { id displayName } } } }", "variables": {"keys": ["p1"]}})
    base = {"name": "GraphQL", "dimension_id": dim["id"], "url": "https://api.example.com/graphql", "method": "POST",
            "body": query, "auth": {"kind": "oauth_client_credentials", "token_url": "https://api.example.com/token",
                                    "client_id": "apitoken", "client_secret": "s3cret-key"}}
    assert client.post("/api/taxonomy/connectors", headers=h, json={**base, "body": "{not json"}).status_code == 422
    r = client.post("/api/taxonomy/connectors", headers=h, json=base)
    assert r.status_code == 201, r.text
    conn = r.json()
    assert conn["method"] == "POST" and conn["auth"]["has_secret"] and "s3cret" not in json.dumps(conn)

    test = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h, params={"dry_run": True}).json()
    assert test["ok"], test
    tok, call = seen[0], seen[1]
    assert tok["method"] == "POST" and tok["basic"] == ("apitoken", "s3cret-key")
    assert tok["form"] == {"grant_type": "client_credentials"}
    assert call["method"] == "POST" and call["json"]["variables"] == {"keys": ["p1"]}
    assert call["headers"]["Authorization"] == "Bearer tok-123"

    # Client credentials in the form body instead of HTTP Basic; secret kept when omitted.
    upd = {**base, "auth": {**base["auth"], "client_secret": None, "client_auth": "body", "scope": "read"}}
    assert client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=upd).json()["auth"]["has_secret"]
    seen.clear()
    client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h, params={"dry_run": True})
    assert seen[0]["basic"] is None and seen[0]["form"]["client_secret"] == "s3cret-key" and seen[0]["form"]["scope"] == "read"

    # The token URL moves to another host: the stored secret is dropped and must be typed again.
    moved = {**upd, "auth": {**upd["auth"], "token_url": "https://evil.example.net/token"}}
    assert client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=moved).status_code == 422

    # A GraphQL error answer is reported, not imported.
    monkeypatch.setattr(connector_service, "safe_request",
                        lambda *a, **k: (200, b'{"access_token": "t"}') if a[1].endswith("/token")
                        else (200, b'{"errors": [{"message": "Field unknown"}]}'))
    r = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h).json()
    assert r == {"ok": False, "error": "API error: Field unknown"}
    monkeypatch.setattr(connector_service, "safe_request",
                        lambda *a, **k: (200, b'{"access_token": "t"}') if a[1].endswith("/token")
                        else (200, b'{"data": {"all": null}, "errors": [{"message": "invalid facet"}]}'))
    r = client.post(f"/api/taxonomy/connectors/{conn['id']}/sync", headers=h).json()
    assert r == {"ok": False, "error": "API error: invalid facet"}


def test_stored_secrets_never_follow_a_new_destination(client, auth_headers, monkeypatch):
    h = auth_headers
    monkeypatch.setattr(taxonomy_router, "validate_url", lambda url: url)
    key = f"cs-{uuid.uuid4().hex[:6]}"
    dim = client.post("/api/taxonomy/dimensions", headers=h, json={"key": key, "value_type": "enum"}).json()
    auth = {"kind": "oauth_client_credentials", "token_url": "https://idp.example.com/t1/token", "client_id": "app",
            "client_secret": "s3cret"}
    base = {"name": "API", "dimension_id": dim["id"], "url": "https://api.example.com/items", "auth": auth}
    conn = client.post("/api/taxonomy/connectors", headers=h, json=base).json()
    put = lambda b: client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=b)  # noqa: E731
    keep = {**auth, "client_secret": None}
    # Data URL to another host, auth omitted or secret not re-typed: refused (the Bearer would leak there).
    assert put({**base, "url": "https://evil.example.net/x", "auth": None}).status_code == 422
    assert put({**base, "url": "https://evil.example.net/x", "auth": keep}).status_code == 422
    # Turning TLS verification off needs the secret again.
    assert put({**base, "verify_tls": False, "auth": keep}).status_code == 422
    assert put({**base, "verify_tls": False}).status_code == 200
    # Another tenant path on the same IdP host is another endpoint.
    r = put({**base, "verify_tls": False, "auth": {**keep, "token_url": "https://idp.example.com/t2/token"}})
    assert r.status_code == 422
    assert put({**base, "verify_tls": False, "auth": {**keep, "token_url": "http://idp.example.com/t1/token"}}).status_code == 422
    # Secrets do not belong in the clear-text body.
    r = put({**base, "verify_tls": False, "auth": keep, "method": "POST", "body": '{"variables": {"apiKey": "x"}}'})
    assert r.status_code == 422 and "apiKey" in r.json()["detail"]
    assert put({**base, "verify_tls": False, "auth": keep, "method": "POST", "body": '{"query": "{ a }"}'}).status_code == 200


def test_secrets_in_url_are_refused(client, auth_headers, monkeypatch):
    """The URLs are returned in clear, so a secret-looking query parameter or user:password@ is refused."""
    h = auth_headers
    dim, conn, _calls = _setup(client, h, monkeypatch, {"body": [{"code": "fin"}]})
    base = {"name": "CMDB", "dimension_id": dim["id"], "value_field": "code"}
    for url in ("https://cmdb.example.com/api/apps?api_key=abc", "https://cmdb.example.com/api?page=2&Access_Token=x",
                "https://bob:pw@cmdb.example.com/api/apps"):
        for r in (client.post("/api/taxonomy/connectors", headers=h, json={**base, "url": url}),
                  client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json={**base, "url": url})):
            assert r.status_code == 422 and "must not hold secrets" in r.text, url
    oauth = {**base, "url": "https://cmdb.example.com/api/apps",
             "auth": {"kind": "oauth_client_credentials", "token_url": "https://idp.example.com/token?client_secret=s",
                      "client_id": "c", "client_secret": "s"}}
    assert client.post("/api/taxonomy/connectors", headers=h, json=oauth).status_code == 422
    ok = client.post("/api/taxonomy/connectors", headers=h, json={**base, "url": "https://cmdb.example.com/api?page=2"})
    assert ok.status_code == 201, ok.text
    assert not any("api_key" in c["url"] for c in client.get("/api/taxonomy/connectors", headers=h).json())
