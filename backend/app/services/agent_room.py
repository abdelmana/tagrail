"""Live snapshot of every agent for the virtual room: state, current work, reasoning flow, history, AI usage."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import scheduler
from ..ai import llm
from ..models.agent import Agent, AgentRun, AgentSkill
from ..models.ai import AIJob, AIUsage
from ..models.inventory import ScanRun
from . import agent_service
from .report_service import iso, progress_lite
from .settings_service import get_ai_config

HISTORY = 10
STEPS_TAIL = 20
FEED = 60
JOB_NOTES = ("ai_off", "budget", "superseded", "done")


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _duration_s(r: AgentRun) -> int | None:
    end = _aware(r.finished_at) or datetime.now(timezone.utc)
    start = _aware(r.started_at)
    return int((end - start).total_seconds()) if start else None


def state_of(agent: Agent, running: bool, run: AgentRun | None) -> tuple[str, str | None]:
    """(state, activity). state: working | waiting | error | sleeping | disabled."""
    if running and run is not None and run.status == "running":
        prog = run.progress
        phase = prog.get("phase") or "scan"
        if phase == "scan" and (prog.get("scan") or {}).get("joined"):
            return "waiting", "scanning"
        return "working", {"scan": "scanning", "analyse": "thinking", "propose": "thinking",
                           "apply": "applying", "report": "reporting"}.get(phase, "thinking")
    if not agent.enabled:
        return "disabled", None
    if run is not None and run.status == "failed":
        return "error", None
    return "sleeping", None


def _job_view(job: AIJob | None) -> dict | None:
    if job is None:
        return None
    return {
        "id": job.id, "status": job.status, "processed": job.processed, "total": job.total, "stages": job.stages,
        "confidence": json.loads(job.confidence_json or "{}"), "proposals": job.proposals_created,
        "tokens_in": job.tokens_in, "tokens_out": job.tokens_out, "tokens_saved": job.tokens_saved,
        "notes": [{"kind": e.get("kind"), **{k: v for k, v in e.items() if k in ("count", "reason", "status")}}
                  for e in job.log if e.get("kind") in JOB_NOTES],
    }


def _run_view(db: Session, r: AgentRun) -> dict:
    prog = r.progress
    scan = db.get(ScanRun, r.scan_id) if r.scan_id else None
    job_id = (prog.get("propose") or {}).get("job_id")
    return {
        "id": r.id, "status": r.status, "trigger": r.trigger, "triggered_by": r.triggered_by,
        "started_at": iso(r.started_at), "finished_at": iso(r.finished_at), "duration_s": _duration_s(r),
        "phase": prog.get("phase"), "progress": prog, "params": {k: r.params.get(k) for k in ("mode", "engine", "min_confidence",
                                                                                               "target_keys", "dry_run")},
        "findings": r.findings, "proposals_created": r.proposals_created, "auto_applied": r.auto_applied, "failed": r.failed,
        "summary": r.summary, "scan_run_id": r.scan_id,
        "scan": {**progress_lite(scan), "status": scan.status} if scan else None,
        "ai_job": _job_view(db.get(AIJob, job_id) if job_id else None),
    }


def _brief(r: AgentRun) -> dict:
    return {"id": r.id, "status": r.status, "trigger": r.trigger, "started_at": iso(r.started_at),
            "duration_s": _duration_s(r), "findings": r.findings, "proposals_created": r.proposals_created,
            "auto_applied": r.auto_applied, "failed": r.failed, "job_id": (r.progress.get("propose") or {}).get("job_id")}


def _usage_7d(db: Session, runs_by_agent: dict[str, list[AgentRun]], now: datetime) -> dict[str, list[dict]]:
    since = now - timedelta(days=6)
    days = [(since + timedelta(days=i)).date().isoformat() for i in range(7)]
    job_agent = {b["job_id"]: aid for aid, runs in runs_by_agent.items() for b in map(_brief, runs) if b["job_id"]}
    out = {aid: {d: {"day": d, "input": 0, "output": 0, "saved": 0} for d in days} for aid in runs_by_agent}
    if job_agent:
        rows = db.query(AIUsage.job_id, func.date(AIUsage.at), func.sum(AIUsage.input_tokens + AIUsage.cache_write_tokens),
                        func.sum(AIUsage.output_tokens), func.sum(AIUsage.saved_tokens)) \
            .filter(AIUsage.job_id.in_(list(job_agent)), AIUsage.at >= datetime.combine(since.date(), datetime.min.time(), timezone.utc)) \
            .group_by(AIUsage.job_id, func.date(AIUsage.at)).all()
        for job_id, day, tin, tout, saved in rows:
            cell = out[job_agent[job_id]].get(str(day))
            if cell:
                cell["input"] += int(tin or 0)
                cell["output"] += int(tout or 0)
                cell["saved"] += int(saved or 0)
    return {aid: list(v.values()) for aid, v in out.items()}


def snapshot(db: Session) -> dict:
    now = datetime.now(timezone.utc)
    agents = db.query(Agent).order_by(Agent.created_at).all()
    ids = [a.id for a in agents]
    runs_by_agent: dict[str, list[AgentRun]] = defaultdict(list)
    if ids:
        for r in db.query(AgentRun).filter(AgentRun.agent_id.in_(ids)).order_by(AgentRun.started_at.desc()).limit(50 * len(ids)):
            if len(runs_by_agent[r.agent_id]) < HISTORY:
                runs_by_agent[r.agent_id].append(r)
    skills = dict(db.query(AgentSkill.agent_id, func.count(AgentSkill.id))
                  .filter(AgentSkill.enabled.is_(True)).group_by(AgentSkill.agent_id).all())
    skill_names: dict[str, list[str]] = defaultdict(list)
    for aid, name in db.query(AgentSkill.agent_id, AgentSkill.name).filter(AgentSkill.enabled.is_(True)).order_by(AgentSkill.name):
        skill_names[aid].append(name)
    usage = _usage_7d(db, {a.id: runs_by_agent.get(a.id, []) for a in agents}, now)
    feed: list[dict] = []
    out = []
    for a in agents:
        runs = runs_by_agent.get(a.id, [])
        last = runs[0] if runs else None
        state, activity = state_of(a, agent_service.is_running(a.id), last)
        nxt = scheduler.next_run_at(f"agent-{a.id}") if a.enabled and a.schedule_cron else None
        for r in runs[:3]:
            feed += [{"agent_id": a.id, "agent": a.name, "run_id": r.id, **s} for s in r.steps]
        out.append({
            "id": a.id, "name": a.name, "description": a.description, "enabled": a.enabled, "mode": a.mode,
            "engine": a.engine, "schedule_cron": a.schedule_cron, "target_keys": a.target_keys,
            "min_confidence": a.min_confidence, "token_budget": a.token_budget, "skills": skills.get(a.id, 0),
            "skill_names": skill_names.get(a.id, []), "hired_at": iso(a.created_at), "hired_by": a.created_by,
            "accounts": len(a.account_ids), "state": state, "activity": activity,
            "next_run_at": iso(nxt), "last_run_at": iso(a.last_run_at),
            "run": _run_view(db, last) if last else None,
            "steps_tail": last.steps[-STEPS_TAIL:] if last else [],
            "history": [_brief(r) for r in runs], "usage_7d": usage.get(a.id, []),
        })
    feed.sort(key=lambda s: s.get("at") or "", reverse=True)
    cfg_budget = get_ai_config(db).daily_token_budget
    used = llm.used_today(db)
    return {
        "server_time": iso(now), "agents": out, "feed": feed[:FEED],
        "ai": {"enabled": llm.is_enabled(db), "budget": cfg_budget, "used": used, "remaining": max(0, cfg_budget - used)},
    }
