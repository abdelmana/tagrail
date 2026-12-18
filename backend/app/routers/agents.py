"""Autonomous compliance agents: configuration, on-demand runs, run history."""
from __future__ import annotations

import json
import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import scheduler
from ..core.rbac import require_permission
from ..database import get_db
from ..models.agent import Agent, AgentRun, AgentSkill
from ..models.ai import AIJob
from ..models.inventory import ScanRun
from ..models.user import User
from ..ai import jobs as ai_jobs, llm, skill_compiler
from ..services import agent_room, agent_service, audit, report_service, skill_service, trace_service
from ..services.report_service import iso
from ..services.skills import SkillError, compile_spec, normalize_spec
from ..services.taxonomy_service import load_taxonomy
from ._common import client_ip, get_or_404

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/agents", tags=["Agents"])


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=2000)
    enabled: bool = True
    mode: Literal["observe", "propose", "autopilot"] = "propose"
    schedule_cron: Optional[str] = Field(default=None, max_length=64)
    account_ids: list[str] = Field(default_factory=list, max_length=500)
    resource_types: list[str] = Field(default_factory=list, max_length=100)
    use_ai: bool = True
    engine: Literal["rules", "neighbour", "full"] = "full"
    token_budget: int = Field(default=100_000, ge=1000, le=10_000_000)
    min_confidence: float = Field(default=0.9, ge=0.5, le=1.0)
    max_changes_per_run: int = Field(default=50, ge=1, le=1000)
    protected_keys: list[str] = Field(default_factory=list, max_length=100)
    target_keys: list[str] = Field(default_factory=list, max_length=100)
    allow_overwrite: bool = False
    dry_run: bool = False
    notify: bool = True


class RunIn(BaseModel):
    """One-off overrides for a single run (the agent configuration is not modified)."""
    mode: Optional[Literal["observe", "propose", "autopilot"]] = None
    target_keys: Optional[list[str]] = Field(default=None, max_length=100)
    min_confidence: Optional[float] = Field(default=None, ge=0.5, le=1.0)
    max_changes_per_run: Optional[int] = Field(default=None, ge=1, le=5000)
    dry_run: Optional[bool] = None
    allow_overwrite: Optional[bool] = None
    skip_scan: Optional[bool] = None


def run_to_dict(r: AgentRun, db: Session | None = None) -> dict:
    out = {
        "id": r.id, "agent_id": r.agent_id, "trigger": r.trigger, "triggered_by": r.triggered_by,
        "status": r.status, "started_at": iso(r.started_at), "finished_at": iso(r.finished_at),
        "scan_id": r.scan_id, "findings": r.findings, "proposals_created": r.proposals_created,
        "auto_applied": r.auto_applied, "failed": r.failed, "summary": r.summary, "steps": r.steps,
        "params": r.params, "progress": r.progress,
    }
    if db is not None:
        # Live view: scan and AI-job counters are owned by their own records.
        scan = db.get(ScanRun, r.scan_id) if r.scan_id else None
        job_id = (r.progress.get("propose") or {}).get("job_id")
        job = db.get(AIJob, job_id) if job_id else None
        out["live"] = {
            "scan": {**report_service.progress_lite(scan), "status": scan.status} if scan else None,
            "job": ai_jobs.job_to_dict(job) if job else None,
        }
    return out


def agent_to_dict(a: Agent, last_run: AgentRun | None = None, skills: int = 0) -> dict:
    return {
        "id": a.id, "name": a.name, "description": a.description, "enabled": a.enabled, "mode": a.mode,
        "schedule_cron": a.schedule_cron, "account_ids": a.account_ids, "resource_types": a.resource_types,
        "use_ai": a.engine == "full", "engine": a.engine, "token_budget": a.token_budget,
        "min_confidence": a.min_confidence, "max_changes_per_run": a.max_changes_per_run,
        "protected_keys": a.protected_keys, "target_keys": a.target_keys, "allow_overwrite": a.allow_overwrite, "dry_run": a.dry_run,
        "notify": a.notify, "last_run_at": iso(a.last_run_at), "created_by": a.created_by,
        "running": agent_service.is_running(a.id), "skills": skills,
        "last_run": run_to_dict(last_run) if last_run else None,
    }


def _apply(db: Session, a: Agent, body: AgentIn, user: User) -> None:
    if body.schedule_cron:
        try:
            scheduler.validate_cron(body.schedule_cron)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"Invalid cron expression: {e}")
    if body.mode == "autopilot" and not body.dry_run and not user.has_permission("remediation:apply"):
        raise HTTPException(status_code=403, detail="Autopilot requires the 'remediation:apply' permission.")
    a.name, a.description, a.enabled, a.mode = body.name, body.description, body.enabled, body.mode
    a.schedule_cron = body.schedule_cron or None
    a.account_ids_json = json.dumps(body.account_ids)
    a.resource_types_json = json.dumps([t.lower() for t in body.resource_types])
    a.engine, a.token_budget, a.use_ai = body.engine, body.token_budget, body.engine == "full"
    a.min_confidence, a.max_changes_per_run = body.min_confidence, body.max_changes_per_run
    a.protected_keys_json = json.dumps(body.protected_keys)
    a.target_keys_json = json.dumps(list(dict.fromkeys(k.strip() for k in body.target_keys if k.strip())))
    a.allow_overwrite, a.dry_run, a.notify = body.allow_overwrite, body.dry_run, body.notify


def _last_runs(db: Session, ids: list[str]) -> dict[str, AgentRun]:
    out: dict[str, AgentRun] = {}
    for r in db.query(AgentRun).filter(AgentRun.agent_id.in_(ids)).order_by(AgentRun.started_at.desc()).limit(500):
        out.setdefault(r.agent_id, r)
    return out


@router.get("", dependencies=[Depends(require_permission("agents:read"))])
def list_agents(db: Session = Depends(get_db)):
    agents = db.query(Agent).order_by(Agent.created_at).all()
    last = _last_runs(db, [a.id for a in agents]) if agents else {}
    counts = dict(db.query(AgentSkill.agent_id, func.count(AgentSkill.id))
                  .filter(AgentSkill.enabled.is_(True)).group_by(AgentSkill.agent_id).all())
    return [agent_to_dict(a, last.get(a.id), counts.get(a.id, 0)) for a in agents]


@router.post("", status_code=201)
def create_agent(body: AgentIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("agents:write"))):
    a = Agent(created_by=user.email)
    _apply(db, a, body, user)
    db.add(a)
    db.commit()
    scheduler.reload_jobs(db)
    audit.record(db, user, "agent.create", "agent", a.id, {"name": a.name, "mode": a.mode}, client_ip(request))
    return agent_to_dict(a)


@router.put("/{agent_id}")
def update_agent(agent_id: str, body: AgentIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("agents:write"))):
    a = get_or_404(db, Agent, agent_id, "Agent")
    previous_mode = a.mode
    _apply(db, a, body, user)
    db.commit()
    scheduler.reload_jobs(db)
    audit.record(db, user, "agent.update", "agent", a.id,
                 {"name": a.name, "mode": a.mode, "previous_mode": previous_mode}, client_ip(request))
    return agent_to_dict(a)


@router.delete("/{agent_id}")
def delete_agent(agent_id: str, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("agents:write"))):
    a = get_or_404(db, Agent, agent_id, "Agent")
    name = a.name
    db.delete(a)
    db.commit()
    scheduler.reload_jobs(db)
    audit.record(db, user, "agent.delete", "agent", agent_id, {"name": name}, client_ip(request))
    return {"message": "Agent deleted."}


@router.post("/{agent_id}/run", status_code=202)
def run_agent(agent_id: str, request: Request, body: Optional[RunIn] = None, db: Session = Depends(get_db),
              user: User = Depends(require_permission("agents:run"))):
    a = get_or_404(db, Agent, agent_id, "Agent")
    overrides = body.model_dump(exclude_none=True) if body else {}
    params = agent_service.effective_params(a, overrides)
    if params["mode"] == "autopilot" and not params["dry_run"] and not user.has_permission("remediation:apply"):
        raise HTTPException(status_code=403, detail="Autopilot requires the 'remediation:apply' permission.")
    try:
        run = agent_service.start_agent(db, a, "manual", user.email, overrides)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    audit.record(db, user, "agent.run", "agent", a.id, {"run_id": run.id, "overrides": overrides}, client_ip(request))
    return run_to_dict(run)


@router.post("/{agent_id}/fire")
def fire_agent(agent_id: str, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_permission("agents:write"))):
    """Disable the agent (no more scheduled runs); its history and skills are kept."""
    return _set_enabled(db, get_or_404(db, Agent, agent_id, "Agent"), False, user, request)


@router.post("/{agent_id}/rehire")
def rehire_agent(agent_id: str, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("agents:write"))):
    return _set_enabled(db, get_or_404(db, Agent, agent_id, "Agent"), True, user, request)


def _set_enabled(db: Session, a: Agent, enabled: bool, user: User, request: Request) -> dict:
    if not enabled and agent_service.is_running(a.id):
        raise HTTPException(status_code=409, detail="This agent is working right now: wait for the end of its run.")
    if a.enabled != enabled:
        a.enabled = enabled
        db.commit()
        scheduler.reload_jobs(db)
        audit.record(db, user, "agent.rehire" if enabled else "agent.fire", "agent", a.id, {"name": a.name}, client_ip(request))
    return agent_to_dict(a)


@router.post("/{agent_id}/preview", dependencies=[Depends(require_permission("agents:read"))])
def preview_run(agent_id: str, body: Optional[RunIn] = None, db: Session = Depends(get_db)):
    a = get_or_404(db, Agent, agent_id, "Agent")
    return agent_service.preview(db, a, body.model_dump(exclude_none=True) if body else {})


@router.get("/room", dependencies=[Depends(require_permission("agents:read"))])
def room(db: Session = Depends(get_db)):
    """Live snapshot of every agent for the virtual room (polled by the room page and the shell dock)."""
    return agent_room.snapshot(db)


@router.get("/runs", dependencies=[Depends(require_permission("agents:read"))])
def recent_runs(limit: int = Query(30, ge=1, le=200), agent_id: str = "", db: Session = Depends(get_db)):
    q = db.query(AgentRun)
    if agent_id:
        q = q.filter(AgentRun.agent_id == agent_id)
    return [run_to_dict(r) for r in q.order_by(AgentRun.started_at.desc()).limit(limit)]


@router.get("/runs/{run_id}", dependencies=[Depends(require_permission("agents:read"))])
def get_run(run_id: str, db: Session = Depends(get_db)):
    return run_to_dict(get_or_404(db, AgentRun, run_id, "Run"), db)


@router.get("/runs/{run_id}/trace", dependencies=[Depends(require_permission("agents:read"))])
def run_trace(run_id: str, phase: str = Query("", max_length=16), status: str = Query("", max_length=16),
              name: str = Query("", max_length=128), batch: Optional[int] = None, q: str = Query("", max_length=200),
              offset: int = Query(0, ge=0), limit: int = Query(200, ge=0, le=500), db: Session = Depends(get_db)):
    """Real execution trace of a run: summary per phase and the spans (tool calls, LLM calls, validations, applies)."""
    run = get_or_404(db, AgentRun, run_id, "Run")
    out = {"summary": trace_service.summary(db, run)}
    if limit:
        out |= trace_service.spans(db, run, phase=phase, status=status, name=name, batch=batch, q=q, offset=offset, limit=limit)
    return out


@router.get("/runs/{run_id}/trace/resources", dependencies=[Depends(require_permission("agents:read"))])
def run_trace_resources(run_id: str, outcome: str = Query("", max_length=16),
                        q: str = Query("", max_length=200), offset: int = Query(0, ge=0),
                        limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)):
    run = get_or_404(db, AgentRun, run_id, "Run")
    return trace_service.resources(db, run, outcome=outcome, q=q, offset=offset, limit=limit)


@router.get("/runs/{run_id}/trace/resources/{resource_id}", dependencies=[Depends(require_permission("agents:read"))])
def run_trace_resource(run_id: str, resource_id: str, db: Session = Depends(get_db)):
    run = get_or_404(db, AgentRun, run_id, "Run")
    return trace_service.resource_path(db, run, resource_id)


# ── Business skills ───────────────────────────────────────────────────────────────

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class SkillIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=4000)
    spec: dict
    enabled: bool = True
    auto_apply: bool = False
    chat: list[ChatMessage] = Field(default_factory=list, max_length=60)


class SkillSpecIn(BaseModel):
    spec: dict


class SkillAssistIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=60)
    draft: Optional[dict] = None
    lang: Literal["fr", "en"] = "fr"


def skill_to_dict(s: AgentSkill) -> dict:
    return {"id": s.id, "agent_id": s.agent_id, "name": s.name, "description": s.description, "spec": s.spec,
            "enabled": s.enabled, "auto_apply": s.auto_apply, "chat": s.chat, "stats": s.stats,
            "created_by": s.created_by, "created_at": iso(s.created_at), "updated_at": iso(s.updated_at)}


def _compiled(db: Session, agent: Agent, spec: dict, name: str = "draft"):
    try:
        normalized = normalize_spec(spec)
        return normalized, compile_spec(normalized, name=name, tax=load_taxonomy(db))
    except SkillError as e:
        raise HTTPException(status_code=422, detail={"message": "Invalid skill.", "errors": e.errors})


def _save_skill(db: Session, agent: Agent, s: AgentSkill, body: SkillIn, user: User) -> None:
    if body.auto_apply and not user.has_permission("remediation:apply"):
        raise HTTPException(status_code=403, detail="Auto-apply requires the 'remediation:apply' permission.")
    spec, compiled = _compiled(db, agent, body.spec, body.name)
    s.name, s.description, s.enabled, s.auto_apply = body.name.strip(), body.description.strip(), body.enabled, body.auto_apply
    s.spec_json = json.dumps(spec)
    s.chat_json = json.dumps([m.model_dump() for m in body.chat][-40:])
    s.stats_json = json.dumps(skill_service.preview(db, agent, compiled))


@router.get("/{agent_id}/skills", dependencies=[Depends(require_permission("agents:read"))])
def list_skills(agent_id: str, db: Session = Depends(get_db)):
    get_or_404(db, Agent, agent_id, "Agent")
    return [skill_to_dict(s) for s in db.query(AgentSkill).filter(AgentSkill.agent_id == agent_id).order_by(AgentSkill.created_at)]


@router.post("/{agent_id}/skills", status_code=201)
def create_skill(agent_id: str, body: SkillIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("agents:write"))):
    a = get_or_404(db, Agent, agent_id, "Agent")
    s = AgentSkill(agent_id=a.id, created_by=user.email)
    _save_skill(db, a, s, body, user)
    db.add(s)
    db.commit()
    audit.record(db, user, "agent.skill.create", "agent", a.id, {"skill": s.name, "skill_id": s.id, "auto_apply": s.auto_apply},
                 client_ip(request))
    return skill_to_dict(s)


@router.put("/{agent_id}/skills/{skill_id}")
def update_skill(agent_id: str, skill_id: str, body: SkillIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("agents:write"))):
    a = get_or_404(db, Agent, agent_id, "Agent")
    s = get_or_404(db, AgentSkill, skill_id, "Skill")
    if s.agent_id != a.id:
        raise HTTPException(status_code=404, detail="Skill not found.")
    _save_skill(db, a, s, body, user)
    db.commit()
    audit.record(db, user, "agent.skill.update", "agent", a.id,
                 {"skill": s.name, "skill_id": s.id, "enabled": s.enabled, "auto_apply": s.auto_apply}, client_ip(request))
    return skill_to_dict(s)


@router.delete("/{agent_id}/skills/{skill_id}")
def delete_skill(agent_id: str, skill_id: str, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("agents:write"))):
    s = get_or_404(db, AgentSkill, skill_id, "Skill")
    if s.agent_id != agent_id:
        raise HTTPException(status_code=404, detail="Skill not found.")
    name = s.name
    db.delete(s)
    db.commit()
    audit.record(db, user, "agent.skill.delete", "agent", agent_id, {"skill": name, "skill_id": skill_id}, client_ip(request))
    return {"message": "Skill deleted."}


@router.post("/{agent_id}/skills/preview", dependencies=[Depends(require_permission("agents:read"))])
def preview_skill(agent_id: str, body: SkillSpecIn, db: Session = Depends(get_db)):
    a = get_or_404(db, Agent, agent_id, "Agent")
    spec, compiled = _compiled(db, a, body.spec)
    return {"spec": spec, "preview": skill_service.preview(db, a, compiled)}


@router.post("/{agent_id}/skills/assist")
def assist_skill(agent_id: str, body: SkillAssistIn, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("agents:write"))):
    get_or_404(db, Agent, agent_id, "Agent")
    try:
        return skill_compiler.assist(agent_id, [m.model_dump() for m in body.messages], body.draft, user.email, body.lang)
    except llm.AIUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:  # noqa: BLE001
        log.warning("Skill assist failed: %s", e)
        raise HTTPException(status_code=502, detail=f"Model error: {str(e)[:300]}")
