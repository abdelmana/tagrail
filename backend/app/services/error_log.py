"""Every failed tagging attempt on AWS: stored in database (AWS errors page) and appended to a JSONL journal."""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..ai.redact import secrets
from ..config import get_settings
from ..database import SessionLocal
from ..models.remediation import ApplyError, Proposal
from .apply_errors import details

log = logging.getLogger(__name__)

MAX_BYTES = 50 * 1024 * 1024
_LOCK = threading.Lock()


def _journal(entry: dict) -> None:
    path = get_settings().tagging_error_log
    if not path:
        return
    line = json.dumps(entry, ensure_ascii=False, default=str)
    try:
        with _LOCK:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) > MAX_BYTES:
                os.replace(path, f"{path}.1")
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError as e:  # the journal must never break a remediation
        log.warning("Cannot write tagging error log %s: %s", path, e)


def resolve(db: Session, resource_id: str | None, resolution: str, at: datetime | None = None) -> None:
    """Close the active error of a resource (succeeded: a later write went through; superseded: a newer failure)."""
    if resource_id:
        db.query(ApplyError).filter(ApplyError.resource_id == resource_id, ApplyError.resolved_at.is_(None)) \
            .update({"resolved_at": at or datetime.now(timezone.utc), "resolution": resolution}, synchronize_session=False)


def to_row(db: Session, entry: dict, at: datetime) -> ApplyError:
    rid = entry.get("resource_id")
    if not rid and entry.get("proposal_id") and (prop := db.get(Proposal, entry["proposal_id"])):
        rid = prop.resource_id
    message = str(entry.get("error") or "")  # raw: the principal / policy ARNs are read from it
    removed = entry.get("handled") == "removed"
    return ApplyError(
        at=at, cause=entry.get("cause") or "Other", missing_action=entry.get("missing_action"),
        **{k: v for k, v in details(message).items() if k != "policy_arn"},
        handled=entry.get("handled"), account_id=entry.get("account_id"), aws_account_id=entry.get("aws_account_id"),
        region=entry.get("region"), resource_type=entry.get("resource_type"), resource_id=rid,
        name=(entry.get("name") or "")[:512] or None, arn=entry.get("arn"), proposal_id=entry.get("proposal_id"),
        source=entry.get("source"), agent_run_id=entry.get("agent_run_id"),
        changes_json=json.dumps(entry.get("changes") or []), error=secrets(message)[:2000],
        # AWS confirmed the resource is gone: nothing left to fix.
        resolved_at=at if removed else None, resolution="deleted" if removed else None,
    )


def record(entry: dict, db: Session | None = None) -> None:
    """db: added to the caller's session (committed with the proposal status); otherwise stored on its own."""
    at = datetime.now(timezone.utc)
    _journal({"at": at.isoformat(), **entry, "error": secrets(str(entry.get("error") or ""))})
    own = db is None
    s = SessionLocal() if own else db
    try:
        row = to_row(s, entry, at)
        resolve(s, row.resource_id, "superseded", at)
        s.add(row)
        if own:
            s.commit()
    except Exception as e:  # noqa: BLE001 — recording a failure must never break a remediation
        log.warning("Cannot store tagging error: %s", e)
        if own:
            s.rollback()
    finally:
        if own:
            s.close()
