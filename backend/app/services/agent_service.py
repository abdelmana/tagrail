"""
Autonomous compliance agent: scan → analyse → propose → (autopilot) apply → report.

Modes:
  observe   : detect and report only
  propose   : create proposals for human review
  autopilot : also apply proposals whose confidence ≥ min_confidence (within guardrails)
"""
from __future__ import annotations

import fnmatch
import json
import logging
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..ai import trace
from ..ai.redact import scrub
from ..database import SessionLocal
from ..models.agent import Agent, AgentRun
from ..models.inventory import Resource, ScanRun
from ..models.remediation import Proposal
from . import notify, remediation_service, scanner, skill_service
from .settings_service import get_platform_settings

log = logging.getLogger(__name__)

_RUNNING: set[str] = set()
_LOCK = threading.Lock()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def is_running(agent_id: str) -> bool:
    with _LOCK:
        return agent_id in _RUNNING


class _Steps:
    def __init__(self, db: Session, run: AgentRun):
        self.db, self.run, self.items = db, run, []

    def log(self, step: str, status: str, message: str, **data) -> None:
        self.items.append({"at": utcnow().isoformat(), "step": step, "status": status, "message": message, **data})
        self.run.steps_json = json.dumps(self.items)
        self.db.commit()


OVERRIDABLE = ("mode", "target_keys", "min_confidence", "max_changes_per_run", "dry_run", "allow_overwrite", "skip_scan")


def effective_params(agent: Agent, overrides: dict | None = None) -> dict:
    """Agent settings merged with the one-off overrides of a run."""
    p = {
        "mode": agent.mode, "target_keys": agent.target_keys, "min_confidence": agent.min_confidence,
        "max_changes_per_run": agent.max_changes_per_run, "dry_run": agent.dry_run,
        "allow_overwrite": agent.allow_overwrite, "skip_scan": False, "engine": agent.engine,
        "account_ids": agent.account_ids, "resource_types": agent.resource_types, "protected_keys": agent.protected_keys,
    }
    for k, v in (overrides or {}).items():
        if k in OVERRIDABLE and v is not None:
            p[k] = v
    return p


def _findings_query(db: Session, p: dict):
    q = db.query(Resource).filter(Resource.deleted_at.is_(None), Resource.compliant.is_(False), Resource.waived.is_(False))
    if p["account_ids"]:
        q = q.filter(Resource.account_id.in_(p["account_ids"]))
    if p["target_keys"]:
        q = q.filter(or_(*[Resource.violation_keys.like(f"%,{k.replace('%', '')},%") for k in p["target_keys"]]))
    return q


def _in_scope(p: dict, res: Resource) -> bool:
    if p["account_ids"] and res.account_id not in p["account_ids"]:
        return False
    if p["resource_types"] and not any(fnmatch.fnmatchcase(res.resource_type, t) for t in p["resource_types"]):
        return False
    return True


def preview(db: Session, agent: Agent, overrides: dict | None = None) -> dict:
    """What a run would process on the current inventory (no scan, no AWS call)."""
    p = effective_params(agent, overrides)
    targets = {k.lower() for k in p["target_keys"]}
    total, by_key, all_keys = 0, Counter(), Counter()
    # Counted on the whole scope so the UI can show every tag, selected or not.
    for res in _findings_query(db, p | {"target_keys": []}).yield_per(1000):
        if not _in_scope(p, res):
            continue
        keys = {k for k in (res.violation_keys or "").split(",") if k}
        all_keys.update(keys)
        hit = [k for k in keys if not targets or k.lower() in targets]
        if hit:
            total += 1
            by_key.update(hit)
    return {"resources": total, "will_process": min(total, p["max_changes_per_run"]),
            "by_key": [{"key": k, "count": c} for k, c in by_key.most_common()],
            "all_keys": [{"key": k, "count": c} for k, c in all_keys.most_common()], "params": p}


def start_agent(db: Session, agent: Agent, trigger: str, actor: str | None, overrides: dict | None = None) -> AgentRun:
    with _LOCK:
        if agent.id in _RUNNING:
            raise RuntimeError("This agent is already running.")
        _RUNNING.add(agent.id)
    run = AgentRun(id=str(uuid.uuid4()), agent_id=agent.id, trigger=trigger, triggered_by=actor,
                   params_json=json.dumps(effective_params(agent, overrides)))
    db.add(run)
    db.commit()
    threading.Thread(target=_run_safe, args=(agent.id, run.id), name=f"agent-{agent.id[:8]}", daemon=True).start()
    return run


def run_scheduled(agent_id: str) -> None:
    db = SessionLocal()
    try:
        agent = db.get(Agent, agent_id)
        if agent and agent.enabled:
            start_agent(db, agent, "schedule", "scheduler")
    except RuntimeError:
        log.info("Agent %s already running, scheduled run skipped.", agent_id)
    finally:
        db.close()


def _run_safe(agent_id: str, run_id: str) -> None:
    db = SessionLocal()
    try:
        _run(db, agent_id, run_id)
    except Exception as e:  # noqa: BLE001
        log.exception("Agent run %s failed", run_id)
        db.rollback()
        run = db.get(AgentRun, run_id)
        if run:
            steps = run.steps + [{"at": utcnow().isoformat(), "step": "error", "status": "failed", "message": str(e)[:500]}]
            run.steps_json = json.dumps(steps)
            run.status = "failed"
            run.finished_at = utcnow()
            db.commit()
    finally:
        with _LOCK:
            _RUNNING.discard(agent_id)
        db.close()


def _progress(db: Session, run: AgentRun, phase: str, **data) -> None:
    prog = run.progress
    prog["phase"] = phase
    prog[phase] = {**prog.get(phase, {}), **data}
    run.progress_json = json.dumps(prog)
    db.commit()


def _failure_causes(db: Session, errors: list[dict]) -> list[dict]:
    """Auto-apply failures grouped by cause, missing IAM action and resource type, with the failing resources."""
    from .apply_errors import classify
    from .rules_engine import parse_arn

    props = {p.id: p for i in range(0, len(errors), 500)
             for p in db.query(Proposal).filter(Proposal.id.in_([e["id"] for e in errors[i:i + 500]]))}
    names = {r.id: r.name or r.resource_id for i in range(0, len(errors), 500)
             for r in db.query(Resource).filter(Resource.id.in_([p.resource_id for p in props.values()][i:i + 500]))}
    groups: dict[tuple, dict] = {}
    for e in errors:
        msg = str(e.get("error") or "")
        info = classify(msg)
        rtype = parse_arn(e.get("arn") or "")["type"] or "?"
        g = groups.setdefault((info["cause"], info["action"], rtype), {
            "cause": info["cause"], "action": info["action"], "resource_policy": info["resource_policy"],
            "resource_type": rtype, "count": 0, "handled": {}, "items": []})
        g["count"] += 1
        prop = props.get(e.get("id"))
        handled = ((prop.meta.get("failure") or {}).get("handled")) if prop else None
        if handled:
            g["handled"][handled] = g["handled"].get(handled, 0) + 1
        if len(g["items"]) < 25:
            g["items"].append({"proposal_id": e.get("id"), "resource_id": prop.resource_id if prop else None,
                               "name": names.get(prop.resource_id, "") if prop else "", "arn": scrub(e.get("arn") or ""),
                               "error": scrub(msg)[:500]})
    return sorted(groups.values(), key=lambda g: -g["count"])[:30]


def _run(db: Session, agent_id: str, run_id: str) -> None:
    tracer = trace.Tracer(agent_run_id=run_id)
    try:
        _run_traced(db, agent_id, run_id, tracer)
    except Exception:
        db.rollback()
        try:
            tracer.flush(db)
        except Exception:  # noqa: BLE001 — the trace must never hide the real failure
            db.rollback()
        raise
    tracer.flush(db)


def _run_traced(db: Session, agent_id: str, run_id: str, tracer: trace.Tracer) -> None:
    agent = db.get(Agent, agent_id)
    run = db.get(AgentRun, run_id)
    p = run.params or effective_params(agent)
    steps = _Steps(db, run)
    actor = f"agent:{agent.name}"
    scope = f" (tags: {', '.join(p['target_keys'])})" if p["target_keys"] else ""

    # 1. Scan (or reuse the current inventory)
    scan = None
    t0, at = time.perf_counter(), trace.utcnow()
    if p.get("skip_scan"):
        steps.log("scan", "skipped", "Using the current inventory (no new scan).")
        tracer.add("scan", "scanner.skip", status="skipped", reason="run launched without a new scan")
    else:
        scan, joined = scanner.join_or_start(db, p["account_ids"], "agent", actor)
        run.scan_id = scan.id
        _progress(db, run, "scan", joined=joined)
        if joined:
            # Another agent (or a manual scan) is already refreshing these accounts: share it instead of scanning twice.
            steps.log("scan", "running", f"Joining the scan already running on these accounts ({scan.triggered_by or scan.trigger}).")
            scan = scanner.wait_for(db, scan.id)
        else:
            steps.log("scan", "running", "Scanning AWS accounts in scope.")
            scanner.run_scan(scan.id)
            db.expire_all()
            scan = db.get(ScanRun, scan.id)
        steps.log("scan", "done" if scan.status != "failed" else "failed",
                  f"{scan.total} resources, {scan.non_compliant} non-compliant, {scan.regressions} regression(s).",
                  score=scan.score)
        tracer.add("scan", "scanner.join" if joined else "scanner.run_scan", status="failed" if scan.status == "failed" else "ok",
                   at=at, duration_ms=trace.ms_since(t0), scan_id=scan.id, accounts=len(p["account_ids"]) or "all",
                   total=scan.total, non_compliant=scan.non_compliant, regressions=scan.regressions, score=scan.score,
                   errors=[scrub(str(e))[:200] for e in scan.errors[:5]])
        tracer.flush(db)
        if scan.status == "failed":
            raise RuntimeError("Scan failed; see scan errors.")

    # 2. Analyse — referential violations + the agent's business skills (which may flag compliant resources too)
    t0, at = time.perf_counter(), trace.utcnow()
    findings = [r for r in _findings_query(db, p).order_by(Resource.score.asc()).all() if _in_scope(p, r)]
    tracer.add("analyse", "inventory.findings", at=at, duration_ms=trace.ms_since(t0), findings=len(findings),
               target_keys=p["target_keys"], resource_types=p["resource_types"], accounts=len(p["account_ids"]) or "all")
    t0, at = time.perf_counter(), trace.utcnow()
    skills = skill_service.load_compiled(db, agent.id)
    skill_stats, skill_hits = skill_service.evaluate_scope(db, p["account_ids"], p["resource_types"], skills)
    known = {r.id for r in findings}
    hit_set = set(skill_hits)
    # Business rules first: they are what the owner explicitly asked this agent to enforce.
    ordered = skill_hits + [r.id for r in findings if r.id not in hit_set]
    run.findings = len(known | hit_set)
    skills_brief = [{k: v for k, v in s.items() if k != "examples"} | {"examples": s["examples"][:3]}
                    for s in skill_stats.values()]
    if skills:
        tracer.add("analyse", "skills.evaluate_scope", at=at, duration_ms=trace.ms_since(t0), skills=skills_brief,
                   hits=len(skill_hits))
    tracer.flush(db)
    _progress(db, run, "analyse", findings=run.findings, skills=skills_brief)
    skill_txt = (f" Business skills: {len(skill_hits)} resource(s) in breach of {len(skills)} rule(s)." if skills else "")
    steps.log("analyse", "done", f"{len(findings)} non-compliant resource(s) in scope{scope}.{skill_txt}")

    if p["mode"] == "observe":
        _finish(db, agent, run, steps, scan)
        return

    # 3. Propose (rules → skills → neighbours → LLM, see app/ai/engine.py)
    from ..ai import jobs as ai_jobs, llm

    use_ai = p["engine"] == "full" and llm.is_enabled(db)
    ids = ordered[: max(1, p["max_changes_per_run"])]
    budget = min(agent.token_budget, ai_jobs.available_budget(db)) if use_ai else 0
    job = ai_jobs.new_job(db, {"agent": agent.name, "run_id": run.id, "count": len(ids), "engine": p["engine"],
                               "target_keys": p["target_keys"], "account_ids": p["account_ids"],
                               "resource_types": p["resource_types"], "min_confidence": p["min_confidence"],
                               "mode": p["mode"], "skills": [s.name for s in skills]},
                          len(ids), use_ai, budget, actor)
    tracer.job_id = job.id
    _progress(db, run, "propose", job_id=job.id, total=len(ids))
    steps.log("propose", "running", f"Analysing {len(ids)} resource(s) (engine {p['engine']}){scope}.", job_id=job.id)
    created = []
    # Capped by max_changes_per_run: only a run covering every finding speaks for the whole scope.
    covered = len(ordered) <= len(ids)
    supersede_scope = {"account_ids": p["account_ids"], "resource_types": p["resource_types"],
                       "keys": p["target_keys"]} if covered else None
    result = ai_jobs.analyze(db, job.id, ids, use_ai, "fr", actor, agent_run_id=run.id,
                             protected_keys=p["protected_keys"], on_proposal=created.append,
                             use_neighbours=p["engine"] != "rules", only_keys=p["target_keys"] or None, skills=skills,
                             supersede_scope=supersede_scope, tracer=tracer)
    run.proposals_created = len(created)
    steps.log("propose", "done", f"{len(created)} proposal(s) created"
                                 + (f", {result['superseded']} older one(s) superseded" if result.get("superseded") else "") + ".",
              job_id=job.id, stages=result["stages"], tokens=result["tokens"], saved=result["saved"])

    # 4. Autopilot — every proposal of the agent (rules, skills, neighbours, AI) at or above the confidence threshold
    #    is applied; the owner's other guardrails (no overwrite, protected keys) still hold.
    if p["mode"] == "autopilot":
        settings = get_platform_settings(db)
        empty = {v.strip().lower() for v in settings.empty_values} | {""}
        # Four-eyes: the agent authored these proposals, so it may not approve them itself — they all wait for a human.
        four_eyes = settings.four_eyes
        # Global kill switch (Settings › Platform): no autopilot writes at all while it is on.
        paused = bool(settings.autopilot_paused)

        def hold_reason(x) -> str | None:
            """Why a proposal waits for a human (None = auto-applicable). First matching reason wins."""
            if paused:
                return "autopilot_paused"
            if four_eyes:
                return "four_eyes"
            if x.confidence < p["min_confidence"]:
                return "below_threshold"
            # Filling a missing or placeholder value (NA, none…) is not an overwrite.
            if not p["allow_overwrite"] and not all(c.get("from") is None or c["source"] == "rule"
                                                    or str(c["from"]).strip().lower() in empty for c in x.changes):
                return "overwrite"
            return None

        reasons = {x.id: hold_reason(x) for x in created}
        eligible = [x for x in created if reasons[x.id] is None]
        for x in created:
            if reasons[x.id] or p["dry_run"]:
                tracer.add("apply", "autopilot.hold" if reasons[x.id] else "autopilot.dry_run", status="skipped",
                           resource_id=x.resource_id, proposal_id=x.id, confidence=x.confidence,
                           threshold=p["min_confidence"], reason=reasons[x.id] or "dry_run")
        tracer.flush(db)
        held_by = dict(Counter(r for r in reasons.values() if r))
        held = len(created) - len(eligible)
        held_txt = ", ".join(f"{n} {r}" for r, n in sorted(held_by.items(), key=lambda kv: -kv[1]))
        if paused:
            steps.log("apply", "skipped", f"Autopilot paused for the whole platform: falls back to propose, "
                                          f"{len(created)} proposal(s) left for human approval.")
            _progress(db, run, "apply", total=0, done=0, applied=0, failed=0, held=held, held_by=held_by,
                      autopilot_paused=True)
        elif four_eyes:
            if created:
                steps.log("apply", "skipped", f"Four-eyes policy enabled: autopilot falls back to propose, "
                                              f"{len(created)} proposal(s) left for human approval.")
            _progress(db, run, "apply", total=0, done=0, applied=0, failed=0, held=held, held_by=held_by, four_eyes=True)
        elif p["dry_run"]:
            _progress(db, run, "apply", total=len(eligible), done=0, applied=0, failed=0, held=held, held_by=held_by,
                      dry_run=True)
            steps.log("apply", "skipped", f"Dry-run: {len(eligible)} proposal(s) would be applied automatically.")
        else:
            _progress(db, run, "apply", total=len(eligible), done=0, applied=0, failed=0, held=held, held_by=held_by)
            steps.log("apply", "running", f"Applying {len(eligible)} proposal(s) with confidence ≥ "
                                          f"{round(p['min_confidence'] * 100)}% ({held} left for human review"
                                          f"{': ' + held_txt if held_txt else ''}).")

            # The kill switch also stops a run already applying: re-read every few seconds, the rest is not sent.
            paused_now, last_check = threading.Event(), [0.0]

            def on_progress(done: int, ok: int, ko: int) -> None:
                run.auto_applied, run.failed = ok, ko
                _progress(db, run, "apply", done=done, applied=ok, failed=ko)
                if time.monotonic() - last_check[0] >= PAUSE_CHECK_S:
                    last_check[0] = time.monotonic()
                    if _autopilot_paused():
                        paused_now.set()

            res_of = {x.id: x.resource_id for x in eligible}

            def on_result(pid: str, _arn: str | None, err: str | None) -> None:
                from .apply_errors import classify, is_connection

                status = "ok" if err is None else "skipped" if err == remediation_service.SKIPPED else "failed"
                info = classify(err) if status == "failed" else {}
                tracer.add("apply", "tagger.apply", status=status, resource_id=res_of.get(pid), proposal_id=pid,
                           error=scrub(err)[:400] if status == "failed" else None,
                           cause=info.get("cause"), unreachable=bool(err and status == "failed" and is_connection(err)))

            out = remediation_service.apply_many(db, [x.id for x in eligible], actor, auto_approve=True,
                                                 max_parallel=get_platform_settings(db).max_parallel_accounts,
                                                 progress=on_progress, on_result=on_result, cancel=paused_now)
            tracer.flush(db)
            run.auto_applied, run.failed = out["applied"], out["failed"]
            for err in out["errors"][:50]:
                log.info("Auto-apply failed for %s: %s", err["arn"], err["error"])
            if out["errors"]:
                _progress(db, run, "apply", failed_by=_failure_causes(db, out["errors"]))
            if out["aborted"] or out["unreachable"]:
                _progress(db, run, "apply", unreachable=out["unreachable"], aborted=out["aborted"], guards=out["guards"])
            if out["access_denied"]:
                _progress(db, run, "apply", guards=out["guards"], access_denied=[t | {"error": scrub(t["error"])} for t in out["access_denied"]])
            if paused_now.is_set():
                _progress(db, run, "apply", autopilot_paused=True)
            db.commit()
            for a in out["aborted"]:
                steps.log("apply", "failed", f"Stopped after {out['guards']['apply_max_connection_errors']} consecutive connection "
                                             f"errors on an account (SSO / role / network): {scrub(a['error'])[:200]}")
            for t in out["access_denied"] or []:
                steps.log("apply", "failed", f"Account {t['account']} stopped: {t['denied']} of the first {t['attempted']} "
                                             f"attempt(s) were refused by AWS (AccessDenied). Check the IAM role of Tagrail "
                                             f"on this account: {scrub(t['error'])[:200]}")
            if paused_now.is_set():
                steps.log("apply", "skipped", f"Autopilot paused during the run: {out['skipped']} proposal(s) not sent, "
                                              f"left for human approval.")
            steps.log("apply", "done" if not (run.failed or out["unreachable"]) else "partial",
                      f"{run.auto_applied} applied, {run.failed} failed"
                      + (f", {out['unreachable']} not attempted (account unreachable, kept for next run)" if out["unreachable"] else "")
                      + (f", {out['read_only']} not attempted (account read-only in Tagrail)" if out["read_only"] else "")
                      + (f", {out['skipped']} not attempted (stopped on AccessDenied)" if out["access_denied"] else "")
                      + ".")
            if out["aborted"]:
                notify.notify(db, "apply_failed", f"Tagrail agent {agent.name}: AWS account unreachable",
                              "Remediation stopped after repeated connection errors (SSO session, role or network). "
                              "Renew the credentials, then run the agent again.", {"run_id": run.id})
            if out["access_denied"]:
                names = ", ".join(t["account"] for t in out["access_denied"])
                notify.notify(db, "apply_failed", f"Tagrail agent {agent.name}: stopped on AccessDenied",
                              f"Remediation stopped on {names} because AWS refused most tag writes (IAM permissions); "
                              "the other accounts went on. Fix the role of Tagrail, then run the agent again.", {"run_id": run.id})
            if run.failed:
                notify.notify(db, "apply_failed", f"Tagrail agent {agent.name}: {run.failed} failure(s)",
                              "Some automatic remediations failed. Review them in Tagrail.", {"run_id": run.id})

    _finish(db, agent, run, steps, scan)


PAUSE_CHECK_S = 2.0


def _autopilot_paused() -> bool:
    s = SessionLocal()
    try:
        return bool(get_platform_settings(s).autopilot_paused)
    finally:
        s.close()


def _finish(db: Session, agent: Agent, run: AgentRun, steps: _Steps, scan: ScanRun | None) -> None:
    head = f"Score {scan.score}% · " if scan else ""
    tail = f" · {scan.regressions} regression(s)" if scan else ""
    run.summary = (
        f"{head}{run.findings} finding(s) · {run.proposals_created} proposal(s) · "
        f"{run.auto_applied} auto-applied{tail}."
    )
    _progress(db, run, "report")
    steps.log("report", "done", run.summary)
    run.status = "success"
    run.finished_at = utcnow()
    agent.last_run_at = run.finished_at
    db.commit()
    if agent.notify:
        notify.notify(db, "agent_run", f"Tagrail agent {agent.name}", run.summary, {"run_id": run.id})
