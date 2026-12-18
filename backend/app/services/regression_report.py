"""Regressions as a to-do list: open / closed rows with cause, who closed them, badges, and the KPIs of the tab.

Window rule: open regressions are always listed whatever their age; closed ones when closed_at is in the window.
"""
from __future__ import annotations

import statistics
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from ..models.account import Account
from ..models.inventory import Resource, ResourceEvent
from .report_service import _aware, event_to_dict, iso, utcnow

STATUSES = ("open", "closed", "all")
CLOSERS = ("agent", "tagrail_user", "iac", "console", "script", "other", "pending", "unknown", "taxonomy", "deletion")
TAGRAIL_CLOSERS = ("agent", "tagrail_user")
OWNER_CLOSERS = ("iac", "console", "script", "other")
UNKNOWN_CLOSERS = ("pending", "unknown")
CORRECTED = ("fixed", "remediated")  # the causes that count in the MTTR and the Tagrail / owners share
IAC_TOOLS = ("terraform", "cloudformation", "cdk", "pulumi")
ATTRIBUTION_DAYS = 90  # CloudTrail LookupEvents history
MAX_ROWS = 10_000


def closer_of(cause: str | None, closing: ResourceEvent | None, now: datetime, attribution_enabled: bool = True) -> str | None:
    if cause is None:
        return None
    if cause == "rescored":
        return "taxonomy"
    if cause == "deleted":
        return "deletion"
    if cause == "remediated":
        return "agent" if closing is not None and (closing.actor or "").startswith("agent:") else "tagrail_user"
    tool = closing.tool if closing is not None else None
    if tool in IAC_TOOLS:
        return "iac"
    if tool == "console":
        return "console"
    if tool in ("cli", "sdk"):
        return "script"
    if tool:
        return "other"
    if (closing is None or not attribution_enabled or closing.detail.get("attribution") == "not_found"
            or _aware(closing.at) < now - timedelta(days=ATTRIBUTION_DAYS)):
        return "unknown"
    return "pending"


def _closing_events(db: Session, ids: list[str]) -> dict[str, ResourceEvent]:
    out: dict[str, ResourceEvent] = {}
    ids = [i for i in ids if i]
    for i in range(0, len(ids), 500):
        out.update({e.id: e for e in db.query(ResourceEvent).filter(ResourceEvent.id.in_(ids[i:i + 500]))})
    return out


def _attribution_enabled(db: Session) -> bool:
    from .settings_service import get_platform_settings

    return bool(get_platform_settings(db).attribution_enabled)


def _scope(q, account_id: str | list[str] | None, resource_type: str | list[str] | None):
    """One value (API filters) or a list (Excel report scope); empty = everything."""
    accounts = [account_id] if isinstance(account_id, str) else list(account_id or [])
    types = [resource_type] if isinstance(resource_type, str) else list(resource_type or [])
    if accounts:
        q = q.filter(Resource.account_id.in_(accounts))
    if types:
        q = q.filter(Resource.resource_type.in_(types))
    return q


def rows(db: Session, days: int = 30, status: str = "all", causes: list[str] | None = None,
         closers: list[str] | None = None, scan_id: str | None = None, actor: str | None = None,
         account_id=None, resource_type=None, limit: int = 1000) -> list[dict]:
    now = utcnow()
    since = now - timedelta(days=days)
    q = _scope(db.query(ResourceEvent, Resource).join(Resource, Resource.id == ResourceEvent.resource_id)
               .filter(ResourceEvent.kind == "regression"), account_id, resource_type)
    if actor:
        q = q.filter(ResourceEvent.actor == actor)
    if scan_id:  # opened or closed by this scan, whatever the window
        closing = aliased(ResourceEvent)
        q = q.filter(or_(ResourceEvent.scan_id == scan_id,
                         ResourceEvent.closed_by_event_id.in_(select(closing.id).where(closing.scan_id == scan_id))))
        if status == "open":
            q = q.filter(ResourceEvent.closed_at.is_(None))
        elif status == "closed":
            q = q.filter(ResourceEvent.closed_at.isnot(None))
    elif status == "open":
        q = q.filter(ResourceEvent.closed_at.is_(None))
    elif status == "closed":
        q = q.filter(ResourceEvent.closed_at >= since)
    else:
        q = q.filter(or_(ResourceEvent.closed_at.is_(None), ResourceEvent.closed_at >= since))
    if causes:
        q = q.filter(ResourceEvent.close_cause.in_(causes))
    found = q.limit(MAX_ROWS).all()
    if not found:
        return []

    closing_by_id = _closing_events(db, [e.closed_by_event_id for e, _ in found])
    rids = list({r.id for _, r in found})
    recurrence: Counter = Counter()
    later: dict[str, datetime] = {}
    for i in range(0, len(rids), 500):
        chunk = rids[i:i + 500]
        recurrence.update(dict(db.query(ResourceEvent.resource_id, func.count(ResourceEvent.id))
                               .filter(ResourceEvent.resource_id.in_(chunk), ResourceEvent.kind == "regression")
                               .group_by(ResourceEvent.resource_id).all()))
        # A Tagrail write or a tag change after the regression that did not close it = partial correction.
        later.update({rid: _aware(at) for rid, at in db.query(ResourceEvent.resource_id, func.max(ResourceEvent.at))
                      .filter(ResourceEvent.resource_id.in_(chunk), ResourceEvent.kind.in_(("remediated", "tags_changed")))
                      .group_by(ResourceEvent.resource_id).all()})
    accounts = {a.id: a for a in db.query(Account)}
    enabled = _attribution_enabled(db)

    out = []
    for e, r in found:
        opened = _aware(e.at)
        closed_at = _aware(e.closed_at)
        closing = closing_by_id.get(e.closed_by_event_id or "")
        closer = closer_of(e.close_cause, closing, now, enabled)
        if closers and closer not in closers:
            continue
        acc = accounts.get(r.account_id or "")
        row = event_to_dict(e, r)
        row |= {
            "status": "open" if closed_at is None else "closed",
            "account_name": acc.name if acc else None,
            "days": round(((closed_at or now) - opened).total_seconds() / 86400, 1) if opened else None,
            "closure": None if closed_at is None else {
                "at": iso(closed_at), "cause": e.close_cause, "closer": closer, "event_id": e.closed_by_event_id,
                "actor": closing.actor if closing else None, "tool": closing.tool if closing else None,
                "scan_id": closing.scan_id if closing else None,
                "source": closing.detail.get("source") if closing is not None and e.close_cause == "remediated" else None,
            },
            "badges": {
                "partial": closed_at is None and opened is not None and (later.get(r.id) or opened) > opened,
                "waived": bool(r.waived),
                "reopened": e.reopened_count or 0,
                "recurrent": recurrence.get(r.id, 1),
                "stale": closed_at is None and (acc is None or not acc.enabled),
            },
        }
        out.append(row)
    # Open first, oldest first (the longest-standing debt on top); then closed, latest closure first.
    still_open = sorted((x for x in out if x["status"] == "open"), key=lambda x: x["at"] or "")
    closed = sorted((x for x in out if x["status"] == "closed"), key=lambda x: x["closure"]["at"] or "", reverse=True)
    return (still_open + closed)[:limit]


def summary(db: Session, days: int = 30, account_id=None, resource_type=None) -> dict:
    now = utcnow()
    since = now - timedelta(days=days)
    base = _scope(db.query(ResourceEvent, Resource).join(Resource, Resource.id == ResourceEvent.resource_id)
                  .filter(ResourceEvent.kind == "regression"), account_id, resource_type)
    enabled_accounts = {a.id for a in db.query(Account.id).filter(Account.enabled.is_(True))}
    open_rows = base.filter(ResourceEvent.closed_at.is_(None)).with_entities(
        ResourceEvent.at, Resource.waived, Resource.account_id).all()
    counted = [at for at, waived, acc in open_rows if not waived and acc in enabled_accounts]
    new = base.filter(ResourceEvent.at >= since).with_entities(func.count(ResourceEvent.id)).scalar()
    closed = base.filter(ResourceEvent.closed_at >= since).with_entities(
        ResourceEvent.at, ResourceEvent.closed_at, ResourceEvent.close_cause, ResourceEvent.closed_by_event_id).all()
    closing_by_id = _closing_events(db, [c[3] for c in closed])
    enabled = _attribution_enabled(db)
    by_cause: Counter = Counter()
    by_closer: Counter = Counter()
    hours: list[float] = []
    for at, closed_at, cause, by in closed:
        by_cause[cause] += 1
        closer = closer_of(cause, closing_by_id.get(by or ""), now, enabled)
        by_closer[closer] += 1
        if cause in CORRECTED:
            hours.append((_aware(closed_at) - _aware(at)).total_seconds() / 3600)
    corrected = sum(by_closer[c] for c in TAGRAIL_CLOSERS + OWNER_CLOSERS + UNKNOWN_CLOSERS)

    def share(keys) -> float | None:
        return round(100 * sum(by_closer[c] for c in keys) / corrected, 1) if corrected else None

    return {
        "days": days,
        "open": len(counted),
        "open_over_30d": sum(1 for at in counted if _aware(at) < now - timedelta(days=30)),
        "open_waived": sum(1 for _, waived, _ in open_rows if waived),
        "open_stale": sum(1 for _, waived, acc in open_rows if not waived and acc not in enabled_accounts),
        "new": new,
        "closed": len(closed),
        "closed_by_cause": {c: by_cause.get(c, 0) for c in ("fixed", "remediated", "rescored", "deleted")},
        "by_closer": {c: by_closer.get(c, 0) for c in CLOSERS},
        "corrected": corrected,
        "mttr_hours_median": round(statistics.median(hours), 1) if hours else None,
        "mttr_hours_mean": round(sum(hours) / len(hours), 1) if hours else None,
        "share": {"tagrail": share(TAGRAIL_CLOSERS), "owners": share(OWNER_CLOSERS), "unknown": share(UNKNOWN_CLOSERS)},
    }


def closed_per_scan(db: Session, scan_ids: list[str]) -> dict[str, int]:
    """Regressions closed by an event of each scan (Tagrail remediations have no scan: not counted)."""
    if not scan_ids:
        return {}
    closing = aliased(ResourceEvent)
    return dict(db.query(closing.scan_id, func.count(ResourceEvent.id))
                .join(closing, closing.id == ResourceEvent.closed_by_event_id)
                .filter(ResourceEvent.kind == "regression", closing.scan_id.in_(scan_ids))
                .group_by(closing.scan_id).all())
