"""Remediation inbox: proposals (rules + AI), review, apply on AWS, rollback, bulk jobs."""
from __future__ import annotations

import json
import logging
import uuid
from collections import Counter
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..ai import engine as eng, jobs as ai_jobs, llm
from ..core.rbac import require_permission
from ..database import get_db
from ..models.inventory import Resource
from ..models.remediation import Job, Proposal
from ..models.user import User
from ..services import apply_campaign, audit, campaigns, jobs, regression_revert, remediation_service as rs
from ..services.rules_engine import _resolve_key, validate_value
from ..services.settings_service import get_platform_settings
from ..services.taxonomy_service import load_taxonomy
from ._common import client_ip, get_or_404, rate_limited
from .inventory import _values, account_names, proposal_to_dict, resource_to_dict

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/remediation", tags=["Remediation"])
jobs_router = APIRouter(prefix="/api/jobs", tags=["Jobs"])

MAX_BULK = 500
SYNC_GENERATE_LIMIT = 5


class ChangeIn(BaseModel):
    op: Literal["set", "remove"] = "set"
    key: str = Field(min_length=1, max_length=128)
    to: Optional[str] = Field(default=None, max_length=256)
    reason: Optional[str] = Field(default=None, max_length=500)


class ManualIn(BaseModel):
    resource_id: str
    changes: list[ChangeIn] = Field(min_length=1, max_length=50)


class UpdateIn(BaseModel):
    changes: list[ChangeIn] = Field(min_length=1, max_length=50)


class GenerateFilter(BaseModel):
    account_id: str = ""
    region: str = ""
    service: str = ""
    resource_type: str = ""
    violated_key: str = ""
    search: str = ""


class GenerateIn(BaseModel):
    resource_ids: list[str] = Field(default_factory=list, max_length=MAX_BULK)
    filter: Optional[GenerateFilter] = None
    use_ai: bool = True
    limit: int = Field(default=100, ge=1, le=MAX_BULK)


class BulkIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=MAX_BULK)
    action: Literal["approve", "reject", "apply"]


def _error(e: rs.RemediationError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.detail)


def _with_resource(db: Session, props: list[Proposal]) -> list[dict]:
    ids = {p.resource_id for p in props}
    res = {r.id: r for r in db.query(Resource).filter(Resource.id.in_(ids))} if ids else {}
    names = account_names(db)
    out = []
    for p in props:
        d = proposal_to_dict(p)
        r = res.get(p.resource_id)
        d["resource"] = {k: v for k, v in resource_to_dict(r, names).items()
                         if k in ("id", "name", "arn", "resource_type", "region", "account_name", "score", "compliant", "tags",
                                  "managed_by", "iac_tool", "iac_source", "deleted_at", "gone_reason", "waived")} if r else None
        out.append(d)
    return out


# ── Filters ──────────────────────────────────────────────────────────────────────────

NONE = "__none__"  # tag absent or placeholder value


class Filters(BaseModel):
    source: str = Field(default="", pattern="^(|rule|neighbour|ai|hybrid|manual|skill|regression_revert)$")
    search: str = Field(default="", max_length=256)
    min_confidence: float = Field(default=0.0, ge=0, le=1)
    agent_run_id: str = Field(default="", max_length=64)
    job_id: str = Field(default="", max_length=64)
    account_id: str = Field(default="", max_length=64)
    tag_key: str = Field(default="", max_length=128)
    tag_value: str = Field(default="", max_length=256)


def _filters(source: str = Query("", pattern="^(|rule|neighbour|ai|hybrid|manual|skill|regression_revert)$"),
             search: str = Query("", max_length=256), min_confidence: float = Query(0.0, ge=0, le=1),
             agent_run_id: str = Query("", max_length=64), job_id: str = Query("", max_length=64),
             account_id: str = Query("", max_length=64), tag_key: str = Query("", max_length=128),
             tag_value: str = Query("", max_length=256)) -> Filters:
    return Filters(source=source, search=search, min_confidence=min_confidence, agent_run_id=agent_run_id, job_id=job_id,
                   account_id=account_id, tag_key=tag_key, tag_value=tag_value)


def tag_value_of(tax, key: str, tags: dict, changes: list[dict]) -> tuple[str, bool]:
    """(value, proposed): the resource's current value of `key` (aliases resolved), else the value the proposal sets."""
    dim = tax.dimension(key)
    current = None
    if dim is not None:
        _k, current = _resolve_key(tags, dim)
    else:
        current = next((v for k, v in tags.items() if k.lower() == key.lower()), None)
    if current is not None and current.strip() and current.strip().lower() not in tax._empty:
        ok, norm = validate_value(tax, key, current)
        return (norm if ok else current.strip()), False
    keys = {key.lower()} | ({a.lower() for a in dim.aliases} if dim is not None else set())
    for c in changes:
        if c.get("op", "set") == "set" and str(c.get("key", "")).lower() in keys and c.get("to"):
            return str(c["to"]), True
    return NONE, False


def _filtered(db: Session, f: Filters, *, skip_account: bool = False, skip_tag: bool = False):
    q = db.query(Proposal).join(Resource, Resource.id == Proposal.resource_id)
    if f.source:
        q = q.filter(Proposal.source == f.source)
    if f.search:
        q = q.filter(Proposal.arn.ilike(f"%{f.search}%") | Resource.name.ilike(f"%{f.search}%"))
    if f.min_confidence:
        q = q.filter(Proposal.confidence >= f.min_confidence)
    if f.agent_run_id:
        q = q.filter(Proposal.agent_run_id == f.agent_run_id)
    if f.job_id:
        q = q.filter(Proposal.job_id == f.job_id)
    if f.account_id and not skip_account:
        q = q.filter(Resource.account_id == f.account_id)
    if f.tag_key and f.tag_value and not skip_tag:
        tax = load_taxonomy(db)
        wanted = f.tag_value.lower()
        ids = [pid for pid, raw_changes, raw_tags in q.with_entities(Proposal.id, Proposal.changes_json, Resource.tags_json)
               if tag_value_of(tax, f.tag_key, json.loads(raw_tags or "{}"), json.loads(raw_changes or "[]"))[0].lower() == wanted]
        q = q.filter(Proposal.id.in_(ids or ["-"]))
    return q


def _deleted_view(db: Session, q):
    """Resources deleted on AWS while still non-compliant, one row (latest proposal) per resource."""
    latest = db.query(Proposal.resource_id.label("rid"), func.max(Proposal.created_at).label("m")) \
        .group_by(Proposal.resource_id).subquery()
    return q.filter(Resource.deleted_at.isnot(None), Resource.compliant.is_(False)) \
        .join(latest, (latest.c.rid == Proposal.resource_id) & (latest.c.m == Proposal.created_at))


# ── Read ───────────────────────────────────────────────────────────────────

@router.get("/proposals", dependencies=[Depends(require_permission("remediation:read"))])
def list_proposals(
    status: str = Query("pending", pattern="^(pending|approved|applied|rejected|failed|rolled_back|superseded|deleted|all)$"),
    f: Filters = Depends(_filters),
    sort: str = Query("recent", pattern="^(recent|confidence|-confidence)$"),
    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    q = _filtered(db, f)
    if status == "deleted":
        q = _deleted_view(db, q)
    elif status != "all":
        q = q.filter(Proposal.status == status)
    total = q.count()
    order = {"recent": Proposal.created_at.desc(), "confidence": Proposal.confidence.asc(),
             "-confidence": Proposal.confidence.desc()}[sort]
    rows = q.order_by(order, Proposal.id).offset(offset).limit(limit).all()
    return {"total": total, "items": _with_resource(db, rows)}


@router.get("/stats", dependencies=[Depends(require_permission("remediation:read"))])
def stats(f: Filters = Depends(_filters), db: Session = Depends(get_db)):
    """Counts per status; with filters, the counts match what the list shows."""
    base = _filtered(db, f.model_copy(update={"agent_run_id": ""}))
    by_status = dict(base.with_entities(Proposal.status, func.count(Proposal.id)).group_by(Proposal.status).all())
    by_status["deleted"] = _deleted_view(db, base).count()
    by_source = dict(base.with_entities(Proposal.source, func.count(Proposal.id))
                     .filter(Proposal.status.in_(("pending", "approved"))).group_by(Proposal.source).all())
    return {"by_status": by_status, "by_source": by_source, "ai_enabled": llm.is_enabled(db)}


@router.get("/latest-analysis", dependencies=[Depends(require_permission("remediation:read"))])
def latest_analysis(db: Session = Depends(get_db)):
    """Settings of the last finished analysis (source of truth) and how many pending proposals come from others."""
    from ..models.ai import AIJob
    from ..services.report_service import iso

    job = db.query(AIJob).filter(AIJob.status.in_(("success", "budget"))) \
        .order_by(AIJob.finished_at.desc().nullslast()).first()
    if not job:
        return {"job": None}
    scope = json.loads(job.scope_json or "{}")
    f = scope.get("filter") or {}
    names = account_names(db)
    accounts = scope.get("account_ids") or _values(f.get("account_id"))
    pending = db.query(Proposal.job_id, func.count(Proposal.id)).filter(Proposal.status == "pending") \
        .group_by(Proposal.job_id).all()
    mine = sum(n for j, n in pending if j == job.id)
    superseded = sum(int(e.get("count", 0)) for e in job.log if e.get("kind") == "superseded")
    return {"job": {
        "id": job.id, "finished_at": iso(job.finished_at), "created_by": job.created_by,
        "agent": scope.get("agent"), "engine": scope.get("engine") or ("full" if job.use_ai else "rules"),
        "use_ai": bool(job.use_ai), "status": job.status, "total": job.total,
        "proposals_created": job.proposals_created, "superseded": superseded,
        "accounts": [{"id": a, "name": names.get(a, a)} for a in accounts],
        "resource_types": scope.get("resource_types") or _values(f.get("resource_type")),
        "keys": scope.get("target_keys") or _values(f.get("violated_key")),
        "region": ", ".join(_values(f.get("region"))), "service": ", ".join(_values(f.get("service"))),
        "search": f.get("search", ""),
        "min_confidence": scope.get("min_confidence"), "skills": scope.get("skills") or [],
        "pending": mine, "pending_other": sum(n for _, n in pending) - mine,
    }}


@router.get("/facets", dependencies=[Depends(require_permission("remediation:read"))])
def facets(status: str = Query("pending", pattern="^(pending|approved|applied|rejected|failed|rolled_back|superseded|deleted|all)$"),
           f: Filters = Depends(_filters), db: Session = Depends(get_db)):
    """Accounts and values of `tag_key` (current value, else the proposed one) among the filtered proposals."""
    def scoped(q):
        if status == "deleted":
            return _deleted_view(db, q)
        return q if status == "all" else q.filter(Proposal.status == status)

    names = account_names(db)
    acc = scoped(_filtered(db, f, skip_account=True)).with_entities(Resource.account_id, func.count(Proposal.id)) \
        .group_by(Resource.account_id).all()
    out = {"accounts": sorted(({"value": a, "label": names.get(a, a), "count": n} for a, n in acc if a),
                              key=lambda x: -x["count"]), "tag_values": []}
    if f.tag_key:
        tax = load_taxonomy(db)
        counts, proposed = Counter(), Counter()
        rows = scoped(_filtered(db, f, skip_tag=True)).with_entities(Proposal.changes_json, Resource.tags_json)
        for raw_changes, raw_tags in rows:
            value, is_proposed = tag_value_of(tax, f.tag_key, json.loads(raw_tags or "{}"), json.loads(raw_changes or "[]"))
            counts[value] += 1
            proposed[value] += int(is_proposed)
        out["tag_values"] = [{"value": v, "count": n, "proposed": proposed[v]} for v, n in counts.most_common()]
    return out


@router.get("/proposals/{prop_id}", dependencies=[Depends(require_permission("remediation:read"))])
def get_proposal(prop_id: str, db: Session = Depends(get_db)):
    return _with_resource(db, [get_or_404(db, Proposal, prop_id, "Proposal")])[0]


# ── Create ─────────────────────────────────────────────────────────────────

@router.post("/generate")
def generate(body: GenerateIn, request: Request, db: Session = Depends(get_db),
             user: User = Depends(require_permission("remediation:propose"))):
    """Few resources: synchronous suggestions → proposals. More: an AI analysis job (live progress via /api/ai/jobs)."""
    scope = {"resource_ids": body.resource_ids[: body.limit], "filter": body.filter.model_dump() if body.filter else {},
             "use_ai": body.use_ai}
    if not body.resource_ids and body.filter is None:
        raise HTTPException(status_code=422, detail="Provide resource_ids or filter.")
    ids = ai_jobs.resolve_ids(db, scope)[: body.limit]
    if not ids:
        return {"created": 0, "items": []}
    audit.record(db, user, "remediation.generate", "proposal", None,
                 {"count": len(ids), "use_ai": body.use_ai}, client_ip(request))

    if len(ids) > SYNC_GENERATE_LIMIT:
        try:
            job = ai_jobs.start(db, scope | {"resource_ids": ids}, user.email, "fr")
        except ai_jobs.JobError as e:
            raise HTTPException(status_code=e.status_code, detail=e.detail)
        return {"ai_job": ai_jobs.job_to_dict(job)}

    e = eng.Engine(db, use_ai=body.use_ai)
    created = []
    for res in db.query(Resource).filter(Resource.id.in_(ids)):
        sugg, pending, _ev = e.local(res)
        if pending and e.use_ai:
            try:
                llm.ensure_budget(db, 1500)
                e.prepare_ai()
                out, usage = e.ai_batch([pending])
                llm.record(db, "suggest", usage, user.email, saved=eng.saved_tokens(sugg))
                sugg += out.get(res.id, [])
            except Exception as ex:  # noqa: BLE001
                log.warning("AI stage skipped for %s: %s", res.arn, ex)
        prop = eng.save_proposal(db, res, sugg, user.email) if sugg else None
        if prop:
            created.append(prop)
    db.commit()
    return {"created": len(created), "items": _with_resource(db, created)}


@router.post("/proposals", status_code=201)
def create_manual(body: ManualIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_permission("remediation:propose"))):
    res = get_or_404(db, Resource, body.resource_id, "Resource")
    try:
        prop = rs.manual_proposal(db, res, [c.model_dump() for c in body.changes], user.email)
    except rs.RemediationError as e:
        raise _error(e)
    audit.record(db, user, "remediation.propose_manual", "proposal", prop.id, {"arn": res.arn}, client_ip(request))
    return _with_resource(db, [prop])[0]


@router.put("/proposals/{prop_id}")
def edit_proposal(prop_id: str, body: UpdateIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_permission("remediation:propose"))):
    prop = get_or_404(db, Proposal, prop_id, "Proposal")
    try:
        new = rs.update_changes(db, prop, [c.model_dump() for c in body.changes], user.email)
    except rs.RemediationError as e:
        raise _error(e)
    audit.record(db, user, "remediation.edit", "proposal", new.id, {"replaces": prop.id}, client_ip(request))
    return _with_resource(db, [new])[0]


# ── Decide / apply / rollback ──────────────────────────────────────────────

def _decide(db: Session, prop_id: str, approve: bool, user: User, request: Request) -> dict:
    prop = get_or_404(db, Proposal, prop_id, "Proposal")
    try:
        rs.decide(db, prop, approve, user.email)
    except rs.RemediationError as e:
        raise _error(e)
    audit.record(db, user, "remediation.approve" if approve else "remediation.reject", "proposal", prop.id,
                 {"arn": prop.arn}, client_ip(request))
    return _with_resource(db, [prop])[0]


@router.post("/proposals/{prop_id}/approve")
def approve(prop_id: str, request: Request, db: Session = Depends(get_db),
            user: User = Depends(require_permission("remediation:approve"))):
    return _decide(db, prop_id, True, user, request)


@router.post("/proposals/{prop_id}/reject")
def reject(prop_id: str, request: Request, db: Session = Depends(get_db),
           user: User = Depends(require_permission("remediation:approve"))):
    return _decide(db, prop_id, False, user, request)


@router.post("/proposals/{prop_id}/apply")
def apply(prop_id: str, request: Request, approve_first: bool = False, db: Session = Depends(get_db),
          user: User = Depends(require_permission("remediation:apply"))):
    prop = get_or_404(db, Proposal, prop_id, "Proposal")
    if approve_first and not user.has_permission("remediation:approve"):
        raise HTTPException(status_code=403, detail="Permission 'remediation:approve' required.")
    try:
        if approve_first and prop.status == "pending":
            rs.decide(db, prop, True, user.email)
        rs.apply_proposal(db, prop, user.email)
    except rs.RemediationError as e:
        audit.record(db, user, "remediation.apply_failed", "proposal", prop.id, {"arn": prop.arn, "error": e.detail},
                     client_ip(request))
        raise _error(e)
    audit.record(db, user, "remediation.apply", "proposal", prop.id,
                 {"arn": prop.arn, "changes": len(prop.changes)}, client_ip(request))
    return _with_resource(db, [prop])[0]


@router.post("/proposals/{prop_id}/rollback")
def rollback(prop_id: str, request: Request, db: Session = Depends(get_db),
             user: User = Depends(require_permission("remediation:apply"))):
    prop = get_or_404(db, Proposal, prop_id, "Proposal")
    try:
        rs.rollback_proposal(db, prop, user.email)
    except rs.RemediationError as e:
        raise _error(e)
    audit.record(db, user, "remediation.rollback", "proposal", prop.id, {"arn": prop.arn}, client_ip(request))
    return _with_resource(db, [prop])[0]


@router.post("/bulk")
def bulk(body: BulkIn, request: Request, db: Session = Depends(get_db),
         user: User = Depends(require_permission("remediation:read"))):
    needed = "remediation:apply" if body.action == "apply" else "remediation:approve"
    if not user.has_permission(needed):
        raise HTTPException(status_code=403, detail=f"Permission '{needed}' required.")
    audit.record(db, user, f"remediation.bulk_{body.action}", "proposal", None, {"count": len(body.ids)},
                 client_ip(request))

    if body.action in ("approve", "reject"):
        ok, errors = 0, []
        for pid in body.ids:
            prop = db.get(Proposal, pid)
            if prop is None:
                continue
            try:
                rs.decide(db, prop, body.action == "approve", user.email)
                ok += 1
            except rs.RemediationError as e:
                errors.append({"id": pid, "error": e.detail})
        return {"ok": ok, "errors": errors[:50]}

    ids, actor = list(body.ids), user.email
    job = _start_apply(db, ids, actor, auto_approve=False)
    return {"job": jobs.job_to_dict(job)}


# ── Restore before regression ───────────────────────────────────────────────

class RevertPreviewIn(BaseModel):
    event_ids: list[Annotated[str, Field(max_length=64)]] = Field(min_length=1, max_length=MAX_BULK)


class RevertIn(RevertPreviewIn):
    apply: bool = False
    include_invalid: bool = False  # restore old values that violate today's taxonomy


def _needs_approval(db: Session, user: User) -> bool:
    return get_platform_settings(db).four_eyes or not user.has_permission("remediation:approve")


@router.post("/regressions/revert/preview")
def revert_preview(body: RevertPreviewIn, db: Session = Depends(get_db),
                   user: User = Depends(require_permission("remediation:propose"))):
    """Tags each regression would restore (taxonomy dimensions only) and why some cannot be restored."""
    items = regression_revert.preview(db, body.event_ids)
    names = account_names(db)
    for it in items:
        it["resource"]["account_name"] = names.get(it["resource"].pop("account_id") or "", "")
    return {"items": items, "will_apply": sum(it["status"] in regression_revert.REVERTABLE for it in items),
            "needs_approval": _needs_approval(db, user), "can_apply": user.has_permission("remediation:apply")}


@router.post("/regressions/revert")
def revert(body: RevertIn, request: Request, db: Session = Depends(get_db),
           user: User = Depends(require_permission("remediation:propose"))):
    """Proposals rebuilt by the server from the events; applied right away only without four-eyes review."""
    if body.apply and not user.has_permission("remediation:apply"):
        raise HTTPException(status_code=403, detail="Permission 'remediation:apply' required.")
    props, items, replaced = regression_revert.create_proposals(db, body.event_ids, user.email, body.include_invalid)
    detail = {"count": len(props), "event_ids": body.event_ids, "include_invalid": body.include_invalid}
    if not props:
        audit.record(db, user, "remediation.regression_revert_refused", "proposal", None, detail, client_ip(request))
        raise HTTPException(status_code=409, detail="None of these regressions can be restored.")
    applied = body.apply and not _needs_approval(db, user)
    job = _start_apply(db, [p.id for p in props], user.email, auto_approve=True) if applied else None
    audit.record(db, user, "remediation.regression_revert", "proposal", None,
                 detail | {"applied": applied, "proposal_ids": [p.id for p in props], "superseded": replaced,
                           "job_id": job.id if job else None}, client_ip(request))
    return {"proposals": [p.id for p in props], "applied": applied, "needs_approval": not applied and body.apply,
            "skipped": [{"event_id": it["event_id"], "status": it["status"]} for it in items
                        if not (it["status"] == "ok" or (body.include_invalid and it["status"] == "invalid_before"))],
            "job": jobs.job_to_dict(job) if job else None}


MAX_APPLY_ALL = 5000


class ApplyAllIn(Filters):
    status: Literal["pending", "approved"] = "pending"


def _start_apply(db: Session, ids: list[str], actor: str, auto_approve: bool) -> Job:
    max_parallel = get_platform_settings(db).max_parallel_accounts
    job_id = str(uuid.uuid4())

    def work(jdb: Session, progress, cancel) -> dict:
        return apply_campaign.run(jdb, ids, actor, auto_approve=auto_approve, max_parallel=max_parallel,
                                  progress=progress, cancel=cancel, job_id=job_id)

    return jobs.start_job(db, "apply", len(ids), actor, work, job_id=job_id)


def _apply_all_query(db: Session, body: ApplyAllIn):
    return _filtered(db, body).filter(Proposal.status == body.status, Resource.deleted_at.is_(None),
                                      Resource.waived.is_(False))


@router.post("/apply-all/preview", dependencies=[Depends(require_permission("remediation:read"))])
def apply_all_preview(body: ApplyAllIn, db: Session = Depends(get_db)):
    """What "apply all" would send to AWS with the current filters and threshold."""
    q = _apply_all_query(db, body)
    names = account_names(db)
    by_account = q.with_entities(Resource.account_id, func.count(Proposal.id)).group_by(Resource.account_id).all()
    by_source = q.with_entities(Proposal.source, func.count(Proposal.id)).group_by(Proposal.source).all()
    low = q.filter(Proposal.confidence < 0.6).count()
    total = q.count()
    return {"total": total, "will_apply": min(total, MAX_APPLY_ALL), "limit": MAX_APPLY_ALL, "low_confidence": low,
            "by_account": sorted(({"account_id": a, "name": names.get(a, a), "count": n} for a, n in by_account),
                                key=lambda x: -x["count"]),
            "by_source": dict(by_source), "min_confidence": body.min_confidence, "status": body.status}


@router.post("/apply-all", status_code=202)
def apply_all(body: ApplyAllIn, request: Request, db: Session = Depends(get_db),
              user: User = Depends(require_permission("remediation:apply"))):
    if body.status == "pending" and not user.has_permission("remediation:approve"):
        raise HTTPException(status_code=403, detail="Permission 'remediation:approve' required to apply pending proposals.")
    ids = [pid for (pid,) in _apply_all_query(db, body).with_entities(Proposal.id)
           .order_by(Proposal.confidence.desc(), Proposal.created_at).limit(MAX_APPLY_ALL)]
    if not ids:
        raise HTTPException(status_code=409, detail="No proposal matches these filters.")
    job = _start_apply(db, ids, user.email, auto_approve=body.status == "pending")
    audit.record(db, user, "remediation.apply_all", "job", job.id,
                 {"count": len(ids), "filters": body.model_dump(exclude_defaults=True)}, client_ip(request))
    return {"job": jobs.job_to_dict(job)}


# ── Campaigns and mass rollback ────────────────────────────────────────────

class RollbackIn(campaigns.Scope):
    expected: int = Field(ge=1, le=campaigns.MAX_ROLLBACK)  # will_rollback shown by the preview
    token: str = Field(min_length=64, max_length=64)  # selection fingerprint of the preview


@router.get("/campaigns", dependencies=[Depends(require_permission("remediation:read"))])
def list_campaigns(db: Session = Depends(get_db)):
    """Apply / rollback jobs and agent runs that applied tags, with what is still applied."""
    return {"items": campaigns.list_campaigns(db)}


@router.post("/rollback/preview")
def rollback_preview(body: campaigns.Scope, db: Session = Depends(get_db),
                     user: User = Depends(require_permission("remediation:read"))):
    """What a mass rollback would restore; drift, read-only accounts and deleted resources are left out."""
    limit = campaigns.rollback_limits(get_platform_settings(db))["rollback_preview_per_minute"]
    if rate_limited(f"rollback-preview|{user.id}", limit):  # up to 4,000 rows loaded per call
        raise HTTPException(status_code=429, detail=f"At most {limit} rollback previews per minute: try again shortly.")
    try:
        return campaigns.preview(db, body)
    except campaigns.ScopeError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/rollback", status_code=202)
def rollback_many(body: RollbackIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_permission("remediation:apply"))):
    # Undoing validated changes (possibly four-eyes reviewed) weighs like applying them: same rights as apply-all.
    if not user.has_permission("remediation:approve"):
        raise HTTPException(status_code=403, detail="Permission 'remediation:approve' required.")
    if db.query(Job).filter(Job.kind == "rollback", Job.status == "running").count():
        raise HTTPException(status_code=409, detail="A rollback is already running: wait for it to finish.")
    scope = campaigns.Scope(**body.model_dump(exclude={"expected", "token"}))
    try:
        ids = campaigns.rollbackable_ids(db, scope)
    except campaigns.ScopeError as e:
        raise HTTPException(status_code=422, detail=str(e))
    detail = {"scope": scope.kind(), "filters": scope.model_dump(mode="json", exclude_defaults=True),
              "expected": body.expected, "count": len(ids)}
    if len(ids) != body.expected or campaigns.selection_token(ids) != body.token:
        audit.record(db, user, "remediation.mass_rollback_refused", "job", None, detail, client_ip(request))
        raise HTTPException(status_code=409, detail="The selection changed since the preview: preview again.")
    max_parallel = get_platform_settings(db).max_parallel_accounts
    job_id, actor, scope_info = str(uuid.uuid4()), user.email, detail | {"count": len(ids)}

    def work(jdb: Session, progress, cancel) -> dict:
        return campaigns.run(jdb, ids, actor, job_id, scope_info, max_parallel=max_parallel, progress=progress,
                             cancel=cancel)

    audit.record(db, user, "remediation.mass_rollback", "job", job_id, detail | {"proposal_ids": ids},
                 client_ip(request))  # before the job starts: no write without its audit trail
    job = jobs.start_job(db, "rollback", len(ids), actor, work, job_id=job_id)
    return {"job": jobs.job_to_dict(job)}


@jobs_router.get("", dependencies=[Depends(require_permission("remediation:read"))])
def list_jobs(kind: str = Query("", pattern="^(|apply|rollback)$"),
              limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    """Background jobs, most recent first (without their live payload: see GET /api/jobs/{id})."""
    q = db.query(Job)
    if kind:
        q = q.filter(Job.kind == kind)
    rows = q.order_by(Job.created_at.desc()).offset(offset).limit(limit).all()
    return {"total": q.count(), "items": [{k: v for k, v in jobs.job_to_dict(j).items() if k != "result"} for j in rows]}


@jobs_router.post("/{job_id}/cancel")
def cancel_job(job_id: str, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_permission("remediation:apply"))):
    job = get_or_404(db, Job, job_id, "Job")
    if job.status != "running" or not jobs.cancel(job_id):
        raise HTTPException(status_code=409, detail="This job is not running.")
    audit.record(db, user, "job.cancel", "job", job_id, {"kind": job.kind}, client_ip(request))
    return jobs.job_to_dict(job)


@jobs_router.get("/{job_id}", dependencies=[Depends(require_permission("remediation:read"))])
def get_job(job_id: str, db: Session = Depends(get_db)):
    return jobs.job_to_dict(get_or_404(db, Job, job_id, "Job"))
