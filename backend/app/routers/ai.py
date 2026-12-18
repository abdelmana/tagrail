"""Tagrail AI API: suggestions, analysis jobs, copilot, assists, usage and guardrails (all SSE where useful)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..ai import assist, copilot, digest, engine as eng, jobs, llm, tools
from ..ai.copilot import sse
from ..core.auth_deps import get_current_user
from ..core.rbac import _ALL, require_permission
from ..database import SessionLocal, get_db
from ..models.ai import AIJob, AIUsage, CopilotPlan
from ..models.inventory import Resource
from ..models.taxonomy import TagDimension
from ..models.user import User
from ..services import audit, copilot_plans
from ..services.settings_service import get_ai_config
from ._common import client_ip, get_or_404
from .inventory import proposal_to_dict

router = APIRouter(prefix="/api/ai", tags=["AI"])

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
Lang = Literal["fr", "en"]


def _stream(gen) -> StreamingResponse:
    return StreamingResponse(gen, media_type="text/event-stream", headers=SSE_HEADERS)


def _perms(user: User) -> set[str]:
    return {p for p in _ALL if user.has_permission(p)}


# ── Status, usage, guardrails ──────────────────────────────────────────────

@router.get("/status")
def status(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    cfg = get_ai_config(db)
    used = llm.used_today(db)
    return {"enabled": llm.is_enabled(db), "model_id": cfg.model_id, "region": cfg.region,
            "daily_token_budget": cfg.daily_token_budget, "job_token_budget": cfg.job_token_budget,
            "used_today": used, "remaining_today": max(0, cfg.daily_token_budget - used)}


@router.get("/usage", dependencies=[Depends(require_permission("settings:read"))])
def usage(days: int = Query(30, ge=1, le=90), db: Session = Depends(get_db)):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    day = func.date(AIUsage.at)
    rows = db.query(day, func.sum(AIUsage.input_tokens + AIUsage.cache_write_tokens), func.sum(AIUsage.output_tokens),
                    func.sum(AIUsage.cache_read_tokens), func.sum(AIUsage.saved_tokens)) \
        .filter(AIUsage.at >= since).group_by(day).order_by(day).all()
    by_feature = db.query(AIUsage.feature,
                          func.sum(AIUsage.input_tokens + AIUsage.output_tokens + AIUsage.cache_write_tokens),
                          func.count(AIUsage.id)) \
        .filter(AIUsage.at >= since).group_by(AIUsage.feature).all()
    return {
        "days": [{"date": str(d), "input": int(i or 0), "output": int(o or 0), "cache_read": int(c or 0),
                  "saved": int(s or 0)} for d, i, o, c, s in rows],
        "by_feature": [{"feature": f, "tokens": int(t or 0), "calls": n} for f, t, n in by_feature],
    }


@router.get("/guardrails")
def guardrails(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    dims = digest.active_dimensions(db)
    return {
        "tools": tools.describe(),
        "aws_write_tools": [],
        "sensitive_dimensions": [d.key for d in dims if d.sensitive],
        "masking": ["secret_tag_keys", "aws_keys", "jwt", "private_keys", "url_credentials", "api_tokens",
                    "high_entropy", "account_ids"],
    }


# ── Single resource ────────────────────────────────────────────────────────

def _suggest_events(resource_id: str, actor: str, lang: str, use_ai: bool) -> Iterator[str]:
    with SessionLocal() as db:
        res = db.get(Resource, resource_id)
        if res is None:
            yield sse("error", {"detail": "Resource not found."})
            return
        e = eng.Engine(db, use_ai=use_ai, lang=lang)
        sugg, pending, ev = e.local(res)
        yield sse("evaluation", {"compliant": ev.compliant, "score": ev.score,
                                 "violations": [v.to_dict() for v in ev.violations]})
        for stage in ("rule", "neighbour"):
            items = [s for s in sugg if s.source == stage]
            for s in items:
                yield sse("suggestion", s.to_dict())
            yield sse("stage", {"stage": stage, "status": "done", "count": sum(1 for s in items if s.op == "set")})
        usage = {"input": 0, "output": 0}
        unresolved = pending.keys if pending else []
        if pending and not e.use_ai:
            yield sse("stage", {"stage": "ai", "status": "disabled" if use_ai else "skipped", "keys": unresolved})
        elif pending:
            yield sse("stage", {"stage": "ai", "status": "running", "keys": unresolved})
            try:
                llm.ensure_budget(db, 1500)
                e.prepare_ai()
                out, usage = e.ai_batch([pending])
                llm.record(db, "suggest", usage, actor, saved=eng.saved_tokens(sugg))
                found = out.get(res.id, [])
                for s in found:
                    yield sse("suggestion", s.to_dict())
                unresolved = [k for k in unresolved if k not in {s.key for s in found}]
                yield sse("stage", {"stage": "ai", "status": "done", "count": len(found)})
            except llm.AIUnavailable as ex:
                yield sse("stage", {"stage": "ai", "status": "unavailable", "detail": str(ex)})
            except Exception as ex:  # noqa: BLE001
                yield sse("stage", {"stage": "ai", "status": "error", "detail": f"Model error: {str(ex)[:300]}"})
        yield sse("done", {"usage": usage, "saved": eng.saved_tokens(sugg), "unresolved": unresolved})


@router.post("/resources/{resource_id}/suggest")
def suggest(resource_id: str, use_ai: bool = True, lang: Lang = "fr",
            user: User = Depends(require_permission("remediation:propose"))):
    return _stream(_suggest_events(resource_id, user.email, lang, use_ai))


class AcceptedIn(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    value: Optional[str] = Field(default=None, max_length=256)
    op: Literal["set", "remove"] = "set"
    source: Literal["rule", "neighbour", "ai", "manual"] = "manual"
    kind: str = Field(default="", max_length=32)
    confidence: float = Field(default=1.0, ge=0, le=1)
    evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=5)


class ProposalsIn(BaseModel):
    items: list[AcceptedIn] = Field(min_length=1, max_length=50)


@router.post("/resources/{resource_id}/proposals", status_code=201)
def create_proposal(resource_id: str, body: ProposalsIn, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require_permission("remediation:propose"))):
    res = get_or_404(db, Resource, resource_id, "Resource")
    try:
        items = eng.suggestions_from_input(db, res, [i.model_dump() for i in body.items])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    prop = eng.save_proposal(db, res, items, user.email, meta={"model": get_ai_config(db).model_id})
    db.commit()
    audit.record(db, user, "ai.proposal_create", "proposal", prop.id,
                 {"arn": res.arn, "changes": len(items), "source": prop.source}, client_ip(request))
    return proposal_to_dict(prop)


# ── Jobs ───────────────────────────────────────────────────────────────────

OneOrMany = Union[str, list[str]]


class JobFilter(BaseModel):
    search: str = Field(default="", max_length=256)
    account_id: OneOrMany = ""
    region: OneOrMany = ""
    service: OneOrMany = ""
    resource_type: OneOrMany = ""
    violated_key: OneOrMany = ""


class JobScope(BaseModel):
    resource_ids: list[str] = Field(default_factory=list, max_length=jobs.MAX_RESOURCES)
    filter: Optional[JobFilter] = None
    use_ai: bool = True
    token_budget: Optional[int] = Field(default=None, ge=1000, le=50_000_000)
    lang: Lang = "fr"


def _scope(body: JobScope) -> dict:
    return {"resource_ids": body.resource_ids, "filter": body.filter.model_dump() if body.filter else {},
            "use_ai": body.use_ai, "token_budget": body.token_budget}


@router.post("/jobs/estimate")
def estimate(body: JobScope, db: Session = Depends(get_db), _: User = Depends(require_permission("remediation:propose"))):
    return jobs.estimate(db, _scope(body))


@router.post("/jobs", status_code=201)
def start_job(body: JobScope, request: Request, db: Session = Depends(get_db),
              user: User = Depends(require_permission("remediation:propose"))):
    try:
        job = jobs.start(db, _scope(body), user.email, body.lang)
    except jobs.JobError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    audit.record(db, user, "ai.job_start", "ai_job", job.id,
                 {"resources": job.total, "use_ai": bool(job.use_ai), "budget": job.token_budget}, client_ip(request))
    return jobs.job_to_dict(job)


@router.get("/jobs", dependencies=[Depends(require_permission("remediation:read"))])
def list_jobs(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    return [jobs.job_to_dict(j) for j in db.query(AIJob).order_by(AIJob.started_at.desc()).limit(limit)]


@router.get("/jobs/active")
def active_job(db: Session = Depends(get_db), user: User = Depends(require_permission("remediation:read"))):
    j = db.query(AIJob).filter(AIJob.created_by == user.email, AIJob.status == "running") \
        .order_by(AIJob.started_at.desc()).first()
    return jobs.job_to_dict(j) if j else None


@router.get("/jobs/{job_id}", dependencies=[Depends(require_permission("remediation:read"))])
def get_job(job_id: str, db: Session = Depends(get_db)):
    return jobs.job_to_dict(get_or_404(db, AIJob, job_id, "Job"))


def _snapshot(job_id: str) -> dict | None:
    with SessionLocal() as db:
        j = db.get(AIJob, job_id)
        return jobs.job_to_dict(j) if j else None


@router.get("/jobs/{job_id}/events", dependencies=[Depends(require_permission("remediation:read"))])
async def job_events(job_id: str, request: Request):
    async def gen():
        last = None
        ticks = 0
        while not await request.is_disconnected():
            snap = await asyncio.to_thread(_snapshot, job_id)
            if snap is None:
                yield sse("error", {"detail": "Job not found."})
                return
            if snap["updated_at"] != last or snap["status"] in jobs.TERMINAL:
                last = snap["updated_at"]
                yield sse("progress", snap)
            if snap["status"] in jobs.TERMINAL:
                yield sse("end", {"status": snap["status"]})
                return
            ticks += 1
            if ticks % 15 == 0:
                yield ": ping\n\n"
            await asyncio.sleep(1)
    return _stream(gen())


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_permission("remediation:propose"))):
    job = get_or_404(db, AIJob, job_id, "Job")
    if job.created_by != user.email and not user.has_permission("settings:write"):
        raise HTTPException(status_code=403, detail="Only the author or an administrator can cancel this job.")
    try:
        jobs.cancel(db, job)
    except jobs.JobError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    audit.record(db, user, "ai.job_cancel", "ai_job", job.id, {}, client_ip(request))
    return jobs.job_to_dict(job)


# ── Copilot & streamed assists ─────────────────────────────────────────────

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class CopilotIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)
    context: dict[str, str] = Field(default_factory=dict, max_length=10)
    lang: Lang = "fr"


@router.post("/copilot")
def chat(body: CopilotIn, user: User = Depends(require_permission("assistant:use"))):
    ctx = {k[:40]: v[:300] for k, v in body.context.items()}
    return _stream(copilot.stream([m.model_dump() for m in body.messages], ctx, perms=_perms(user),
                                  actor=user.email, lang=body.lang))


def _plan(db: Session, plan_id: str, user: User) -> CopilotPlan:
    plan = get_or_404(db, CopilotPlan, plan_id, "Plan")
    if plan.created_by != user.email:
        raise HTTPException(status_code=404, detail="Plan not found.")
    return plan


def _plan_error(e: copilot_plans.PlanError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.detail)


@router.get("/plans/{plan_id}")
def get_plan(plan_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("assistant:use"))):
    return copilot_plans.plan_to_dict(db, _plan(db, plan_id, user))


class PlanApplyIn(BaseModel):
    mode: Literal["apply", "propose"] = "apply"
    exclude: list[str] = Field(default_factory=list, max_length=copilot_plans.MAX_PLAN)
    confirm: str = Field(default="", max_length=32)


@router.post("/plans/{plan_id}/apply")
def apply_plan(plan_id: str, body: PlanApplyIn, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_permission("assistant:use"))):
    plan = _plan(db, plan_id, user)
    try:
        copilot_plans.apply_plan(db, plan, user, body.mode, body.exclude, client_ip(request), body.confirm)
    except copilot_plans.PlanError as e:
        raise _plan_error(e)
    return copilot_plans.plan_to_dict(db, plan)


@router.post("/plans/{plan_id}/cancel")
def cancel_plan(plan_id: str, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_permission("assistant:use"))):
    plan = _plan(db, plan_id, user)
    try:
        copilot_plans.cancel_plan(db, plan, user)
    except copilot_plans.PlanError as e:
        raise _plan_error(e)
    audit.record(db, user, "copilot.plan_cancel", "copilot_plan", plan.id, {"title": plan.title}, client_ip(request))
    return copilot_plans.plan_to_dict(db, plan)


@router.post("/briefing")
def briefing(refresh: bool = False, lang: Lang = "fr", user: User = Depends(require_permission("assistant:use"))):
    if not (user.has_permission("inventory:read") and user.has_permission("reports:read")):
        raise HTTPException(status_code=403, detail="Permissions 'inventory:read' and 'reports:read' required.")
    return _stream(assist.briefing(user.email, lang, refresh))


@router.post("/regressions/{event_id}/explain")
def explain(event_id: str, lang: Lang = "fr", user: User = Depends(require_permission("assistant:use"))):
    if not user.has_permission("reports:read"):
        raise HTTPException(status_code=403, detail="Permission 'reports:read' required.")
    return _stream(assist.explain_regression(event_id, user.email, lang))


@router.post("/dimensions/{dim_id}/description")
def dimension_description(dim_id: str, lang: Lang = "fr", user: User = Depends(require_permission("taxonomy:write"))):
    return _stream(assist.dimension_description(dim_id, user.email, lang))


class ValueDescIn(BaseModel):
    values: list[str] = Field(default_factory=list, max_length=40)
    lang: Lang = "fr"


def _assist_call(fn, *args):
    try:
        return fn(*args)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except llm.AIUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Model error: {str(e)[:300]}")


@router.post("/dimensions/{dim_id}/value-descriptions")
def value_descriptions(dim_id: str, body: ValueDescIn, db: Session = Depends(get_db),
                       user: User = Depends(require_permission("taxonomy:write"))):
    get_or_404(db, TagDimension, dim_id, "Dimension")
    return {"items": _assist_call(assist.value_descriptions, dim_id, [v[:256] for v in body.values], user.email, body.lang)}


@router.post("/dimensions/{dim_id}/format")
def propose_format(dim_id: str, lang: Lang = "fr", db: Session = Depends(get_db),
                   user: User = Depends(require_permission("taxonomy:write"))):
    get_or_404(db, TagDimension, dim_id, "Dimension")
    return _assist_call(assist.propose_format, dim_id, user.email, lang)
