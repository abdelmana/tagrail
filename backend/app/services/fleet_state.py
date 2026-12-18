"""Fleet state: the latest known scan of every account at a given time.

A scan is one execution on any scope. The fleet state at T keeps, for each enabled account, the last success|partial
scan started at or before T that holds that account; a targeted scan (an agent on one account) only moves its account,
and an account a partial scan failed on keeps its previous values."""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from ..models.account import Account
from ..models.inventory import ScanRun

DONE = ("success", "partial")
FLEET_STALE_HOURS = 48
LOOKBACK_DAYS = 400


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Entry:
    """One account as seen by one scan."""
    scan_id: str
    started_at: datetime
    finished_at: datetime | None
    acc: dict  # by_account_json[account]: name, total, compliant, score
    slices: dict  # resource_type -> [total, compliant, score_sum, iac?, complete?]


_COLS = (ScanRun.id, ScanRun.started_at, ScanRun.finished_at, ScanRun.by_account_json, ScanRun.by_slice_json)


def entries(row) -> dict[str, Entry]:
    """Per-account entries of a scan row (id, started_at, finished_at, by_account_json, by_slice_json)."""
    by_acc = json.loads(row[3] or "{}")
    if not by_acc:
        return {}
    slices: dict[str, dict] = defaultdict(dict)
    for key, vals in json.loads(row[4] or "{}").items():
        acc, _, rtype = key.partition("|")
        slices[acc][rtype] = vals
    started, finished = _aware(row[1]), _aware(row[2])
    return {acc: Entry(row[0], started, finished, a, slices.get(acc, {})) for acc, a in by_acc.items()}


def enabled_accounts(db: Session) -> dict[str, str]:
    return {i: n for i, n in db.query(Account.id, Account.name).filter(Account.enabled.is_(True))}


def scope_kind(account_ids: list[str], enabled: set[str]) -> str:
    """'full' when the scan covered every enabled account ([] means all of them), else 'targeted'."""
    return "full" if not account_ids or enabled <= set(account_ids) else "targeted"


def state_at(db: Session, at: datetime, accounts: set[str]) -> dict[str, Entry]:
    found: dict[str, Entry] = {}
    if not accounts:
        return found
    q = db.query(*_COLS).filter(ScanRun.status.in_(DONE), ScanRun.started_at <= at,
                                ScanRun.started_at >= at - timedelta(days=LOOKBACK_DAYS)) \
        .order_by(ScanRun.started_at.desc())
    for row in q.yield_per(50):
        for acc, e in entries(row).items():
            if acc in accounts and acc not in found:
                found[acc] = e
        if len(found) == len(accounts):
            break
    return found


def daily_states(db: Session, since: datetime, accounts: set[str]) -> dict[str, dict[str, Entry]]:
    """Fleet state at the end of every UTC day that holds at least one scan, from `since` on (carry-forward)."""
    state = dict(state_at(db, since, accounts))
    days: dict[str, dict[str, Entry]] = {}
    q = db.query(*_COLS).filter(ScanRun.status.in_(DONE), ScanRun.started_at > since).order_by(ScanRun.started_at.asc())
    for row in q:
        for acc, e in entries(row).items():
            if acc in accounts:
                state[acc] = e
        days[_aware(row[1]).date().isoformat()] = dict(state)
    return days


def aggregate(state: dict[str, Entry], resource_type: str | None = None) -> dict | None:
    """Totals of a fleet state (optionally one resource type). None when the state holds no resource."""
    total = compliant = iac = covered = 0
    score_sum = 0.0
    iac_known = True
    for e in state.values():
        if resource_type:
            vals = e.slices.get(resource_type)
            if not vals:
                continue
            t, c, ss = vals[0], vals[1], vals[2]
            parts = [vals]
        else:
            t, c = e.acc.get("total", 0), e.acc.get("compliant", 0)
            ss = e.acc.get("score", 0.0) * t
            parts = list(e.slices.values())
        if not t:
            continue
        covered += 1
        total, compliant, score_sum = total + t, compliant + c, score_sum + ss
        if not parts or any(len(v) < 5 for v in parts):
            iac_known = False
        else:
            iac += sum(v[3] for v in parts)
    if not total:
        return None
    return {"total": total, "compliant": compliant, "score": round(score_sum / total, 1),
            "compliance_rate": round(100 * compliant / total, 1),
            "iac_rate": round(100 * iac / total, 1) if iac_known else None, "covered": covered}


def freshness(db: Session, account_id: str | None = None, now: datetime | None = None) -> dict:
    """How recent the fleet state is: accounts covered, the oldest one, the late ones and the never-scanned ones."""
    now = now or datetime.now(timezone.utc)
    q = db.query(Account.id, Account.name, Account.last_scan_at).filter(Account.enabled.is_(True))
    if account_id:
        q = q.filter(Account.id == account_id)
    rows = q.all()
    limit = now - timedelta(hours=FLEET_STALE_HOURS)
    scanned = sorted(((_aware(at), i, n) for i, n, at in rows if at), key=lambda x: x[0])
    return {
        "accounts": len(rows), "covered": len(scanned), "stale_hours": FLEET_STALE_HOURS,
        "oldest": {"account_id": scanned[0][1], "name": scanned[0][2], "at": scanned[0][0].isoformat()} if scanned else None,
        "stale": [{"account_id": i, "name": n, "at": at.isoformat()} for at, i, n in scanned if at < limit],
        "never": sorted(({"account_id": i, "name": n} for i, n, at in rows if not at), key=lambda x: x["name"] or ""),
    }
