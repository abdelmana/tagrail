"""What is outside the compliance scope: resources skipped by the configured exclusions (per the latest scan of each
account) and exempted resources (with their causes)."""
from __future__ import annotations

import json
from collections import Counter

from sqlalchemy.orm import Session

from ..models.account import Account
from ..models.inventory import ScanRun
from . import waivers
from .report_service import iso
from .scanner import CONFIG_DELETED, NO_TYPE, NOT_FOUND
from .settings_service import get_platform_settings

SCANS_LOOKBACK = 60
SYSTEM_KINDS = ("not_found", "config_deleted", "no_type")


def exclusions(db: Session, account_id: str = "") -> dict:
    accounts = {a.id for a in db.query(Account.id).filter(Account.enabled.is_(True))}
    if account_id:
        accounts &= {account_id}
    latest: dict[str, tuple] = {}  # account → (scan finished_at, {pattern: {type: n}})
    for scan in db.query(ScanRun).filter(ScanRun.status.in_(("success", "partial")), ScanRun.finished_at.isnot(None)) \
            .order_by(ScanRun.started_at.desc()).limit(SCANS_LOOKBACK):
        try:
            data = json.loads(scan.excluded_json or "{}")
        except ValueError:
            continue
        for acc, patterns in data.items():
            if acc in accounts and acc not in latest:
                latest[acc] = (scan.finished_at, patterns)
        if len(latest) == len(accounts):
            break
    settings = get_platform_settings(db)
    reasons = settings.exclusion_reasons
    rows: dict[str, dict] = {}

    def row(pattern: str, kind: str) -> dict:
        return rows.setdefault(pattern, {"pattern": pattern, "kind": kind, "reason": reasons.get(pattern, ""),
                                         "count": 0, "types": Counter(), "accounts": 0})

    for p in settings.excluded_types:
        row(p, "type")
    for p in settings.excluded_arn_patterns:
        row(p, "arn")
    for _at, patterns in latest.values():
        for pattern, by_type in patterns.items():
            kind = "not_found" if pattern == NOT_FOUND else "config_deleted" if pattern == CONFIG_DELETED else \
                "no_type" if pattern == NO_TYPE else "arn" if pattern in settings.excluded_arn_patterns else "type"
            r = row(pattern, kind)
            r["count"] += sum(by_type.values())
            r["types"].update(by_type)
            r["accounts"] += 1
    items = sorted(rows.values(), key=lambda r: (r["kind"] in SYSTEM_KINDS, -r["count"], r["pattern"]))
    dates = [at for at, _ in latest.values()]
    return {
        "total": sum(r["count"] for r in items), "measured_accounts": len(latest), "accounts": len(accounts),
        "as_of": iso(min(dates)) if dates else None,
        "items": [r | {"types": [{"type": t, "count": n} for t, n in r["types"].most_common(6)],
                       "distinct_types": len(r["types"])} for r in items],
    }


def out_of_scope(db: Session, account_id: str = "") -> dict:
    w = waivers.summary(db, account_id)
    return {"excluded": exclusions(db, account_id),
            "waived": {k: w[k] for k in ("total", "tagrail", "user")} | {
                "reasons": w["reasons"][:8],
                "types": [{k: g[k] for k in ("resource_type", "count")} for g in w["types"][:8]]}}
