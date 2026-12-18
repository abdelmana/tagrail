"""Inventory explorer, resource timeline, CloudTrail attribution, waivers and scans."""
from __future__ import annotations

import json
import statistics
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..core.rbac import require_permission
from ..database import get_db
from ..models.account import Account
from ..models.inventory import Resource, ResourceEvent, ScanRun
from ..models.remediation import Proposal
from ..models.taxonomy import TagDimension
from ..models.user import User
from ..services import (attribution, audit, fleet_state, regression_lifecycle, regression_report, report_service,
                        resource_state, scan_compare, scan_progress, scanner, tagger, waivers)
from ..services.aws_service import get_cached_session
from ..services.settings_service import get_platform_settings
from ..services.remediation_service import reevaluate_resource
from ..services.report_service import iso
from ._common import client_ip, get_or_404, rate_limited

router = APIRouter(prefix="/api/inventory", tags=["Inventory"])
scans_router = APIRouter(prefix="/api/scans", tags=["Scans"])

SORTS = {
    "score": Resource.score.asc(),
    "-score": Resource.score.desc(),
    "name": Resource.name.asc(),
    "type": Resource.resource_type.asc(),
    "changed": Resource.status_changed_at.desc(),
    "seen": Resource.last_seen_at.desc(),
}


def resource_to_dict(r: Resource, account_names: dict[str, str] | None = None) -> dict:
    return {
        "id": r.id, "arn": r.arn, "account_id": r.account_id,
        "account_name": (account_names or {}).get(r.account_id),
        "aws_account_id": r.aws_account_id, "region": r.region, "service": r.service,
        "resource_type": r.resource_type, "resource_id": r.resource_id, "name": r.name,
        "tags": r.tags, "compliant": r.compliant, "score": r.score, "violations": r.violations, "warnings": r.warnings,
        "managed_by": r.managed_by, "iac_tool": r.iac_tool, "iac_source": r.iac_source,
        "first_seen_at": iso(r.first_seen_at), "last_seen_at": iso(r.last_seen_at),
        "status_changed_at": iso(r.status_changed_at), "deleted_at": iso(r.deleted_at), "gone_reason": r.gone_reason,
        "waived": r.waived, "waiver_reason": r.waiver_reason, "waiver_until": iso(r.waiver_until),
        "waiver_by": r.waiver_by, "waiver_origin": waivers.origin(r) if r.waived else None,
        "waiver_cause": waivers.cause(r) if r.waived else None, "last_actor": r.last_actor, "last_actor_tool": r.last_actor_tool,
    }


def proposal_to_dict(p: Proposal) -> dict:
    return {
        "id": p.id, "resource_id": p.resource_id, "arn": p.arn, "source": p.source, "status": p.status,
        "changes": p.changes, "confidence": p.confidence, "rationale": p.rationale,
        "created_at": iso(p.created_at), "created_by": p.created_by, "decided_by": p.decided_by,
        "decided_at": iso(p.decided_at), "applied_by": p.applied_by, "applied_at": iso(p.applied_at),
        "error": p.error, "agent_run_id": p.agent_run_id, "job_id": p.job_id, "meta": p.meta,
    }


def account_names(db: Session) -> dict[str, str]:
    return {a.id: a.name for a in db.query(Account.id, Account.name)}


def _values(v) -> list[str]:
    """A filter param given as one value or several (repeated query params)."""
    if v is None:
        return []
    return [x for x in ([v] if isinstance(v, str) else v) if x]


def filter_resources(
    db: Session, search: str, account_id, region, service, resource_type,
    compliant: Optional[bool], violated_key, waived: Optional[bool], include_deleted: bool, managed_by="",
):
    q = db.query(Resource)
    if not include_deleted:
        q = q.filter(Resource.deleted_at.is_(None))
    if search:
        like = f"%{search}%"
        q = q.filter(Resource.arn.ilike(like) | Resource.name.ilike(like) | Resource.tags_json.ilike(like))
    for col, v in ((Resource.account_id, account_id), (Resource.region, region), (Resource.service, service),
                   (Resource.resource_type, resource_type)):
        if vals := _values(v):
            q = q.filter(col.in_(vals))
    if compliant is not None:
        q = q.filter(Resource.compliant.is_(compliant))
    if keys := _values(violated_key):
        q = q.filter(or_(*[Resource.violation_keys.like(f"%,{k.replace('%', '')},%") for k in keys]))
    if waived is not None:
        q = q.filter(Resource.waived.is_(waived))
    if managed := _values(managed_by):
        known = [m for m in managed if m != "unknown"]
        conds = ([Resource.managed_by.in_(known)] if known else []) + \
            ([Resource.managed_by.is_(None)] if "unknown" in managed else [])
        q = q.filter(or_(*conds))
    return q


ManagedBy = Literal["iac", "manual", "unknown"]


@router.get("/resources", dependencies=[Depends(require_permission("inventory:read"))])
def list_resources(
    search: str = Query("", max_length=256),
    account_id: list[str] = Query([]), region: list[str] = Query([]), service: list[str] = Query([]),
    resource_type: list[str] = Query([]),
    compliant: Optional[bool] = None, violated_key: list[str] = Query([]),
    waived: Optional[bool] = None, include_deleted: bool = False,
    managed_by: list[ManagedBy] = Query([]),
    sort: Literal["score", "-score", "name", "type", "changed", "seen"] = "score",
    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
):
    q = filter_resources(db, search, account_id, region, service, resource_type, compliant, violated_key, waived,
                         include_deleted, managed_by)
    total = q.with_entities(func.count(Resource.id)).scalar()
    rows = q.order_by(SORTS[sort], Resource.id).offset(offset).limit(limit).all()
    names = account_names(db)
    return {"total": total, "items": [resource_to_dict(r, names) for r in rows]}


@router.get("/facets", dependencies=[Depends(require_permission("inventory:read"))])
def facets(
    search: str = Query("", max_length=256),
    account_id: list[str] = Query([]), region: list[str] = Query([]), service: list[str] = Query([]),
    resource_type: list[str] = Query([]), compliant: Optional[bool] = None, violated_key: list[str] = Query([]),
    waived: Optional[bool] = None, managed_by: list[ManagedBy] = Query([]),
    db: Session = Depends(get_db),
):
    """Counts per filter value. Each facet applies every other active filter but its own (counts stay selectable)."""
    active = {"account_id": account_id, "region": region, "service": service, "resource_type": resource_type,
              "violated_key": violated_key, "managed_by": managed_by}

    def base(skip: str):
        f = {k: ([] if k == skip else v) for k, v in active.items()}
        return filter_resources(db, search, f["account_id"], f["region"], f["service"], f["resource_type"], compliant,
                                f["violated_key"], waived, False, f["managed_by"])

    def group(col, skip: str):
        q = base(skip)
        return [{"value": v, "count": c} for v, c in
                q.with_entities(col, func.count(Resource.id)).group_by(col).order_by(func.count(Resource.id).desc()) if v]

    names = account_names(db)
    dims = [d.key for d in db.query(TagDimension).filter(TagDimension.is_active.is_(True))
            .order_by(TagDimension.sort_order, TagDimension.key)]
    vk = base("violated_key")
    return {
        "accounts": [{"value": a["value"], "label": names.get(a["value"], a["value"]), "count": a["count"]}
                     for a in group(Resource.account_id, "account_id")],
        "regions": group(Resource.region, "region"),
        "services": group(Resource.service, "service"),
        "resource_types": group(Resource.resource_type, "resource_type")[:300],
        "managed_by": [{"value": v or "unknown", "count": c} for v, c in
                       base("managed_by").with_entities(Resource.managed_by, func.count(Resource.id)).group_by(Resource.managed_by)],
        "dimensions": dims,
        "violated_keys": [{"value": k, "count": vk.filter(Resource.violation_keys.like(f"%,{k.replace('%', '')},%")).count()}
                          for k in dims],
    }


@router.get("/resources/{resource_id}", dependencies=[Depends(require_permission("inventory:read"))])
def get_resource(resource_id: str, db: Session = Depends(get_db)):
    r = get_or_404(db, Resource, resource_id, "Resource")
    events = db.query(ResourceEvent).filter(ResourceEvent.resource_id == r.id).order_by(ResourceEvent.at.desc()).limit(100)
    proposals = db.query(Proposal).filter(Proposal.resource_id == r.id).order_by(Proposal.created_at.desc()).limit(20)
    return {
        "resource": resource_to_dict(r, account_names(db)),
        "events": [report_service.event_to_dict(e) for e in events],
        "proposals": [proposal_to_dict(p) for p in proposals],
    }


def _account_for(db: Session, r: Resource) -> Account:
    account = db.get(Account, r.account_id) if r.account_id else None
    if account is None:
        raise HTTPException(status_code=409, detail="The AWS account of this resource is no longer configured.")
    return account


@router.post("/resources/{resource_id}/attribution", dependencies=[Depends(require_permission("inventory:scan"))])
def live_attribution(resource_id: str, db: Session = Depends(get_db)):
    """On-demand CloudTrail lookup: who created / last re-tagged this resource."""
    r = get_or_404(db, Resource, resource_id, "Resource")
    account = _account_for(db, r)
    try:
        session = get_cached_session(account)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"AWS session error: {e}")
    return attribution.lookup(session, account, r.region, r.arn, r.resource_id)


@router.post("/resources/{resource_id}/refresh")
def refresh_resource(resource_id: str, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_permission("inventory:scan"))):
    """Re-read the live tags of one resource and re-evaluate it."""
    r = get_or_404(db, Resource, resource_id, "Resource")
    account = _account_for(db, r)
    try:
        tags = tagger.get_current_tags(get_cached_session(account), account, r.region, r.arn)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"AWS error: {e}")
    before = r.tags
    was_compliant = r.compliant
    state = resource_state.of(r)
    reevaluate_resource(db, r, tags)
    now = datetime.now(timezone.utc)
    if before != tags and not was_compliant and r.compliant:
        # Corrected outside Tagrail and seen now rather than at the next scan: same event as the scanner's.
        fixed = ResourceEvent(id=str(uuid.uuid4()), resource_id=r.id, kind="fixed", at=now,
                              before_tags_json=json.dumps(before), after_tags_json=json.dumps(tags),
                              detail_json=json.dumps({"reason": "manual_refresh", "refreshed_by": user.email}))
        db.add(resource_state.stamp(fixed, state, resource_state.of(r)))
        regression_lifecycle.close(db, r.id, "fixed", now, fixed)
    elif before != tags:
        db.add(resource_state.stamp(ResourceEvent(
            resource_id=r.id, kind="tags_changed", at=now, before_tags_json=json.dumps(before),
            after_tags_json=json.dumps(tags), actor=user.email, actor_source="tagrail",
            detail_json=json.dumps({"reason": "manual_refresh"})), state, resource_state.of(r)))
    elif was_compliant != r.compliant:
        # Same tags, the taxonomy changed since the last evaluation.
        rescored = ResourceEvent(id=str(uuid.uuid4()), resource_id=r.id, kind="rescored", at=now,
                                 before_tags_json=json.dumps(before), after_tags_json=json.dumps(tags),
                                 detail_json=json.dumps({"reason": "manual_refresh"}))
        db.add(resource_state.stamp(rescored, state, resource_state.of(r)))
        if r.compliant:
            regression_lifecycle.close(db, r.id, "rescored", now, rescored)
    r.last_seen_at = now
    db.commit()
    return resource_to_dict(r, account_names(db))


class WaiverIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
    until: Optional[datetime] = None


@router.post("/resources/{resource_id}/waive")
def waive(resource_id: str, body: WaiverIn, request: Request, db: Session = Depends(get_db),
          user: User = Depends(require_permission("inventory:waive"))):
    r = get_or_404(db, Resource, resource_id, "Resource")
    waivers.waive(r, body.reason, user.email, body.until, db=db)
    db.query(Proposal).filter(Proposal.resource_id == r.id, Proposal.status.in_(("pending", "approved"))) \
        .update({"status": "superseded"}, synchronize_session=False)
    db.commit()
    audit.record(db, user, "inventory.waive", "resource", r.id,
                 {"arn": r.arn, "reason": body.reason, "until": body.until}, client_ip(request))
    return resource_to_dict(r, account_names(db))


@router.delete("/resources/{resource_id}/waive")
def unwaive(resource_id: str, request: Request, db: Session = Depends(get_db),
            user: User = Depends(require_permission("inventory:waive"))):
    r = get_or_404(db, Resource, resource_id, "Resource")
    waivers.clear(r, db, user.email)
    db.commit()
    audit.record(db, user, "inventory.unwaive", "resource", r.id, {"arn": r.arn}, client_ip(request))
    return resource_to_dict(r, account_names(db))


@router.get("/waivers", dependencies=[Depends(require_permission("inventory:read"))])
def waivers_summary(account_id: str = "", db: Session = Depends(get_db)):
    """Exempted resources grouped by resource type, with their (normalised) reasons and who exempted them."""
    out = waivers.summary(db, account_id)
    names = account_names(db)
    out["accounts"] = [a | {"name": names.get(a["account_id"], a["account_id"])} for a in out["accounts"]]
    return out


@router.get("/waivers/resources", dependencies=[Depends(require_permission("inventory:read"))])
def waivers_resources(resource_type: str = Query(..., max_length=128), account_id: str = "",
                      reason: str = Query("", max_length=300), offset: int = Query(0, ge=0),
                      limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)):
    total, rows = waivers.resources(db, resource_type, account_id, reason, offset, limit)
    names = account_names(db)
    return {"total": total, "items": [resource_to_dict(r, names) | {"reason_key": waivers.reason_key(r.waiver_reason)}
                                      for r in rows]}


class LiftScopeIn(BaseModel):
    cause: str = Field(min_length=2, max_length=32, pattern=r"^[A-Za-z]+$")
    account_id: str = Field("", max_length=36)
    resource_type: str = Field("", max_length=128)


class LiftIn(LiftScopeIn):
    expected: int = Field(ge=1, le=1_000_000)
    regenerate: bool = True


@router.post("/waivers/lift-preview")
def waivers_lift_preview(body: LiftScopeIn, db: Session = Depends(get_db),
                         user: User = Depends(require_permission("inventory:read"))):
    limit = waivers.LIFT_PREVIEWS_PER_MINUTE
    if rate_limited(f"waivers-lift-preview|{user.id}", limit):
        raise HTTPException(status_code=429, detail=f"At most {limit} previews per minute: try again shortly.")
    out = waivers.lift_preview(db, body.cause, body.account_id, body.resource_type)
    names = account_names(db)
    out["accounts"] = [a | {"name": names.get(a["account_id"], a["account_id"])} for a in out["accounts"]]
    return out


@router.post("/waivers/lift")
def waivers_lift(body: LiftIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("inventory:waive"))):
    """Lift every automatic waiver of one cause (never human ones), then regenerate proposals without AI."""
    from ..ai import jobs as ai_jobs

    rows = waivers.lift_scope(db, body.cause, body.account_id, body.resource_type)
    total = len(rows)
    if total != body.expected:
        raise HTTPException(status_code=409, detail=f"The scope changed ({total} waivers instead of {body.expected}).")
    if total > waivers.MAX_LIFT:
        raise HTTPException(status_code=422, detail=f"Too many waivers ({total} > {waivers.MAX_LIFT}): narrow the scope.")
    ids = waivers.lift(db, rows, user.email)
    db.commit()
    job, job_error = None, None
    if ids and body.regenerate:
        if not user.has_permission("remediation:propose"):
            job_error = "Permission 'remediation:propose' required to regenerate proposals."
        else:
            try:
                job = ai_jobs.start(db, {"resource_ids": ids, "filter": {}, "use_ai": False}, user.email, "fr")
            except ai_jobs.JobError as e:
                job_error = e.detail
    audit.record(db, user, "inventory.waivers_lift", "resource", None,
                 {"cause": body.cause, "account_id": body.account_id or None, "resource_type": body.resource_type or None,
                  "lifted": len(ids), "resource_ids": ids[:200], "proposals_job_id": job.id if job else None,
                  "proposals_error": job_error}, client_ip(request))
    return {"lifted": len(ids), "proposals_job_id": job.id if job else None, "proposals_error": job_error}


@router.get("/export.csv")
def export_csv(
    request: Request,
    search: str = Query("", max_length=256),
    account_id: list[str] = Query([]), region: list[str] = Query([]), service: list[str] = Query([]),
    resource_type: list[str] = Query([]),
    compliant: Optional[bool] = None, violated_key: list[str] = Query([]),
    waived: Optional[bool] = None, managed_by: list[ManagedBy] = Query([]),
    db: Session = Depends(get_db), user: User = Depends(require_permission("reports:export")),
):
    q = filter_resources(db, search, account_id, region, service, resource_type, compliant, violated_key, waived, False,
                         managed_by)
    rows = q.order_by(Resource.account_id, Resource.resource_type).limit(100000).all()
    keys = [d.key for d in db.query(TagDimension).filter(TagDimension.is_active.is_(True))
            .order_by(TagDimension.sort_order, TagDimension.key)]
    body = report_service.resources_csv(rows, account_names(db), keys)
    audit.record(db, user, "inventory.export", "inventory", None, {"rows": len(rows)}, client_ip(request))
    return Response(content="\ufeff" + body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="tagrail-inventory.csv"'})


# ── Scans ──────────────────────────────────────────────────────────────────

class ScanIn(BaseModel):
    account_ids: list[str] = Field(default_factory=list, max_length=500)


@scans_router.post("", status_code=202)
def start_scan(body: ScanIn, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_permission("inventory:scan"))):
    if not db.query(Account).filter(Account.enabled.is_(True)).count():
        raise HTTPException(status_code=409, detail="No enabled AWS account. Add an account first.")
    try:
        scan = scanner.start_scan(db, body.account_ids or None, "manual", user.email)
    except scanner.ScanBusy as e:
        raise HTTPException(status_code=409, detail={"message": "A scan is already running.", "scan_id": e.scan_id})
    audit.record(db, user, "scan.start", "scan", scan.id, {"accounts": body.account_ids or "all"}, client_ip(request))
    return report_service.scan_to_dict(scan, enabled=fleet_state.enabled_accounts(db))


@scans_router.get("", dependencies=[Depends(require_permission("inventory:read"))])
def list_scans(limit: int = Query(30, ge=1, le=200), db: Session = Depends(get_db)):
    rows = db.query(ScanRun).order_by(ScanRun.started_at.desc()).limit(limit).all()
    deleted = _deleted_counts(db, [s.id for s in rows])
    closed = regression_report.closed_per_scan(db, [s.id for s in rows])
    enabled = fleet_state.enabled_accounts(db)
    return [{**report_service.scan_to_dict(s, enabled=enabled), "deleted": deleted.get(s.id, 0),
             "regressions_closed": closed.get(s.id, 0)} for s in rows]


def _deleted_counts(db: Session, scan_ids: list[str]) -> dict[str, int]:
    """Deletions are only recorded as events (no counter on the scan row)."""
    if not scan_ids:
        return {}
    return dict(db.query(ResourceEvent.scan_id, func.count(ResourceEvent.id))
                .filter(ResourceEvent.scan_id.in_(scan_ids), ResourceEvent.kind == "deleted")
                .group_by(ResourceEvent.scan_id).all())


def _scan_brief(s: ScanRun | None) -> dict | None:
    if s is None:
        return None
    return {
        "id": s.id, "status": s.status, "trigger": s.trigger, "triggered_by": s.triggered_by,
        "started_at": iso(s.started_at), "finished_at": iso(s.finished_at), "total": s.total, "score": s.score,
        "regressions": s.regressions, "errors": len(s.errors), "progress": report_service.progress_lite(s),
    }


@scans_router.get("/active", dependencies=[Depends(require_permission("inventory:read"))])
def active_scan(db: Session = Depends(get_db)):
    """Cheap poll for the top-bar pill: the running scan (if any) and the last finished one."""
    running = db.query(ScanRun).filter(ScanRun.status == "running").order_by(ScanRun.started_at.desc()).first()
    last = db.query(ScanRun).filter(ScanRun.status != "running").order_by(ScanRun.started_at.desc()).first()
    return {"running": _scan_brief(running), "last": _scan_brief(last)}


@scans_router.get("/estimate", dependencies=[Depends(require_permission("inventory:read"))])
def estimate_scan(account_ids: str = Query("", max_length=20000), db: Session = Depends(get_db)):
    q = db.query(Account).filter(Account.enabled.is_(True))
    ids = [i for i in account_ids.split(",") if i.strip()]
    if ids:
        q = q.filter(Account.id.in_(ids))
    accounts = q.all()
    history = scan_progress.load_history(db, [a.id for a in accounts])
    durations = history["durations"]
    return {
        "accounts": len(accounts), "regions": sum(len(a.regions) for a in accounts),
        "with_links": get_platform_settings(db).config_relationships,
        "eta_s": round(statistics.median(durations)) if durations else None,
    }


def _resolve_pair(db: Session, from_id: str | None, to_id: str | None):
    try:
        return scan_compare.resolve(db, from_id, to_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except scan_compare.CompareError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _dimension_keys(db: Session) -> set[str]:
    return {k for (k,) in db.query(TagDimension.key)}


def _fleet_bounds(at_from: Optional[datetime], at_to: Optional[datetime]) -> tuple[datetime, datetime]:
    """B defaults to now (never later), A to one day before B."""
    now = datetime.now(timezone.utc)
    to = min(_utc(at_to), now) if at_to else now
    frm = _utc(at_from) if at_from else to - timedelta(days=1)
    if frm >= to:
        raise HTTPException(status_code=422, detail="Date A must be older than date B.")
    return frm, to


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@scans_router.get("/compare", dependencies=[Depends(require_permission("inventory:read"))])
def compare_scans(from_id: Optional[str] = Query(None, alias="from", max_length=36),
                  to_id: Optional[str] = Query(None, alias="to", max_length=36),
                  account_id: Optional[str] = Query(None, max_length=36),
                  basis: Literal["scans", "fleet"] = "scans", explain: bool = False,
                  at_from: Optional[datetime] = None, at_to: Optional[datetime] = None, db: Session = Depends(get_db)):
    """Deep diff A → B. `basis=fleet`: fleet state at date A against date B (each account against its own scans).
    `basis=scans` without `from` / `to`: latest finished scan against the previous one of the same scope.
    `explain=1` adds the cascade of the compliance rate (global and per account)."""
    if basis == "fleet":
        frm_at, to_at = _fleet_bounds(at_from, at_to)
        out = scan_compare.compare_fleet(db, frm_at, to_at, account_names(db), _dimension_keys(db), account_id, explain)
        return {"basis": "fleet", "at_from": frm_at.isoformat(), "at_to": to_at.isoformat(), "from": None, "to": None, **out}
    frm, to = _resolve_pair(db, from_id, to_id)
    if frm is None or to is None:
        return {"basis": "scans", "from": _scan_brief(frm), "to": _scan_brief(to), "empty": True}
    out = scan_compare.compare(db, frm, to, account_names(db), _dimension_keys(db), account_id, explain)
    return {"basis": "scans", "from": _scan_brief(frm), "to": _scan_brief(to), "empty": False, **out}


@scans_router.get("/compare/items", dependencies=[Depends(require_permission("inventory:read"))])
def compare_items(kind: Literal[scan_compare.DRILL_KINDS], from_id: Optional[str] = Query(None, alias="from", max_length=36),
                  to_id: Optional[str] = Query(None, alias="to", max_length=36), net: bool = True,
                  account_id: Optional[str] = Query(None, max_length=36),
                  resource_type: Optional[str] = Query(None, max_length=128),
                  dimension: Optional[str] = Query(None, max_length=128),
                  actor: Optional[str] = Query(None, max_length=256),
                  basis: Literal["scans", "fleet"] = "scans",
                  at_from: Optional[datetime] = None, at_to: Optional[datetime] = None,
                  offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    opts = dict(net=net, account_id=account_id, resource_type=resource_type, dimension=dimension, actor=actor,
                offset=offset, limit=limit)
    if basis == "fleet":
        frm_at, to_at = _fleet_bounds(at_from, at_to)
        return scan_compare.items_fleet(db, frm_at, to_at, kind, account_names(db), _dimension_keys(db), **opts)
    if not from_id or not to_id:
        raise HTTPException(status_code=422, detail="`from` and `to` are required.")
    frm, to = _resolve_pair(db, from_id, to_id)
    return scan_compare.items(db, frm, to, kind, account_names(db), _dimension_keys(db), **opts)


@scans_router.get("/{scan_id}/progress", dependencies=[Depends(require_permission("inventory:read"))])
def scan_progress_view(scan_id: str, since: int = Query(0, ge=0), db: Session = Depends(get_db)):
    s = get_or_404(db, ScanRun, scan_id, "Scan")
    prog = json.loads(s.progress_json or "{}")
    if since and isinstance(prog.get("feed"), list):
        prog["feed"] = [f for f in prog["feed"] if f.get("seq", 0) > since]
    return {"id": s.id, "status": s.status, "trigger": s.trigger, "triggered_by": s.triggered_by,
            "started_at": iso(s.started_at), "finished_at": iso(s.finished_at), "progress": prog}


@scans_router.get("/{scan_id}", dependencies=[Depends(require_permission("inventory:read"))])
def get_scan(scan_id: str, db: Session = Depends(get_db)):
    s = get_or_404(db, ScanRun, scan_id, "Scan")
    out = report_service.scan_to_dict(s, full=True)
    out["deleted"] = _deleted_counts(db, [s.id]).get(s.id, 0)
    out["regressions_closed"] = regression_report.closed_per_scan(db, [s.id]).get(s.id, 0)
    still_open = db.query(func.count(ResourceEvent.id)).join(Resource, Resource.id == ResourceEvent.resource_id) \
        .filter(ResourceEvent.kind == "regression", ResourceEvent.closed_at.is_(None))
    if out["account_ids"]:
        still_open = still_open.filter(Resource.account_id.in_(out["account_ids"]))
    out["regressions_open"] = still_open.scalar()
    out["previous"] = _scan_brief(scan_compare.previous_scan(db, s))
    names = account_names(db)
    rows = db.query(ResourceEvent, Resource).join(Resource, Resource.id == ResourceEvent.resource_id) \
        .filter(ResourceEvent.scan_id == s.id, ResourceEvent.kind == "regression").order_by(ResourceEvent.at.desc()).limit(10)
    top = []
    for ev, res in rows:
        detail = ev.detail
        dim = (detail.get("new_violations") or detail.get("removed_keys") or detail.get("changed_keys") or [None])[0]
        before = json.loads(ev.before_tags_json or "{}")
        after = json.loads(ev.after_tags_json or "{}")
        top.append({"event_id": ev.id, "resource_id": res.id, "name": res.name or res.resource_id,
                    "resource_type": res.resource_type, "account": names.get(res.account_id, ""), "dimension": dim,
                    "before": before.get(dim) if dim else None, "after": after.get(dim) if dim else None,
                    "actor": ev.actor, "tool": ev.tool})
    out["top_regressions"] = top
    return out


# A type whose creations and deletions balance out within one scan is churn (rotating backups, AMIs…), not news.
ROTATION_MIN, ROTATION_RATIO = scan_compare.ROTATION_MIN, scan_compare.ROTATION_RATIO


@scans_router.get("/{scan_id}/changes", dependencies=[Depends(require_permission("inventory:read"))])
def scan_changes(scan_id: str, kind: Literal["discovered", "deleted"] = "discovered",
                 resource_type: Optional[str] = Query(None, max_length=128), limit: int = Query(50, ge=1, le=200),
                 db: Session = Depends(get_db)):
    """Resources created / deleted between this scan and the previous one, grouped by type.

    Without `resource_type`, `items` lists the non-compliant discoveries (the ones to review first)."""
    s = get_or_404(db, ScanRun, scan_id, "Scan")
    names = account_names(db)
    rows = db.query(ResourceEvent.kind, ResourceEvent.detail_json, Resource.resource_type, Resource.account_id) \
        .join(Resource, Resource.id == ResourceEvent.resource_id) \
        .filter(ResourceEvent.scan_id == s.id, ResourceEvent.kind.in_(("discovered", "deleted"))).all()
    groups: dict[str, dict] = {}
    for ev_kind, detail_json, rtype, account_id in rows:
        g = groups.setdefault(rtype, {"resource_type": rtype, "discovered": 0, "deleted": 0, "non_compliant": 0,
                                      "accounts": {}})
        g[ev_kind] += 1
        if ev_kind != kind:
            continue
        if ev_kind == "discovered" and not json.loads(detail_json or "{}").get("compliant", True):
            g["non_compliant"] += 1
        g["accounts"][account_id] = g["accounts"].get(account_id, 0) + 1
    out_groups = []
    for g in groups.values():
        if not g[kind]:
            continue
        d, x = g["discovered"], g["deleted"]
        out_groups.append({
            **g, "count": g[kind],
            "rotation": min(d, x) >= ROTATION_MIN and min(d, x) / max(d, x) >= ROTATION_RATIO,
            "accounts": sorted(({"id": a, "name": names.get(a, ""), "count": n} for a, n in g["accounts"].items()),
                               key=lambda a: -a["count"]),
        })
    # Signal first: non-compliant discoveries, then small groups (one-off creations), churn last.
    out_groups.sort(key=lambda g: (g["rotation"], -g["non_compliant"], g["count"], g["resource_type"]))

    q = db.query(ResourceEvent, Resource).join(Resource, Resource.id == ResourceEvent.resource_id) \
        .filter(ResourceEvent.scan_id == s.id, ResourceEvent.kind == kind)
    if resource_type:
        q = q.filter(Resource.resource_type == resource_type)
    else:
        q = q.filter(ResourceEvent.detail_json.like('%"compliant": false%'))  # state at discovery, as in the groups
    items = []
    for ev, res in q.order_by(Resource.resource_type, Resource.name).limit(limit if resource_type or kind == "discovered" else 0):
        detail = ev.detail
        compliant = detail.get("compliant", res.compliant) if kind == "discovered" else res.compliant
        items.append({"event_id": ev.id, "resource_id": res.id, "name": res.name or res.resource_id,
                      "resource_type": res.resource_type, "account": names.get(res.account_id, ""), "region": res.region,
                      "compliant": compliant, "violations": detail.get("violations", []) if kind == "discovered" else []})
    return {"kind": kind, "total": sum(g["count"] for g in out_groups), "groups": out_groups, "items": items}
