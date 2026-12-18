"""Exempted (waived) resources: grouped by resource type and reason, with the resources behind each group."""
from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from ..models.inventory import Resource, ResourceEvent
from . import resource_state
from .apply_errors import RETRYABLE_CAUSES

# Automatic waivers are not forever: past this date the next scan puts the resource back in scope (and the write is retried).
AUTO_REVIEW_DAYS = 30
_CAUSE = re.compile(r"^Remediation failed \((\w+)\)")

_ARN = re.compile(r"arn:aws[\w-]*:[^\s'\",)]+")
_IDS = re.compile(r"\b(?:[0-9a-f]{8}-[0-9a-f-]{20,}|[0-9a-f]{16,}|\d{6,})\b", re.I)


def reason_key(reason: str | None) -> str:
    """Reasons written by Tagrail embed ARNs and request ids: strip them so identical causes group together."""
    text = _IDS.sub("…", _ARN.sub("<arn>", (reason or "").strip()))
    return re.sub(r"\s+", " ", text)[:200] or "—"


def origin(r: Resource) -> str:
    """Stored since migration 0017 (backfill); derived from who waived them for a row that would still lack it."""
    return r.waiver_origin or ("tagrail" if (r.waiver_by or "") == "tagrail" else "user")


def cause(r: Resource) -> str | None:
    """AWS cause of an automatic waiver (None for a human one); derived from the reason on older rows."""
    if r.waiver_cause or origin(r) != "tagrail":
        return r.waiver_cause
    reason = r.waiver_reason or ""
    if reason.startswith("Not taggable on AWS"):
        return "Unsupported"
    m = _CAUSE.match(reason)
    return m.group(1) if m else "Other"


def auto_clause():
    """SQL counterpart of origin() == 'tagrail'."""
    return or_(Resource.waiver_origin == "tagrail",
               and_(Resource.waiver_origin.is_(None), Resource.waiver_by == "tagrail"))


def _log(db: Session, r: Resource, kind: str, before: resource_state.State, actor: str | None, detail: dict,
         scan_id: str | None = None, at: datetime | None = None) -> ResourceEvent:
    ev = ResourceEvent(id=str(uuid.uuid4()), resource_id=r.id, scan_id=scan_id, kind=kind,
                       at=at or datetime.now(timezone.utc), actor=actor, actor_source="tagrail", tool="tagrail",
                       detail_json=json.dumps(detail, default=str))
    resource_state.stamp(ev, before, resource_state.of(r))
    db.add(ev)
    return ev


def waive(r: Resource, reason: str, by: str, until: datetime | None = None, *, cause: str | None = None,
          db: Session | None = None) -> None:
    """db: the resource timeline gets a `waived` event (out of the compliance scope)."""
    auto = by == "tagrail"
    before = resource_state.of(r)
    r.waived, r.waiver_reason, r.waiver_by = True, reason, by
    r.waiver_origin, r.waiver_cause = ("tagrail" if auto else "user"), ((cause or "Other") if auto else None)
    r.waiver_until = until or (datetime.now(timezone.utc) + timedelta(days=AUTO_REVIEW_DAYS) if auto else None)
    if db is not None:
        _log(db, r, "waived", before, by, {"reason": reason, "origin": r.waiver_origin, "cause": r.waiver_cause,
                                            "until": r.waiver_until})


def clear(r: Resource, db: Session | None = None, actor: str | None = None, detail: dict | None = None, *,
          scan_id: str | None = None, at: datetime | None = None) -> None:
    """db: the resource timeline gets a `waiver_lifted` event (back in the compliance scope)."""
    before = resource_state.of(r)
    lifted = {"reason": r.waiver_reason, "cause": cause(r), "by": r.waiver_by, "origin": origin(r)}
    r.waived, r.waiver_reason, r.waiver_until, r.waiver_by, r.waiver_origin, r.waiver_cause = (False, None, None, None,
                                                                                               None, None)
    if db is not None:
        _log(db, r, "waiver_lifted", before, actor, lifted | (detail or {}), scan_id, at)


def _query(db: Session, account_id: str = "", resource_type: str = ""):
    q = db.query(Resource).filter(Resource.deleted_at.is_(None), Resource.waived.is_(True))
    if account_id:
        q = q.filter(Resource.account_id == account_id)
    if resource_type:
        q = q.filter(Resource.resource_type == resource_type)
    return q


def summary(db: Session, account_id: str = "") -> dict:
    by_type: dict[str, dict] = {}
    reasons: Counter = Counter()
    reason_types: dict[str, Counter] = {}
    origins: Counter = Counter()
    causes: Counter = Counter()
    accounts: Counter = Counter()
    for r in _query(db, account_id).yield_per(1000):
        key, o = reason_key(r.waiver_reason), origin(r)
        g = by_type.setdefault(r.resource_type, {"resource_type": r.resource_type, "service": r.service, "count": 0,
                                                 "tagrail": 0, "user": 0, "reasons": Counter(), "accounts": set()})
        g["count"] += 1
        g[o] += 1
        g["reasons"][key] += 1
        g["accounts"].add(r.account_id)
        reasons[key] += 1
        reason_types.setdefault(key, Counter())[r.resource_type] += 1
        origins[o] += 1
        if o == "tagrail":
            causes[cause(r) or "Other"] += 1
        accounts[r.account_id] += 1
    types = sorted(by_type.values(), key=lambda g: (-g["count"], g["resource_type"]))
    return {
        "total": sum(origins.values()), "tagrail": origins["tagrail"], "user": origins["user"],
        "types": [{**g, "accounts": len(g["accounts"]),
                   "reasons": [{"reason": k, "count": n} for k, n in g["reasons"].most_common(6)],
                   "distinct_reasons": len(g["reasons"])} for g in types],
        "reasons": [{"reason": k, "count": n, "types": [{"type": t, "count": c} for t, c in reason_types[k].most_common(4)]}
                    for k, n in reasons.most_common(15)],
        "accounts": [{"account_id": a, "count": n} for a, n in accounts.most_common()],
        "causes": [{"cause": c, "count": n, "retryable": c in RETRYABLE_CAUSES} for c, n in causes.most_common()],
        "review_days": AUTO_REVIEW_DAYS,
    }


def resources(db: Session, resource_type: str, account_id: str = "", reason: str = "", offset: int = 0,
              limit: int = 100) -> tuple[int, list[Resource]]:
    rows = [r for r in _query(db, account_id, resource_type).order_by(Resource.name)
            if not reason or reason_key(r.waiver_reason) == reason]
    return len(rows), rows[offset:offset + limit]


# ── Bulk lift of automatic waivers, by cause ───────────────────────────────

MAX_LIFT = 2000
LIFT_PREVIEWS_PER_MINUTE = 20  # per user (routers/inventory.py)


def _lift_query(db: Session, cause_: str, account_id: str = "", resource_type: str = ""):
    """Automatic waivers of one cause, filtered in SQL on the stored columns; human waivers are never part of it."""
    return _query(db, account_id, resource_type).filter(Resource.waiver_origin == "tagrail",
                                                        Resource.waiver_cause == cause_)


def lift_scope(db: Session, cause_: str, account_id: str = "", resource_type: str = "") -> list[Resource]:
    return _lift_query(db, cause_, account_id, resource_type).order_by(Resource.id).all()


def lift_preview(db: Session, cause_: str, account_id: str = "", resource_type: str = "") -> dict:
    def counts(col, limit=None):
        q = (_lift_query(db, cause_, account_id, resource_type).with_entities(col, func.count())
             .group_by(col).order_by(func.count().desc(), col))
        return (q.limit(limit) if limit else q).all()

    accounts = counts(Resource.account_id)
    return {"cause": cause_, "total": sum(n for _, n in accounts), "limit": MAX_LIFT,
            "retryable": cause_ in RETRYABLE_CAUSES,
            "accounts": [{"account_id": a, "count": n} for a, n in accounts],
            "types": [{"type": t, "count": n} for t, n in counts(Resource.resource_type, 8)]}


def lift(db: Session, rows: list[Resource], actor: str) -> list[str]:
    """Back in scope (caller commits): the next proposal generation and the next apply retry the write. Each resource
    keeps what was lifted in its timeline."""
    for r in rows:
        clear(r, db, actor, {"bulk": True})
    return [r.id for r in rows]
