"""Batch AI analysis jobs: one or all resources, live progress, token budget, cancellation."""
from __future__ import annotations

import json
import logging
import random
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models.ai import AIJob
from ..models.inventory import Resource
from ..services.report_service import iso
from ..services.settings_service import get_ai_config
from . import engine as eng
from . import llm, redact, trace

log = logging.getLogger(__name__)

MAX_RESOURCES = 20_000
CHUNK = 200
AI_WORKERS = 3
EST_TOKENS_PER_RESOURCE = 320  # resource block + output, system prompt cached after the first batch
LOG_MAX = 50
TERMINAL = ("success", "cancelled", "budget", "failed")

_CANCEL: dict[str, threading.Event] = {}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JobError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


def job_to_dict(j: AIJob) -> dict:
    return {
        "id": j.id, "status": j.status, "scope": json.loads(j.scope_json or "{}"), "use_ai": bool(j.use_ai),
        "total": j.total, "processed": j.processed, "stages": j.stages, "suggestions": j.suggestions,
        "confidence": json.loads(j.confidence_json or "{}"), "proposals_created": j.proposals_created,
        "token_budget": j.token_budget, "tokens_in": j.tokens_in, "tokens_out": j.tokens_out,
        "tokens_saved": j.tokens_saved, "ai_skipped": j.ai_skipped, "log": j.log, "error": j.error,
        "created_by": j.created_by, "started_at": iso(j.started_at), "updated_at": iso(j.updated_at),
        "finished_at": iso(j.finished_at),
    }


def _values(v) -> list[str]:
    return [x for x in ([v] if isinstance(v, str) else v or []) if x]


def resolve_ids(db: Session, scope: dict) -> list[str]:
    from ..routers.inventory import filter_resources

    if scope.get("resource_ids"):
        ids = [i for (i,) in db.query(Resource.id).filter(Resource.id.in_(scope["resource_ids"][:MAX_RESOURCES]),
                                                         Resource.deleted_at.is_(None))]
        return ids
    f = scope.get("filter") or {}
    q = filter_resources(db, f.get("search", ""), f.get("account_id", ""), f.get("region", ""), f.get("service", ""),
                         f.get("resource_type", ""), False, f.get("violated_key", ""), False, False)
    return [i for (i,) in q.with_entities(Resource.id).order_by(Resource.score.asc()).limit(MAX_RESOURCES)]


def estimate(db: Session, scope: dict) -> dict:
    """Run stages 1-2 on a sample to predict how much the LLM will be needed."""
    ids = resolve_ids(db, scope)
    sample_ids = ids if len(ids) <= 300 else random.Random(7).sample(ids, 300)
    e = eng.Engine(db, use_ai=False)
    local_keys = ai_keys = ai_res = 0
    for res in db.query(Resource).filter(Resource.id.in_(sample_ids)) if sample_ids else []:
        sugg, pending, _ev = e.local(res)
        local_keys += sum(1 for s in sugg if s.op == "set")
        if pending:
            ai_res += 1
            ai_keys += len(pending.keys)
    ratio = len(ids) / len(sample_ids) if sample_ids else 0
    ai_resources = round(ai_res * ratio)
    cfg = get_ai_config(db)
    system_tokens = len(e.system_prompt()) // 4 if ai_resources else 0
    tokens = ai_resources * EST_TOKENS_PER_RESOURCE + system_tokens
    return {
        "resources": len(ids), "local_keys": round(local_keys * ratio), "ai_resources": ai_resources,
        "ai_keys": round(ai_keys * ratio), "tokens_estimate": tokens, "sampled": len(sample_ids) < len(ids),
        "ai_enabled": llm.is_enabled(db), "job_token_budget": cfg.job_token_budget,
        "remaining_today": llm.remaining_today(db),
    }


def new_job(db: Session, scope: dict, total: int, use_ai: bool, budget: int, actor: str) -> AIJob:
    job = AIJob(status="running", scope_json=json.dumps(scope), use_ai=int(use_ai), total=total, token_budget=budget,
                created_by=actor,
                stages_json=json.dumps({"rule": 0, "neighbour": 0, "ai": 0, "none": 0, "ai_batches": 0, "ai_batches_total": 0}),
                confidence_json=json.dumps({"high": 0, "medium": 0, "low": 0}))
    db.add(job)
    db.commit()
    return job


def available_budget(db: Session) -> int:
    """Today's remaining tokens minus what running jobs may still spend."""
    reserved = sum(max(0, j.token_budget - j.tokens_in - j.tokens_out)
                   for j in db.query(AIJob).filter(AIJob.status == "running", AIJob.use_ai == 1))
    return max(0, llm.remaining_today(db) - reserved)


def start(db: Session, scope: dict, actor: str, lang: str) -> AIJob:
    running = db.query(AIJob).filter(AIJob.created_by == actor, AIJob.status == "running").first()
    if running:
        raise JobError(409, f"An analysis is already running ({running.id}).")
    ids = resolve_ids(db, scope)
    if not ids:
        raise JobError(422, "No resource in scope.")
    use_ai = bool(scope.get("use_ai", True)) and llm.is_enabled(db)
    cfg = get_ai_config(db)
    budget = min(int(scope.get("token_budget") or cfg.job_token_budget), cfg.job_token_budget,
                 available_budget(db)) if use_ai else 0
    job = new_job(db, {k: v for k, v in scope.items() if k != "resource_ids"} | {"count": len(ids)},
                  len(ids), use_ai, budget, actor)
    f = scope.get("filter") or {}
    # A hand-picked selection or a truncated list does not describe a whole scope: nothing else is superseded.
    supersede_scope = None if scope.get("resource_ids") or len(ids) >= MAX_RESOURCES else {
        "account_ids": _values(f.get("account_id")), "resource_types": _values(f.get("resource_type")),
        "region": f.get("region", ""), "service": f.get("service", ""), "search": f.get("search", ""),
        "keys": _values(f.get("violated_key")),
    }
    _CANCEL[job.id] = threading.Event()
    threading.Thread(target=_run_safe, args=(job.id, ids, use_ai, lang, actor, supersede_scope), name=f"ai-job-{job.id[:8]}",
                     daemon=True).start()
    return job


def cancel(db: Session, job: AIJob) -> AIJob:
    if job.status != "running":
        raise JobError(409, f"Job is {job.status}.")
    ev = _CANCEL.get(job.id)
    if ev is None:  # orphan (process restarted)
        job.status, job.finished_at = "cancelled", utcnow()
        db.commit()
    else:
        ev.set()
    return job


def recover_interrupted(db: Session) -> int:
    n = db.query(AIJob).filter(AIJob.status == "running").update(
        {"status": "failed", "error": "Interrupted by a restart.", "finished_at": utcnow()})
    db.commit()
    return n


class _State:
    def __init__(self, job: AIJob):
        self.stages = job.stages
        self.conf = {"high": 0, "medium": 0, "low": 0}
        self.log: list[dict] = []
        self.processed = self.suggestions = self.proposals = self.saved = self.ai_skipped = 0
        self.tracer: trace.Tracer | None = None

    def note(self, kind: str, **data) -> None:
        self.log.append({"at": utcnow().isoformat(), "kind": kind, **data})
        self.log = self.log[-LOG_MAX:]


def _flush(db: Session, job_id: str, st: _State, meter: llm.TokenMeter, **extra) -> None:
    db.query(AIJob).filter(AIJob.id == job_id).update({
        "processed": st.processed, "stages_json": json.dumps(st.stages), "suggestions": st.suggestions,
        "confidence_json": json.dumps(st.conf), "proposals_created": st.proposals, "tokens_in": meter.input + meter.cache_write,
        "tokens_out": meter.output, "tokens_saved": st.saved, "ai_skipped": st.ai_skipped,
        "log_json": json.dumps(st.log), "updated_at": utcnow(), **extra,
    })
    db.commit()
    if st.tracer is not None:
        st.tracer.flush(db)


def _run_safe(job_id: str, ids: list[str], use_ai: bool, lang: str, actor: str, supersede_scope: dict | None = None) -> None:
    db = SessionLocal()
    try:
        analyze(db, job_id, ids, use_ai, lang, actor, supersede_scope=supersede_scope)
    except Exception as e:  # noqa: BLE001
        log.exception("AI job %s failed", job_id)
        db.rollback()
        db.query(AIJob).filter(AIJob.id == job_id).update(
            {"status": "failed", "error": str(e)[:500], "finished_at": utcnow(), "updated_at": utcnow()})
        db.commit()
    finally:
        _CANCEL.pop(job_id, None)
        db.close()


def analyze(db: Session, job_id: str, ids: list[str], use_ai: bool, lang: str, actor: str, *,
            agent_run_id: str | None = None, protected_keys: list[str] | None = None,
            on_proposal=None, use_neighbours: bool = True, only_keys: list[str] | None = None, skills=None,
            supersede_scope: dict | None = None, tracer: trace.Tracer | None = None) -> dict:
    """Shared by jobs and agents. Returns final counters. supersede_scope: when the analysis covered its whole
    scope, older pending proposals in that scope are superseded (latest analysis = source of truth)."""
    job = db.get(AIJob, job_id)
    st = _State(job)
    trace.purge(db)
    st.tracer = tracer or trace.Tracer(job_id=job_id)
    meter = llm.TokenMeter(job.token_budget)
    cancel_ev = _CANCEL.get(job_id) or threading.Event()
    e = eng.Engine(db, use_ai=use_ai, lang=lang, use_neighbours=use_neighbours, only_keys=only_keys, skills=skills)
    e.tracer = st.tracer
    ai_on = e.use_ai and job.token_budget > 0
    if ai_on:
        try:
            e.prepare_ai()
        except llm.AIUnavailable as ex:
            ai_on = False
            st.note("ai_off", reason=str(ex))
    final = "success"
    meta = {"model": get_ai_config(db).model_id if ai_on else None}
    e.model_id = meta["model"]
    next_i = len(ids)
    asked: dict[str, list[str]] = {}

    def save(res: Resource, sugg: list[eng.Suggestion]) -> bool:
        """Create the proposal of one resource and trace the outcome (what was found, what stayed unresolved)."""
        prop = eng.save_proposal(db, res, sugg, actor, job_id=job_id, agent_run_id=agent_run_id, meta=meta,
                                 protected_keys=protected_keys) if sugg else None
        if prop is not None:
            db.flush()
        found_keys = {s.key for s in sugg if s.op == "set"}
        st.tracer.add("proposal", "proposal.save", status="ok" if prop else "none", resource_id=res.id,
                      name=res.name, type=res.resource_type, proposal_id=prop.id if prop else None,
                      confidence=prop.confidence if prop else None,
                      sources=sorted({s.source for s in sugg if s.op == "set"}),
                      unresolved=[k for k in asked.get(res.id, []) if k not in found_keys],
                      reason="" if prop else ("protected keys only" if sugg else "no stage found a value"),
                      changes=[{"op": s.op, "key": s.key, "from": redact.tag_value(s.key, s.current, e.sensitive),
                                "to": redact.tag_value(s.key, s.value, e.sensitive), "source": s.source, "kind": s.kind,
                                "confidence": s.confidence, "evidence": s.evidence[:3]} for s in sugg])
        if prop is not None:
            st.proposals += 1
            if on_proposal:
                on_proposal(prop)
        return prop is not None

    for start_i in range(0, len(ids), CHUNK):
        if cancel_ev.is_set():
            final = "cancelled"
            st.note("cancelled")
            break
        chunk = ids[start_i:start_i + CHUNK]
        resources = {r.id: r for r in db.query(Resource).filter(Resource.id.in_(chunk))}
        found: dict[str, list[eng.Suggestion]] = {}
        pending: list[eng.Pending] = []
        for rid in chunk:
            res = resources.get(rid)
            if res is None:
                continue
            sugg, pend, _ev = e.local(res)
            found[rid] = sugg
            st.saved += eng.saved_tokens(sugg)
            if pend:
                pending.append(pend)
                asked[rid] = pend.keys
        st.note("local", resources=len(resources), pending=len(pending))

        if pending and ai_on and not meter.exhausted():
            batches = [pending[i:i + eng.AI_BATCH] for i in range(0, len(pending), eng.AI_BATCH)]
            st.stages["ai_batches_total"] += len(batches)
            _flush(db, job_id, st, meter)
            with ThreadPoolExecutor(max_workers=AI_WORKERS) as pool:
                queue = list(batches)
                inflight: dict = {}
                while queue or inflight:
                    # Submit within the budget, counting what in-flight batches may still consume.
                    while queue and len(inflight) < AI_WORKERS:
                        b = queue.pop(0)
                        reserve = EST_TOKENS_PER_RESOURCE * (len(b) + sum(len(x) for x in inflight.values()))
                        if cancel_ev.is_set() or meter.exhausted(reserve=reserve):
                            skipped = len(b) + sum(len(x) for x in queue)
                            st.ai_skipped += skipped
                            st.tracer.add("llm", "llm.skip", status="skipped", resources=skipped,
                                          reason="cancelled" if cancel_ev.is_set() else "token budget reached",
                                          used=meter.used, budget=meter.budget)
                            queue.clear()
                            break
                        inflight[pool.submit(e.ai_batch, b)] = b
                    if not inflight:
                        break
                    fut = next(as_completed(inflight))
                    b = inflight.pop(fut)
                    try:
                        out, usage = fut.result()
                    except Exception as ex:  # noqa: BLE001
                        log.warning("AI batch failed: %s", ex)
                        st.note("ai_error", error=str(ex)[:200])
                        st.ai_skipped += len(b)
                        continue
                    meter.add(usage)
                    st.stages["ai_batches"] += 1
                    for rid, items in out.items():
                        found.setdefault(rid, []).extend(items)
                    st.note("ai_batch", resources=len(b), tokens=usage["input"] + usage["output"] + usage.get("cache_write", 0))
            if meter.exhausted():
                final = "budget"
        elif pending:
            st.ai_skipped += len(pending) if use_ai else 0
            st.tracer.add("llm", "llm.skip", status="skipped", resources=len(pending),
                          reason="AI off for this engine" if not use_ai else "AI unavailable or budget exhausted")

        for rid in chunk:
            res = resources.get(rid)
            if res is None:
                continue
            st.processed += 1
            sugg = found.get(rid, [])
            sugg = sugg + e.fallbacks(res, sugg)
            sets = [s for s in sugg if s.op == "set"]
            if not sets:
                st.stages["none"] += 1
            for s in sets:
                st.stages[s.source] = st.stages.get(s.source, 0) + 1
                st.conf[eng.confidence_band(s.confidence)] += 1
            st.suggestions += len(sets)
            save(res, sugg)
        db.commit()
        _flush(db, job_id, st, meter)
        if final == "budget":
            st.note("budget", used=meter.used, budget=meter.budget)
            next_i = start_i + CHUNK
            break

    if final == "budget" and next_i < len(ids):
        # Finish remaining resources with stages 1-2 only.
        for start_i in range(next_i, len(ids), CHUNK):
            if cancel_ev.is_set():
                final = "cancelled"
                break
            chunk = ids[start_i:start_i + CHUNK]
            for res in db.query(Resource).filter(Resource.id.in_(chunk)):
                sugg, pend, _ev = e.local(res)
                sugg = sugg + e.fallbacks(res, sugg)
                st.processed += 1
                st.saved += eng.saved_tokens(sugg)
                st.ai_skipped += 1 if pend else 0
                if pend:
                    asked[res.id] = pend.keys
                sets = [s for s in sugg if s.op == "set"]
                st.stages["none"] += 0 if sets else 1
                for s in sets:
                    st.stages[s.source] = st.stages.get(s.source, 0) + 1
                    st.conf[eng.confidence_band(s.confidence)] += 1
                st.suggestions += len(sets)
                save(res, sugg)
            db.commit()
            _flush(db, job_id, st, meter)

    if meter.used:
        llm.record(db, "agent" if agent_run_id else "job", {"input": meter.input, "output": meter.output,
                                                            "cache_read": meter.cache_read, "cache_write": meter.cache_write},
                   actor, job_id, st.saved)
    superseded = 0
    if supersede_scope is not None and final in ("success", "budget"):
        from ..services.evaluation import supersede_previous_analyses

        superseded = supersede_previous_analyses(db, job_id, job.started_at, supersede_scope)
        db.commit()
        if superseded:
            st.note("superseded", count=superseded)
    st.note("done", status=final)
    _flush(db, job_id, st, meter, status=final, finished_at=utcnow())
    return {"status": final, "processed": st.processed, "proposals": st.proposals, "suggestions": st.suggestions,
            "stages": st.stages, "tokens": meter.used, "saved": st.saved, "superseded": superseded}
