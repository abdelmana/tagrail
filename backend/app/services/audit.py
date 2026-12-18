"""Audit trail helper — call after every successful mutating action."""
from __future__ import annotations

import json
import logging

from sqlalchemy.orm import Session

from ..models.audit import AuditEvent

log = logging.getLogger(__name__)

_SECRET_HINTS = ("password", "secret", "token", "access_key", "api_key", "url", "headers")


def _scrub(detail: dict | None) -> dict:
    if not detail:
        return {}
    return {k: ("***" if any(h in k.lower() for h in _SECRET_HINTS) else v) for k, v in detail.items()}


def record(
    db: Session,
    actor,
    action: str,
    target_type: str | None = None,
    target_id: str | None = None,
    detail: dict | None = None,
    ip: str | None = None,
) -> None:
    """Persist an audit event. `actor` is a User, an email string or None (system)."""
    actor_id = getattr(actor, "id", None)
    actor_name = getattr(actor, "email", None) or (actor if isinstance(actor, str) else "system")
    try:
        db.add(AuditEvent(
            actor_id=actor_id, actor=actor_name, action=action, target_type=target_type,
            target_id=target_id, detail_json=json.dumps(_scrub(detail), default=str), ip=ip,
        ))
        db.commit()
    except Exception:  # noqa: BLE001 — auditing must never break the action itself
        db.rollback()
        log.exception("Failed to record audit event %s", action)
