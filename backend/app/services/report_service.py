"""Dashboards, trends, regressions, attribution leaderboard, CSV exports."""
from __future__ import annotations

import csv
import io
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from ..models.account import Account
from ..models.agent import AgentRun
from ..models.inventory import Resource, ResourceEvent, ScanRun
from ..models.remediation import Proposal
from ..models.taxonomy import TagDimension
from . import fleet_state, waivers


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt) -> str | None:
    dt = _aware(dt)
    return dt.isoformat() if dt else None


PROGRESS_LITE_KEYS = ("v", "percent", "eta_s", "phase", "elapsed_s", "updated_at", "done", "total", "resources", "activity")


def progress_lite(s: ScanRun) -> dict:
    prog = json.loads(s.progress_json or "{}")
    return {k: prog[k] for k in PROGRESS_LITE_KEYS if k in prog}


def scan_to_dict(s: ScanRun, full: bool = False, enabled: dict[str, str] | None = None) -> dict:
    """`enabled` (id -> name of the enabled accounts) tells full scans from targeted ones."""
    ids = json.loads(s.account_ids_json or "[]")
    names = json.loads(s.by_account_json or "{}")
    return {
        "id": s.id, "trigger": s.trigger, "status": s.status, "triggered_by": s.triggered_by,
        "started_at": iso(s.started_at), "finished_at": iso(s.finished_at),
        "total": s.total, "compliant": s.compliant, "non_compliant": s.non_compliant, "score": s.score,
        "compliance_rate": round(100 * s.compliant / s.total, 1) if s.total else None,
        "regressions": s.regressions, "fixed": s.fixed, "discovered": s.discovered,
        "by_account": json.loads(s.by_account_json or "{}"), "by_service": json.loads(s.by_service_json or "{}"),
        "by_dimension": json.loads(s.by_dimension_json or "{}"), "errors": s.errors,
        "progress": json.loads(s.progress_json or "{}") if full else progress_lite(s),
        "taxonomy_version": s.taxonomy_version, "account_ids": ids,
        "scope_kind": fleet_state.scope_kind(ids, set(enabled)) if enabled is not None else ("targeted" if ids else "full"),
        "scope_accounts": [{"id": i, "name": (enabled or {}).get(i) or names.get(i, {}).get("name") or ""} for i in ids],
    }


def _scoped(q, account_id: str | None, resource_type: str | None):
    if account_id:
        q = q.filter(Resource.account_id == account_id)
    if resource_type:
        q = q.filter(Resource.resource_type == resource_type)
    return q


def live_kpis(db: Session, account_id: str | None = None, resource_type: str | None = None) -> dict:
    """KPIs from the current inventory (always up to date, even after remediation)."""
    live = _scoped(db.query(Resource).filter(Resource.deleted_at.is_(None)), account_id, resource_type)
    base = live.filter(Resource.waived.is_(False))
    total = base.with_entities(func.count(Resource.id)).scalar()
    compliant = base.filter(Resource.compliant.is_(True)).with_entities(func.count(Resource.id)).scalar()
    avg = base.with_entities(func.avg(Resource.score)).scalar()
    waived = live.filter(Resource.waived.is_(True)).with_entities(func.count(Resource.id)).scalar()
    # Automatic waivers hide failed writes, not accepted exceptions: the same KPIs with them counted show the real gap.
    auto = live.filter(Resource.waived.is_(True), waivers.auto_clause())
    auto_total, auto_compliant, auto_sum = auto.with_entities(
        func.count(Resource.id), func.sum(case((Resource.compliant.is_(True), 1), else_=0)), func.sum(Resource.score)).one()
    total_with, compliant_with = total + auto_total, compliant + (auto_compliant or 0)
    sum_with = (float(avg) * total if avg is not None else 0.0) + float(auto_sum or 0)
    return {
        "total": total, "compliant": compliant, "non_compliant": total - compliant,
        "compliance_rate": round(100 * compliant / total, 1) if total else None,
        "score": round(float(avg), 1) if avg is not None else None, "waived": waived,
        "auto_waived": auto_total,
        "compliance_rate_with_auto": round(100 * compliant_with / total_with, 1) if total_with else None,
        "score_with_auto": round(sum_with / total_with, 1) if total_with else None,
    }


def overview(db: Session, account_id: str | None = None, resource_type: str | None = None) -> dict:
    since = utcnow() - timedelta(days=7)
    last = db.query(ScanRun).filter(ScanRun.status != "running").order_by(ScanRun.started_at.desc()).first()
    running = db.query(ScanRun).filter(ScanRun.status == "running").order_by(ScanRun.started_at.desc()).first()

    top_violations: Counter = Counter()
    by_account: dict[str, dict] = defaultdict(lambda: {"total": 0, "compliant": 0})
    by_service: dict[str, dict] = defaultdict(lambda: {"total": 0, "compliant": 0})
    type_facet: Counter = Counter()
    account_facet: Counter = Counter()
    iac: dict[str, dict] = {s: {"total": 0, "compliant": 0} for s in ("iac", "manual", "unknown")}
    iac_tools: Counter = Counter()
    tolerated = 0
    inactive = {k for (k,) in db.query(TagDimension.key).filter(TagDimension.is_active.is_(False))}
    rows = db.query(Resource.account_id, Resource.service, Resource.resource_type, Resource.compliant, Resource.violation_keys,
                    Resource.managed_by, Resource.iac_tool, Resource.warnings_json != "[]") \
        .filter(Resource.deleted_at.is_(None), Resource.waived.is_(False)).all()
    for acc, service, rtype, compliant, vkeys, managed_by, tool, warned in rows:
        # Each facet ignores its own filter so the other choices stay visible.
        if not account_id or acc == account_id:
            type_facet[rtype] += 1
        if not resource_type or rtype == resource_type:
            account_facet[acc] += 1
            # The account list ignores the account filter too, so the card keeps every account.
            by_account[acc]["total"] += 1
            by_account[acc]["compliant"] += int(bool(compliant))
        if (account_id and acc != account_id) or (resource_type and rtype != resource_type):
            continue
        by_service[service]["total"] += 1
        bucket = iac[managed_by if managed_by in ("iac", "manual") else "unknown"]
        bucket["total"] += 1
        if tool:
            iac_tools[tool] += 1
        if compliant:
            by_service[service]["compliant"] += 1
            bucket["compliant"] += 1
            tolerated += int(bool(warned))
        for k in (vkeys or "").split(","):
            if k and k not in inactive:
                top_violations[k] += 1
    accounts = db.query(Account.id, Account.name, Account.aws_account_id, Account.enabled).all()
    names = {a.id: a.name for a in accounts}
    aws_ids = {a.id: a.aws_account_id for a in accounts}
    enabled = {a.id: a.name for a in accounts if a.enabled}

    def events(*kinds):
        q = db.query(ResourceEvent).filter(ResourceEvent.kind.in_(kinds), ResourceEvent.at >= since)
        if account_id or resource_type:
            q = _scoped(q.join(Resource, Resource.id == ResourceEvent.resource_id), account_id, resource_type)
        return q.count()

    def proposals(*conds):
        q = db.query(Proposal).filter(*conds)
        if account_id or resource_type:
            q = _scoped(q.join(Resource, Resource.id == Proposal.resource_id), account_id, resource_type)
        return q.count()

    return {
        "kpis": live_kpis(db, account_id, resource_type),
        "filters": {"account_id": account_id or None, "resource_type": resource_type or None},
        "facets": {
            "accounts": [{"value": a, "label": names.get(a, a), "count": c} for a, c in account_facet.most_common() if a],
            "resource_types": [{"value": t, "count": c} for t, c in type_facet.most_common(300) if t],
        },
        "last_scan": scan_to_dict(last, enabled=enabled) if last else None,
        "running_scan": scan_to_dict(running, enabled=enabled) if running else None,
        "fleet": fleet_state.freshness(db, account_id),
        "regressions_7d": events("regression"),
        "fixed_7d": events("fixed", "remediated"),
        "pending_proposals": proposals(Proposal.status == "pending"),
        "approved_proposals": proposals(Proposal.status == "approved"),
        "applied_7d": proposals(Proposal.status == "applied", Proposal.applied_at >= since),
        "accounts": len(names),
        "tolerated": tolerated,
        "iac": {
            **{s: {**v, "rate": round(100 * v["compliant"] / v["total"], 1) if v["total"] else None} for s, v in iac.items()},
            "tools": [{"tool": t, "count": c} for t, c in iac_tools.most_common(8)],
        },
        "top_violations": [{"key": k, "count": c} for k, c in top_violations.most_common(8)],
        "by_account": sorted(
            [{"account_id": k, "name": names.get(k, "?"), "aws_account_id": aws_ids.get(k), **v,
              "rate": round(100 * v["compliant"] / v["total"], 1) if v["total"] else None} for k, v in by_account.items()],
            key=lambda x: (x["rate"] if x["rate"] is not None else 101),
        ),
        "by_service": sorted(
            [{"service": k, **v, "rate": round(100 * v["compliant"] / v["total"], 1) if v["total"] else None}
             for k, v in by_service.items()],
            key=lambda x: -x["total"],
        )[:12],
        "recent_agent_runs": [
            {"id": r.id, "agent_id": r.agent_id, "status": r.status, "summary": r.summary, "started_at": iso(r.started_at)}
            for r in db.query(AgentRun).order_by(AgentRun.started_at.desc()).limit(5)
        ],
    }


def _iac_share(s: ScanRun, account_id: str | None, resource_type: str | None) -> float | None:
    total = iac = 0
    for key, vals in json.loads(s.by_slice_json or "{}").items():
        if len(vals) < 5:
            return None
        acc, _, rtype = key.partition("|")
        if (account_id and acc != account_id) or (resource_type and rtype != resource_type):
            continue
        total += vals[0]
        iac += vals[3]
    return round(100 * iac / total, 1) if total else None


def _scan_point(s: ScanRun, account_id: str | None, resource_type: str | None) -> tuple[int, int, float] | None:
    """(total, compliant, score) of a scan for the given scope, None when the scan holds no data for it."""
    if resource_type:
        total = compliant = 0
        score_sum = 0.0
        for key, (t, c, ss, *_) in json.loads(s.by_slice_json or "{}").items():
            acc, _, rtype = key.partition("|")
            if rtype == resource_type and (not account_id or acc == account_id):
                total, compliant, score_sum = total + t, compliant + c, score_sum + ss
        return (total, compliant, round(score_sum / total, 1)) if total else None
    if account_id:
        a = json.loads(s.by_account_json or "{}").get(account_id)
        return (a["total"], a["compliant"], a.get("score", 0.0)) if a and a.get("total") else None
    return s.total, s.compliant, s.score


def _daily_events(db: Session, since: datetime, account_id: str | None, resource_type: str | None) -> dict[str, dict]:
    """Distinct resources per day: regressions, fixed by their owners (scan saw new tags), remediated by Tagrail."""
    q = db.query(func.date(ResourceEvent.at), ResourceEvent.kind, func.count(func.distinct(ResourceEvent.resource_id))) \
        .filter(ResourceEvent.at >= since, ResourceEvent.kind.in_(("regression", "fixed", "remediated")))
    if account_id or resource_type:
        q = _scoped(q.join(Resource, Resource.id == ResourceEvent.resource_id), account_id, resource_type)
    out: dict[str, dict] = defaultdict(lambda: {"regressions": 0, "fixed": 0, "remediated": 0})
    names = {"regression": "regressions", "fixed": "fixed", "remediated": "remediated"}
    for day, kind, n in q.group_by(func.date(ResourceEvent.at), ResourceEvent.kind):
        out[str(day)][names[kind]] = int(n)
    return out


def _fleet_trend(db: Session, since: datetime, resource_type: str | None) -> dict[str, dict]:
    """Whole-fleet series: each day is the consolidated state (last scan of every account), so a targeted scan
    only moves its own account."""
    accounts = fleet_state.enabled_accounts(db)
    out: dict[str, dict] = {}
    for day, state in fleet_state.daily_states(db, since, set(accounts)).items():
        agg = fleet_state.aggregate(state, resource_type)
        if agg is None:
            continue
        out[day] = {"score": agg["score"], "total": agg["total"], "compliant": agg["compliant"],
                    "compliance_rate": agg["compliance_rate"], "iac_rate": agg["iac_rate"],
                    "coverage": {"covered": len(state), "accounts": len(accounts)}}
    return out


def trends(db: Session, days: int = 30, account_id: str | None = None, resource_type: str | None = None) -> list[dict]:
    since = utcnow() - timedelta(days=days)
    by_day: dict[str, dict] = {}
    if account_id:
        scans = db.query(ScanRun).filter(ScanRun.started_at >= since, ScanRun.status.in_(("success", "partial"))) \
            .order_by(ScanRun.started_at.asc()).all()
        for s in scans:
            point = _scan_point(s, account_id, resource_type)
            if point is None:
                continue
            total, compliant, score = point
            by_day[_aware(s.started_at).date().isoformat()] = {
                "score": score, "total": total, "compliant": compliant,
                "compliance_rate": round(100 * compliant / total, 1) if total else None,
                "iac_rate": _iac_share(s, account_id, resource_type),
            }
    else:
        by_day = _fleet_trend(db, since, resource_type)
    # Corrections and regressions come from the event log, so remediations applied between scans count too.
    empty = {"score": None, "total": None, "compliant": None, "compliance_rate": None, "iac_rate": None}
    for day, counts in _daily_events(db, since, account_id, resource_type).items():
        by_day[day] = {**by_day.get(day, empty), **counts}
    return [{"date": d, "regressions": 0, "fixed": 0, "remediated": 0, **p} for d, p in sorted(by_day.items())]


def _pct(part: float, total: float) -> float | None:
    return round(100 * part / total, 1) if total else None


def _delta_ref(points: list[tuple[str, dict]]) -> tuple[str, dict] | None:
    """Reference point of the Δ: the last one at least 7 days before the latest, else the oldest one 3+ days before."""
    last_day = datetime.fromisoformat(points[-1][0]).date()
    older = [(d, p) for d, p in points if (last_day - datetime.fromisoformat(d).date()).days >= 3]
    week = [(d, p) for d, p in older if (last_day - datetime.fromisoformat(d).date()).days >= 7]
    return week[-1] if week else (older[0] if older else None)


def account_trends(db: Session, days: int = 30, resource_type: str | None = None) -> dict:
    """One series per account (rate, score, IaC share) in a single pass over the scans, with the Δ over 7 days.

    Per day, the last success|partial scan that holds the account wins; a day where the account is missing is null."""
    since = utcnow() - timedelta(days=days)
    scans = db.query(ScanRun.started_at, ScanRun.by_account_json, ScanRun.by_slice_json) \
        .filter(ScanRun.started_at >= since, ScanRun.status.in_(("success", "partial"))) \
        .order_by(ScanRun.started_at.asc())
    dates: set[str] = set()
    series: dict[str, dict[str, dict]] = defaultdict(dict)  # account → day → point
    scan_names: dict[str, str] = {}
    for started_at, acc_json, slice_json in scans:
        day = _aware(started_at).date().isoformat()
        dates.add(day)
        # [total, compliant, score_sum, iac, slice format complete]
        sums: dict[str, list] = defaultdict(lambda: [0, 0, 0.0, 0, True])
        for key, vals in json.loads(slice_json or "{}").items():
            acc, _, rtype = key.partition("|")
            if resource_type and rtype != resource_type:
                continue
            s = sums[acc]
            s[0] += vals[0]
            s[1] += vals[1]
            s[2] += vals[2]
            if len(vals) < 5:
                s[4] = False
            else:
                s[3] += vals[3]
        if resource_type:
            points = {acc: (t, c, round(ss / t, 1)) for acc, (t, c, ss, _, _) in sums.items() if t}
        else:
            points = {}
            for acc, a in json.loads(acc_json or "{}").items():
                if a.get("total"):
                    points[acc] = (a["total"], a["compliant"], a.get("score", 0.0))
                    scan_names.setdefault(acc, a.get("name") or "")
        for acc, (total, compliant, score) in points.items():
            s = sums.get(acc)
            iac = _pct(s[3], s[0]) if s and s[4] else None
            series[acc][day] = {"total": total, "compliant": compliant, "rate": _pct(compliant, total), "score": score, "iac": iac}

    ordered = sorted(dates)
    accounts = {a.id: a for a in db.query(Account.id, Account.name, Account.aws_account_id)}
    out = []
    for acc in set(accounts) | set(series):
        by_day = series.get(acc, {})
        pts = sorted(by_day.items())
        last = {"date": pts[-1][0], **pts[-1][1]} if pts else None
        ref = _delta_ref(pts) if pts else None
        delta = None
        if ref:
            delta = {m: (round(last[m] - ref[1][m], 1) if last[m] is not None and ref[1][m] is not None else None)
                     for m in ("rate", "score", "iac")} | {"vs": ref[0]}
        a = accounts.get(acc)
        out.append({
            "account_id": acc, "name": a.name if a else scan_names.get(acc, "?"), "aws_account_id": a.aws_account_id if a else None,
            **{m: [by_day[d][m] if d in by_day else None for d in ordered] for m in ("rate", "score", "iac")},
            "last": last, "delta_7d": delta,
        })
    out.sort(key=lambda x: (x["last"]["rate"] if x["last"] and x["last"]["rate"] is not None else 101, x["name"]))
    return {"dates": ordered, "accounts": out}


BREAKDOWNS = ("type", "service", "account", "tag", "iac")


def _rows(items: dict[str, dict], label=lambda k: k, limit: int = 40) -> list[dict]:
    out = [{"key": k, "label": label(k), "total": v["total"], "compliant": v["compliant"],
            "non_compliant": v["total"] - v["compliant"],
            "rate": round(100 * v["compliant"] / v["total"], 1) if v["total"] else None} for k, v in items.items()]
    return sorted(out, key=lambda x: (-x["non_compliant"], -x["total"]))[:limit]


def breakdown(db: Session, by: str, account_id: str | None = None, resource_type: str | None = None,
              violated_key: str | None = None, date: str | None = None) -> dict:
    """Drill-down of compliance by resource type / service / account / tag / IaC, live or for one scan day."""
    if date:
        return _scan_breakdown(db, by, date, account_id, resource_type)
    names = {a.id: a.name for a in db.query(Account.id, Account.name)}
    q = _scoped(db.query(Resource.resource_type, Resource.service, Resource.account_id, Resource.managed_by,
                         Resource.compliant, Resource.violation_keys)
                .filter(Resource.deleted_at.is_(None), Resource.waived.is_(False)), account_id, resource_type)
    if violated_key:
        q = q.filter(Resource.violation_keys.like(f"%,{violated_key.replace('%', '')},%"))
    inactive = {k for (k,) in db.query(TagDimension.key).filter(TagDimension.is_active.is_(False))}
    groups: dict[str, dict] = defaultdict(lambda: {"total": 0, "compliant": 0})
    total = 0
    for rtype, service, acc, managed_by, compliant, vkeys in q:
        total += 1
        if by == "tag":
            for k in (vkeys or "").split(","):
                if k and k not in inactive:
                    groups[k]["total"] += 1
            continue
        key = {"type": rtype, "service": service, "account": acc, "iac": managed_by or "unknown"}[by]
        groups[key]["total"] += 1
        groups[key]["compliant"] += int(bool(compliant))
    if by == "tag":
        items = sorted(({"key": k, "label": k, "count": v["total"], "share": round(100 * v["total"] / total, 1) if total else None}
                        for k, v in groups.items()), key=lambda x: -x["count"])
        return {"by": by, "date": None, "total": total, "available": True, "items": items}
    return {"by": by, "date": None, "total": total, "available": True,
            "items": _rows(groups, (lambda k: names.get(k, k)) if by == "account" else (lambda k: k))}


def _scan_breakdown(db: Session, by: str, date: str, account_id: str | None, resource_type: str | None) -> dict:
    try:
        day = datetime.fromisoformat(date).replace(tzinfo=timezone.utc)
    except ValueError:
        return {"by": by, "date": date, "available": False, "items": [], "total": 0}
    scan = db.query(ScanRun).filter(ScanRun.started_at >= day, ScanRun.started_at < day + timedelta(days=1),
                                    ScanRun.status.in_(("success", "partial"))) \
        .order_by(ScanRun.started_at.desc()).first()
    base = {"by": by, "date": date, "scan_id": scan.id if scan else None}
    if scan is None:
        return base | {"available": False, "items": [], "total": 0}
    if by == "tag":
        # Snapshot counts are global violations (not scoped by account / type).
        dims = json.loads(scan.by_dimension_json or "{}")
        items = sorted(({"key": k, "label": k, "count": v.get("missing", 0) + v.get("invalid", 0),
                         "missing": v.get("missing", 0), "invalid": v.get("invalid", 0)} for k, v in dims.items()),
                       key=lambda x: -x["count"])
        return base | {"available": bool(items), "items": items, "total": scan.total, "scoped": False}
    slices = json.loads(scan.by_slice_json or "{}")
    if by == "account" and not slices:
        accs = json.loads(scan.by_account_json or "{}")
        groups = {k: {"total": v["total"], "compliant": v["compliant"]} for k, v in accs.items()
                  if not account_id or k == account_id}
        names = {k: v.get("name", k) for k, v in accs.items()}
        return base | {"available": bool(groups), "items": _rows(groups, lambda k: names.get(k, k)), "total": scan.total}
    if by not in ("type", "account", "service") or not slices:
        return base | {"available": False, "items": [], "total": scan.total}
    names = {a.id: a.name for a in db.query(Account.id, Account.name)}
    groups: dict[str, dict] = defaultdict(lambda: {"total": 0, "compliant": 0})
    total = 0
    for key, (t, c, *_rest) in slices.items():
        acc, _, rtype = key.partition("|")
        if (account_id and acc != account_id) or (resource_type and rtype != resource_type):
            continue
        g = {"type": rtype, "account": acc, "service": rtype.split(":", 1)[0]}[by]
        groups[g]["total"] += t
        groups[g]["compliant"] += c
        total += t
    return base | {"available": bool(groups), "total": total,
                   "items": _rows(groups, (lambda k: names.get(k, k)) if by == "account" else (lambda k: k))}


def event_to_dict(e: ResourceEvent, res: Resource | None = None) -> dict:
    out = {
        "id": e.id, "kind": e.kind, "at": iso(e.at), "actor": e.actor, "actor_source": e.actor_source,
        "tool": e.tool, "detail": e.detail, "scan_id": e.scan_id,
        "before": json.loads(e.before_tags_json) if e.before_tags_json else None,
        "after": json.loads(e.after_tags_json) if e.after_tags_json else None,
    }
    if e.kind == "regression":
        out |= {"closed_at": iso(e.closed_at), "close_cause": e.close_cause, "closed_by_event_id": e.closed_by_event_id,
                "reopened_count": e.reopened_count or 0}
    if res is not None:
        out["resource"] = {"id": res.id, "arn": res.arn, "name": res.name, "resource_type": res.resource_type,
                           "account_id": res.account_id, "region": res.region, "compliant": res.compliant}
    return out


def regressions(db: Session, days: int = 30, limit: int = 200, actor: str | None = None,
                account_id: str | None = None, resource_type: str | None = None) -> list[dict]:
    since = utcnow() - timedelta(days=days)
    q = db.query(ResourceEvent, Resource).join(Resource, Resource.id == ResourceEvent.resource_id) \
        .filter(ResourceEvent.kind == "regression", ResourceEvent.at >= since)
    q = _scoped(q, account_id, resource_type)
    if actor:
        q = q.filter(ResourceEvent.actor == actor)
    return [event_to_dict(e, r) for e, r in q.order_by(ResourceEvent.at.desc()).limit(limit)]


def attribution_board(db: Session, days: int = 30) -> dict:
    since = utcnow() - timedelta(days=days)
    rows = db.query(ResourceEvent.actor, ResourceEvent.tool, func.count(ResourceEvent.id)) \
        .filter(ResourceEvent.kind == "regression", ResourceEvent.at >= since) \
        .group_by(ResourceEvent.actor, ResourceEvent.tool).all()
    actors: dict[str, dict] = {}
    tools: Counter = Counter()
    for actor, tool, count in rows:
        name = actor or "unattributed"
        a = actors.setdefault(name, {"actor": name, "count": 0, "tools": {}})
        a["count"] += count
        a["tools"][tool or "unknown"] = a["tools"].get(tool or "unknown", 0) + count
        tools[tool or "unknown"] += count
    # Mean time to remediate: opening → closing of the regressions corrected (fixed / remediated) in the window.
    closed = db.query(ResourceEvent.at, ResourceEvent.closed_at) \
        .filter(ResourceEvent.kind == "regression", ResourceEvent.closed_at >= since,
                ResourceEvent.close_cause.in_(("fixed", "remediated"))).all()
    durations = [(_aware(c) - _aware(a)).total_seconds() / 3600 for a, c in closed]
    open_count = db.query(func.count(ResourceEvent.id)) \
        .filter(ResourceEvent.kind == "regression", ResourceEvent.closed_at.is_(None)).scalar()
    return {
        "actors": sorted(actors.values(), key=lambda x: -x["count"])[:25],
        "tools": [{"tool": t, "count": c} for t, c in tools.most_common()],
        "mttr_hours": round(sum(durations) / len(durations), 1) if durations else None,
        "open_regressions": open_count,
    }


_CSV_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s.startswith(_CSV_DANGEROUS) else s


def resources_csv(rows: list[Resource], account_names: dict[str, str], tag_keys: list[str]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["arn", "account", "region", "type", "name", "compliant", "score", "violations", "warnings",
                "managed_by", "iac_tool", *tag_keys])
    for r in rows:
        tags = r.tags
        w.writerow([csv_cell(x) for x in (
            r.arn, account_names.get(r.account_id, ""), r.region, r.resource_type, r.name,
            "yes" if r.compliant else "no", r.score, "; ".join(v.get("message", "") for v in r.violations),
            "; ".join(v.get("message", "") for v in r.warnings), r.managed_by or "unknown", r.iac_tool or "",
            *[tags.get(k, "") for k in tag_keys],
        )])
    return buf.getvalue()
