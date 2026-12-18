"""HTTP(S) connector feeding the values of a dimension. A sync never writes values: it fetches the source and opens a
value-import draft (AI analysis, diff that never overwrites, human validation) — see `value_import/service.py`."""
from __future__ import annotations

import hashlib
import json
import logging
import ssl
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from ..core.security import decrypt_secret
from ..models.taxonomy import ReferentialConnector, ValueImport
from .net_guard import OutboundBlocked, safe_request
from .value_import import service as vi
from .value_import.parse import decode, parse

log = logging.getLogger(__name__)


def _dig(obj, path: str):
    for part in [p for p in (path or "").split(".") if p]:
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit():
            obj = obj[int(part)] if int(part) < len(obj) else None
        else:
            return None
    return obj


def _status(status: int, what: str = "") -> None:
    if status >= 300:  # redirects are not followed (SSRF): the target URL must answer directly
        raise RuntimeError(f"{what}HTTP {status}" + (" (redirects are refused)" if status < 400 else ""))


def _oauth_token(conn: ReferentialConnector) -> str:
    """OAuth 2 client-credentials grant. The response body is never echoed back (it may hold secrets)."""
    if not conn.oauth_token_url or not conn.oauth_client_id or not conn.oauth_secret_enc:
        raise RuntimeError("OAuth: token URL, client id and secret are required.")
    secret = decrypt_secret(conn.oauth_secret_enc)
    form = {"grant_type": "client_credentials", **({"scope": conn.oauth_scope} if conn.oauth_scope else {})}
    basic = None
    if conn.oauth_client_auth == "body":
        form.update(client_id=conn.oauth_client_id, client_secret=secret)
    else:
        basic = (conn.oauth_client_id, secret)
    status, body = safe_request("POST", conn.oauth_token_url, headers={"Accept": "application/json"}, form=form,
                                basic_auth=basic, verify=conn.verify_tls)
    _status(status, "Token endpoint: ")
    try:
        token = json.loads(body.decode("utf-8")).get("access_token")
    except (ValueError, AttributeError):
        token = None
    if not isinstance(token, str) or not token:
        raise RuntimeError("Token endpoint: no access_token in the response.")
    return token


def _graphql_errors(text: str) -> None:
    """A GraphQL API answers 200 with `errors` and no (or only null) data: report it instead of importing the errors."""
    if not text.lstrip().startswith("{"):
        return
    try:
        doc = json.loads(text)
    except ValueError:
        return
    errors = doc.get("errors") if isinstance(doc, dict) else None
    data = doc.get("data")
    empty = not data or (isinstance(data, dict) and all(v in (None, [], {}) for v in data.values()))
    if isinstance(errors, list) and errors and empty:  # {"data": {"allFactSheets": null}, "errors": [...]}
        first = errors[0].get("message") if isinstance(errors[0], dict) else errors[0]
        raise RuntimeError(f"API error: {str(first)[:300]}")


def fetch_source(conn: ReferentialConnector) -> str:
    """The raw source as text (JSON, CSV or a plain list). `items_path` only narrows a JSON document."""
    headers = json.loads(decrypt_secret(conn.headers_enc)) if conn.headers_enc else {}
    headers.setdefault("Accept", "application/json, text/csv;q=0.9, text/plain;q=0.8")
    if conn.auth_kind == "oauth_client_credentials":
        headers["Authorization"] = f"Bearer {_oauth_token(conn)}"
    body_doc = json.loads(conn.body_json) if conn.method == "POST" and conn.body_json else None
    status, body = safe_request(conn.method or "GET", conn.url, headers=headers, json_body=body_doc,
                                verify=conn.verify_tls)
    _status(status)
    text, _encoding = decode(body)
    _graphql_errors(text)
    if conn.items_path:
        try:
            node = _dig(json.loads(text), conn.items_path)
        except ValueError:
            raise RuntimeError("items_path is set but the response is not JSON.") from None
        if not isinstance(node, (list, dict)):
            raise RuntimeError("items_path does not point to an array.")
        text = json.dumps(node, ensure_ascii=False)
    if not text.strip():
        raise RuntimeError("Empty response.")
    return text


def _error(e: Exception) -> str:
    """Only our own messages reach the client; anything else (e.g. SQL with parameters) stays in the server log."""
    if isinstance(e, (RuntimeError, OutboundBlocked, ValueError, UnicodeError)):
        return str(e)[:500]
    if isinstance(e, httpx.HTTPError):  # network-level failure: say what happened, no traceback
        if isinstance(e.__context__, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e):
            return "TLS certificate not trusted (self-signed chain or TLS-inspecting proxy)."
        return f"Connection failed: {type(e).__name__}"
    log.exception("connector sync failed")
    return "Internal error."


def close_drafts(db: Session, conn_id: str, keep: str | None = None) -> None:
    """Superseded open drafts of a connector are discarded (their source text is dropped)."""
    for imp in db.query(ValueImport).filter(ValueImport.connector_id == conn_id, ValueImport.status == "draft"):
        if imp.id != keep:
            imp.status, imp.raw_text = "discarded", ""


def _hint(text: str, conn: ReferentialConnector) -> dict | None:
    """Columns named in the connector settings, used as the first mapping when no validated one exists yet."""
    for idx, t in enumerate(parse(text, conn.name)):
        names = t.names
        if conn.value_field and conn.value_field in names:
            mapping = {"value": names.index(conn.value_field)}
            for role, field in (("label", conn.label_field), ("parent", conn.parent_field)):
                if field and field in names:
                    mapping[role] = names.index(field)
            return {"table": idx, "header": t.header, "mapping": mapping, "columns": names}
    return None


def preview(conn: ReferentialConnector) -> dict:
    """Test the connection: what the source holds, without creating anything."""
    try:
        tables = parse(fetch_source(conn), conn.name)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": _error(e)}
    return {"ok": True, "tables": [{"name": t.name, "rows": len(t.body), "columns": t.names[:12]} for t in tables[:5]]}


def changes(stats: dict) -> int:
    """Rows of the diff that would add or modify something (everything that is not already identical)."""
    return int(stats.get("total", 0)) - int((stats.get("status") or {}).get("same", 0))


def draft(db: Session, conn: ReferentialConnector, actor: str, scheduled: bool = False) -> dict:
    """Fetch the source and open a draft import for review. An open draft of the same data is returned, not duplicated.
    `scheduled`: a source already validated or refused as is, or a diff with nothing to add or modify, opens no draft
    (status `up_to_date`) — a refusal holds until the source changes."""
    try:
        text = fetch_source(conn)
        sha = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
        latest = (db.query(ValueImport).filter(ValueImport.connector_id == conn.id, ValueImport.sha256 == sha)
                  .order_by(ValueImport.created_at.desc()))
        same = latest.filter(ValueImport.status == "draft").first()
        decided = scheduled and same is None and latest.filter(ValueImport.status.in_(("applied", "discarded"))).first()
        if same is not None:
            imp, reused = same, True
        elif decided:
            imp, reused = None, False
        else:
            saved = json.loads(conn.structure_json) if conn.structure_json else None
            imp = vi.create(db, conn.dimension, text, "connector", conn.name, actor, connector_id=conn.id,
                            structure=saved or _hint(text, conn))
            reused = False
            if scheduled and not changes(imp._load(imp.stats_json, {})):
                imp.status, imp.raw_text, imp = "discarded", "", None
        close_drafts(db, conn.id, keep=imp.id if imp else None)
        conn.last_status, conn.last_message = ("draft" if imp else "up_to_date"), None
    except Exception as e:  # noqa: BLE001
        db.rollback()
        conn.last_status, conn.last_message = "failed", _error(e)
        imp, reused = None, False
    conn.last_sync_at = datetime.now(timezone.utc)
    db.commit()
    if conn.last_status == "failed":
        return {"ok": False, "error": conn.last_message}
    if imp is None:
        return {"ok": True, "import_id": None, "reused": False, "stats": {}, "up_to_date": True}
    return {"ok": True, "import_id": imp.id, "reused": reused, "stats": imp._load(imp.stats_json, {})}


def run_scheduled(conn_id: str) -> None:
    """Cron entry point: open a draft to review (never applied) and notify when one is waiting or the sync fails."""
    from ..database import SessionLocal
    from . import audit, notify

    db = SessionLocal()
    try:
        conn = db.get(ReferentialConnector, conn_id)
        if conn is None or not conn.enabled or not conn.schedule_cron:
            return
        before = conn.last_status
        was_failed = before == "failed"
        result = draft(db, conn, "scheduler", scheduled=True)
        stats = result.get("stats") or {}
        if conn.last_status != before or (result.get("import_id") and not result.get("reused")):  # state changes only
            audit.record(db, None, "taxonomy.connector.sync", "connector", conn.id,
                         {"trigger": "schedule", "ok": result["ok"], "import_id": result.get("import_id"),
                          "changes": changes(stats) if stats else 0, "error": result.get("error")})
        key = conn.dimension.key if conn.dimension else ""
        if not result["ok"] and not was_failed:  # notified once when it starts failing, not at every pass
            notify.notify(db, "connector_sync", f"Tagrail connector failed: {conn.name}",
                          f"Scheduled sync of {conn.name} ({key}) failed: {result['error']}",
                          {"connector_id": conn.id, "status": "failed"})
        elif result.get("import_id") and not result.get("reused"):
            notify.notify(db, "connector_sync", f"Tagrail connector draft to review: {conn.name}",
                          f"{conn.name} ({key}): {changes(stats)} value(s) to add or modify. Review and validate "
                          f"or refuse the draft in Taxonomy › Connectors.",
                          {"connector_id": conn.id, "status": "draft", "import_id": result["import_id"]})
    except Exception:  # noqa: BLE001 — a scheduled job must never take the scheduler down
        db.rollback()
        if db.get(ReferentialConnector, conn_id) is None:  # deleted during the pass: no orphan draft left open
            close_drafts(db, conn_id)
            db.commit()
        else:
            log.exception("Scheduled connector sync %s failed", conn_id)
    finally:
        db.close()
