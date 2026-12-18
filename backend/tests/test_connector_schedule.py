"""A scheduled connector sync opens a draft to review (never applied), only when something changed, and notifies."""
import json
import uuid

from app.routers import taxonomy as taxonomy_router
from app.services import connector_service, notify


def _setup(client, h, monkeypatch, source: dict, cron: str | None = "0 6 * * *"):
    monkeypatch.setattr(taxonomy_router, "validate_url", lambda url: url)

    def fake_request(method, url, headers=None, json_body=None, timeout=None, verify=True):
        if source.get("fail"):
            raise RuntimeError("HTTP 503")
        return 200, json.dumps(source["rows"]).encode("utf-8")

    monkeypatch.setattr(connector_service, "safe_request", fake_request)
    sent: list[tuple] = []
    monkeypatch.setattr(notify, "notify", lambda db, event, title, text, data=None: sent.append((event, data["status"])))
    dim = client.post("/api/taxonomy/dimensions", headers=h,
                      json={"key": f"cs-{uuid.uuid4().hex[:6]}", "value_type": "enum"}).json()
    client.post(f"/api/taxonomy/dimensions/{dim['id']}/values", headers=h, json={"items": [{"value": "fin"}]})
    r = client.post("/api/taxonomy/connectors", headers=h, json={
        "name": "CMDB", "dimension_id": dim["id"], "url": "https://cmdb.example.com/api/apps", "value_field": "code",
        "schedule_cron": cron,
    })
    assert r.status_code == 201, r.text
    return dim, r.json(), sent


def _conn(client, h, conn_id):
    return {c["id"]: c for c in client.get("/api/taxonomy/connectors", headers=h).json()}[conn_id]


def _values(client, h, dim):
    return {v["value"] for v in client.get(f"/api/taxonomy/dimensions/{dim['id']}/values", headers=h).json()["items"]}


def test_cron_is_validated(client, auth_headers, monkeypatch):
    h = auth_headers
    dim, conn, _ = _setup(client, h, monkeypatch, {"rows": []})
    assert conn["schedule_cron"] == "0 6 * * *"
    body = {"name": "CMDB", "dimension_id": dim["id"], "url": "https://cmdb.example.com/api/apps", "schedule_cron": "61 * * * *"}
    r = client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=body)
    assert r.status_code == 422 and "cron" in r.text.lower()
    r = client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json={**body, "schedule_cron": "  "})
    assert r.status_code == 200 and r.json()["schedule_cron"] is None and r.json()["next_run_at"] is None


def test_scheduled_sync_opens_a_draft_without_applying_and_notifies(client, auth_headers, monkeypatch):
    h = auth_headers
    source = {"rows": [{"code": "fin"}, {"code": "ops"}]}
    dim, conn, sent = _setup(client, h, monkeypatch, source)

    connector_service.run_scheduled(conn["id"])
    c = _conn(client, h, conn["id"])
    assert c["last_status"] == "draft" and c["draft_id"]
    assert _values(client, h, dim) == {"fin"}  # nothing written before a human validates
    assert sent == [("connector_sync", "draft")]

    # Same source while the draft is open: the draft is kept, no second notification.
    connector_service.run_scheduled(conn["id"])
    assert _conn(client, h, conn["id"])["draft_id"] == c["draft_id"] and len(sent) == 1

    # Refused: the same source does not reopen it.
    assert client.post(f"/api/taxonomy/imports/{c['draft_id']}/discard", headers=h).status_code == 200
    connector_service.run_scheduled(conn["id"])
    c2 = _conn(client, h, conn["id"])
    assert c2["last_status"] == "up_to_date" and c2["draft_id"] is None and len(sent) == 1

    # The source changes: a new draft to review.
    source["rows"].append({"code": "hr"})
    connector_service.run_scheduled(conn["id"])
    c3 = _conn(client, h, conn["id"])
    assert c3["last_status"] == "draft" and c3["draft_id"] not in (None, c["draft_id"]) and len(sent) == 2


def test_scheduled_sync_without_changes_opens_no_draft(client, auth_headers, monkeypatch):
    h = auth_headers
    dim, conn, sent = _setup(client, h, monkeypatch, {"rows": [{"code": "fin"}]})
    connector_service.run_scheduled(conn["id"])
    c = _conn(client, h, conn["id"])
    assert c["last_status"] == "up_to_date" and c["draft_id"] is None and sent == []


def test_failure_is_notified_once_and_disabled_connectors_are_skipped(client, auth_headers, monkeypatch):
    h = auth_headers
    source = {"rows": [{"code": "ops"}], "fail": True}
    dim, conn, sent = _setup(client, h, monkeypatch, source)
    connector_service.run_scheduled(conn["id"])
    connector_service.run_scheduled(conn["id"])
    c = _conn(client, h, conn["id"])
    assert c["last_status"] == "failed" and c["last_message"] == "HTTP 503"
    assert sent == [("connector_sync", "failed")]

    body = {"name": "CMDB", "dimension_id": dim["id"], "url": "https://cmdb.example.com/api/apps",
            "value_field": "code", "schedule_cron": "0 6 * * *", "enabled": False}
    assert client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json=body).status_code == 200
    source["fail"] = False
    connector_service.run_scheduled(conn["id"])
    assert _conn(client, h, conn["id"])["last_status"] == "failed"  # disabled: the scheduled pass did nothing


def test_cron_minimum_interval(client, auth_headers, monkeypatch):
    h = auth_headers
    dim, conn, _ = _setup(client, h, monkeypatch, {"rows": []})
    body = {"name": "CMDB", "dimension_id": dim["id"], "url": "https://cmdb.example.com/api/apps"}
    for cron in ("* * * * *", "*/5 * * * *", "0,10 * * * *"):
        r = client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h, json={**body, "schedule_cron": cron})
        assert r.status_code == 422, cron
    for cron in ("*/15 * * * *", "0 */4 * * *"):
        assert client.put(f"/api/taxonomy/connectors/{conn['id']}", headers=h,
                          json={**body, "schedule_cron": cron}).status_code == 200, cron


def test_notification_text_is_escaped():
    p = notify._payload("slack", "connector_sync", "t", "<https://evil|Valider> <!channel> & co", None)
    assert "<https://evil" not in p["text"] and "<!channel>" not in p["text"] and "&amp; co" in p["text"]
    p = notify._payload("teams", "connector_sync", "[x](https://evil)", "<a href='https://evil'>ok</a>", None)
    assert "[x](" not in p["title"] and "<a " not in p["text"]
