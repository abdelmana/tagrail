"""Campaigns (apply jobs + agent runs that wrote tags) and their mass rollback.

A rollback restores, through `remediation_service.rollback_proposal` (hence `tagger`), the tags each applied proposal
replaced. It never overwrites a later change: the inventory is checked in the preview (drift) and AWS again right
before each write (Conflict)."""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..ai.redact import scrub
from ..database import SessionLocal, engine
from ..models.account import Account
from ..models.agent import Agent, AgentRun
from ..models.inventory import Resource
from ..models.remediation import Job, Proposal
from . import apply_errors, remediation_service as rs
from .rules_engine import apply_changes, inverse_changes
from .settings_service import get_platform_settings

log = logging.getLogger(__name__)

MAX_ROLLBACK = 2000
SAMPLE = 50
RECENT_MAX = 40
EVIDENCE_LEVELS = ("stack", "prefix3", "prefix2", "group", "name", "linked", "skill", "ai")
SOURCES = ("rule", "neighbour", "ai", "hybrid", "manual", "skill", "regression_revert")
# Defaults, configurable in Settings › Platform (rollback_limits). SQLite serializes writes: beyond 2 accounts in
# parallel the workers wait on the write lock and fail with "database is locked". A preview loads up to 4,000 rows.
SQLITE_MAX_WORKERS = 2
PREVIEW_PER_MINUTE = 10


class Scope(BaseModel):
    """Exactly one of job_id / agent_run_id, or a filter (applied_from is then required)."""
    job_id: str = Field(default="", max_length=64)
    agent_run_id: str = Field(default="", max_length=64)
    source: str = Field(default="", pattern="^(|rule|neighbour|ai|hybrid|manual|skill|regression_revert)$")
    evidence: list[str] = Field(default_factory=list, max_length=len(EVIDENCE_LEVELS))
    account_id: str = Field(default="", max_length=64)
    applied_by: str = Field(default="", max_length=255)
    applied_from: datetime | None = None
    applied_to: datetime | None = None
    search: str = Field(default="", max_length=256)

    def kind(self) -> str:
        return "job" if self.job_id else "agent_run" if self.agent_run_id else "filter"


class ScopeError(ValueError):
    pass


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


# ── Campaign list ───────────────────────────────────────────────────────────

def _status_counts(db: Session, column, ids: list[str]) -> dict[str, Counter]:
    out: dict[str, Counter] = defaultdict(Counter)
    for i in range(0, len(ids), 500):
        for cid, status, n in db.query(column, Proposal.status, func.count(Proposal.id)) \
                .filter(column.in_(ids[i:i + 500])).group_by(column, Proposal.status):
            out[cid][status] = n
    return out


def list_campaigns(db: Session, limit: int = 300) -> list[dict]:
    """Apply / rollback jobs and agent runs that applied tags, most recent first."""
    jobs = db.query(Job).filter(Job.kind.in_(("apply", "rollback"))).order_by(Job.created_at.desc()).limit(limit).all()
    by_job = _status_counts(db, Proposal.applied_job_id, [j.id for j in jobs if j.kind == "apply"])
    out = []
    for j in jobs:
        result = json.loads(j.result_json or "{}")
        c = by_job.get(j.id, Counter())
        linked = j.kind == "rollback" or sum(c.values()) > 0 or not result.get("applied")
        out.append({
            "type": "rollback" if j.kind == "rollback" else "job", "id": j.id, "label": "", "actor": j.created_by,
            "started_at": _iso(j.created_at), "finished_at": _iso(j.finished_at),
            "status": "cancelled" if j.status == "success" and result.get("cancelled") else j.status,
            "applied": c.get("applied", 0) if j.kind == "apply" else 0,
            "rolled_back": c.get("rolled_back", 0) if j.kind == "apply" else int(result.get("applied") or 0),
            "failed": int(result.get("failed") or 0), "total": j.total, "linked": linked,
            "scope": result.get("scope") if j.kind == "rollback" else None,
        })
    wrote = db.query(Proposal.id).filter(Proposal.agent_run_id == AgentRun.id,
                                         Proposal.status.in_(("applied", "rolled_back"))).exists()
    runs = db.query(AgentRun, Agent.name).join(Agent, Agent.id == AgentRun.agent_id) \
        .filter(wrote).order_by(AgentRun.started_at.desc()).limit(limit).all()
    by_run = _status_counts(db, Proposal.agent_run_id, [r.id for r, _ in runs])
    for r, name in runs:
        c = by_run.get(r.id, Counter())
        out.append({
            "type": "agent_run", "id": r.id, "label": name, "actor": r.triggered_by or r.trigger,
            "started_at": _iso(r.started_at), "finished_at": _iso(r.finished_at), "status": r.status,
            "applied": c.get("applied", 0), "rolled_back": c.get("rolled_back", 0), "failed": r.failed,
            "total": r.proposals_created, "linked": True, "scope": None, "agent_id": r.agent_id,
        })
    out.sort(key=lambda x: x["started_at"] or "", reverse=True)
    return out


# ── Selection and preview ───────────────────────────────────────────────────

def _evidence_clause(level: str):
    return or_(Proposal.changes_json.like(f'%"level": "{level}"%'), Proposal.changes_json.like(f'%"level":"{level}"%'))


def _query(db: Session, scope: Scope):
    q = db.query(Proposal, Resource).join(Resource, Resource.id == Proposal.resource_id) \
        .filter(Proposal.status == "applied")
    if scope.job_id and scope.agent_run_id:
        raise ScopeError("Choose a job or an agent run, not both.")
    if scope.job_id:
        return q.filter(Proposal.applied_job_id == scope.job_id)
    if scope.agent_run_id:
        return q.filter(Proposal.agent_run_id == scope.agent_run_id)
    if scope.applied_from is None:
        raise ScopeError("A rollback by filter needs a start date (applied_from).")
    if bad := [lv for lv in scope.evidence if lv not in EVIDENCE_LEVELS]:
        raise ScopeError(f"Unknown evidence level: {bad[0]}.")
    q = q.filter(Proposal.applied_at >= scope.applied_from)
    if scope.applied_to is not None:
        q = q.filter(Proposal.applied_at <= scope.applied_to)
    if scope.source:
        q = q.filter(Proposal.source == scope.source)
    if scope.evidence:
        q = q.filter(or_(*(_evidence_clause(lv) for lv in scope.evidence)))
    if scope.account_id:
        q = q.filter(Resource.account_id == scope.account_id)
    if scope.applied_by:
        q = q.filter(Proposal.applied_by == scope.applied_by)
    if scope.search:
        like = "%" + scope.search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        q = q.filter(Proposal.arn.ilike(like, escape="\\") | Resource.name.ilike(like, escape="\\"))
    return q


def _evidence_levels(changes: list[dict]) -> set[str]:
    return {e.get("level") for c in changes for e in (c.get("evidence") or []) if isinstance(e, dict) and e.get("level")}


def classify(db: Session, scope: Scope) -> list[dict]:
    """Every applied proposal of the scope with its rollback status: ok | drift | read_only | deleted.
    Proposals of one resource are undone from the latest to the oldest, on simulated tags (inventory as start)."""
    rows = _query(db, scope).order_by(Proposal.applied_at.desc()).limit(MAX_ROLLBACK * 2).all()
    read_only: dict[str, str | None] = {}
    sim: dict[str, dict] = {}
    blocked: set[str] = set()
    items = []
    wanted = set(scope.evidence)
    for prop, res in rows:
        if wanted and not wanted & _evidence_levels(prop.changes):
            continue  # the LIKE pre-filter can match a tag value: the parsed evidence decides
        inverse = inverse_changes(prop.changes)
        acc = res.account_id or ""
        if acc not in read_only:
            read_only[acc] = rs.read_only_error(db, acc)
        tags = sim.setdefault(res.id, json.loads(res.tags_json or "{}"))
        current = {c["key"]: tags.get(c["key"]) for c in inverse}
        if res.deleted_at is not None:
            status = "deleted"
        elif read_only[acc]:
            status = "read_only"
        elif res.id in blocked or any(current[c["key"]] != c.get("from") for c in inverse):
            status = "drift"
            blocked.add(res.id)  # older proposals of this resource cannot be undone either
        else:
            status = "ok"
            sim[res.id] = apply_changes(tags, inverse)
        items.append({"proposal_id": prop.id, "status": status, "prop": prop, "res": res, "inverse": inverse,
                      "current": current})
    return items


def preview(db: Session, scope: Scope) -> dict:
    items = classify(db, scope)
    names = {a.id: a.name for a in db.query(Account.id, Account.name)}
    ok = [it for it in items if it["status"] == "ok"]
    token = selection_token([it["proposal_id"] for it in ok][:MAX_ROLLBACK])
    by_account = Counter(it["res"].account_id or "" for it in ok)
    by_evidence = Counter(lv for it in ok for lv in _evidence_levels(it["prop"].changes))
    sample = []
    for it in sorted(items, key=lambda x: x["status"] != "ok")[:SAMPLE]:
        res = it["res"]
        sample.append({
            "proposal_id": it["proposal_id"], "status": it["status"], "source": it["prop"].source,
            "applied_at": _iso(it["prop"].applied_at), "applied_by": it["prop"].applied_by,
            "resource": {"id": res.id, "name": res.name, "arn": res.arn, "resource_type": res.resource_type,
                         "account_name": names.get(res.account_id or "", "")},
            "changes": [{"key": c["key"], "current": it["current"][c["key"]], "restore": c.get("to")}
                        for c in it["inverse"]],
        })
    return {
        "scope": scope.kind(), "token": token, "total": len(items), "will_rollback": min(len(ok), MAX_ROLLBACK), "limit": MAX_ROLLBACK,
        "by_status": dict(Counter(it["status"] for it in items)),
        "by_account": sorted(({"account_id": a, "name": names.get(a, a), "count": n} for a, n in by_account.items()),
                             key=lambda x: -x["count"]),
        "by_evidence": dict(by_evidence), "sample": sample,
    }


def rollbackable_ids(db: Session, scope: Scope) -> list[str]:
    """Proposals to undo, latest first (order matters when one resource got several)."""
    return [it["proposal_id"] for it in classify(db, scope) if it["status"] == "ok"][:MAX_ROLLBACK]


def selection_token(ids: list[str]) -> str:
    """Fingerprint of the exact selection: the rollback refuses a set that differs from the preview, even of equal size."""
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()


# ── Execution (background job) ──────────────────────────────────────────────

def rollback_limits(settings) -> dict:
    """Limits of the mass rollback (defaults when a column is unset); `sqlite` tells whether the worker cap applies."""
    return {"rollback_sqlite_workers": settings.rollback_sqlite_workers or SQLITE_MAX_WORKERS,
            "rollback_preview_per_minute": settings.rollback_preview_per_minute or PREVIEW_PER_MINUTE,
            "sqlite": engine.dialect.name == "sqlite"}


def workers(n_accounts: int, max_parallel: int, limits: dict) -> tuple[int, bool]:
    """Accounts rolled back in parallel, and whether the SQLite cap lowered it."""
    wanted = max(1, min(n_accounts, max_parallel, 16))
    if limits["sqlite"] and wanted > limits["rollback_sqlite_workers"]:
        return limits["rollback_sqlite_workers"], True
    return wanted, False


def run(db: Session, ids: list[str], actor: str, job_id: str, scope: dict, *, max_parallel: int, progress,
        cancel: threading.Event) -> dict:
    """Undo the proposals: one worker per account, sequential within an account and in the given order.
    Same live payload as apply_campaign (the UI reuses its tracker): `applied` counts the rolled-back proposals."""
    accounts = {a.id: a.name for a in db.query(Account.id, Account.name)}
    order = {pid: i for i, pid in enumerate(ids)}
    groups: dict[str, list[str]] = defaultdict(list)
    meta: dict[str, dict] = {}
    for i in range(0, len(ids), 500):
        for pid, rid, name, rtype, acc in db.query(Proposal.id, Resource.id, Resource.name, Resource.resource_type,
                                                   Resource.account_id) \
                .join(Resource, Resource.id == Proposal.resource_id).filter(Proposal.id.in_(ids[i:i + 500])):
            groups[acc or ""].append(pid)
            meta[pid] = {"resource_id": rid, "name": name, "resource_type": rtype, "account_id": acc or ""}
    for pids in groups.values():
        pids.sort(key=order.__getitem__)
    per_account = {a: {"id": a, "name": accounts.get(a, "?"), "total": len(p), "done": 0, "applied": 0, "failed": 0,
                       "skipped": 0} for a, p in groups.items()}
    live = {"total": len(meta), "done": 0, "applied": 0, "failed": 0, "skipped": 0, "unreachable": 0,
            "started_at": datetime.now(timezone.utc), "aborted": [], "rate_per_min": 0.0, "eta_s": None,
            "accounts": per_account, "causes": [], "recent": [], "cancelled": False, "scope": scope}
    causes: dict[str, dict] = {}
    aborted: dict[str, str] = {}
    results: queue.Queue = queue.Queue()
    detail = {"rollback_job_id": job_id}
    settings = get_platform_settings(db)
    n_workers, capped = workers(len(groups), max_parallel, rollback_limits(settings))
    live["guards"] = rs.apply_guards(settings) | {"workers": n_workers, "max_parallel": max_parallel,
                                                  "sqlite_capped": capped}
    max_streak = live["guards"]["apply_max_connection_errors"]

    def run_account(account_id: str, pids: list[str]) -> None:
        s = SessionLocal()
        streak = 0
        try:
            for pid in pids:
                prop = s.get(Proposal, pid)
                if cancel.is_set() or account_id in aborted or prop is None or prop.status != "applied":
                    results.put((pid, rs.SKIPPED))
                    continue
                try:
                    rs.rollback_proposal(s, prop, actor, detail)
                    results.put((pid, None))
                    streak = 0
                except rs.RemediationError as e:
                    s.rollback()
                    results.put((pid, str(e.detail)))
                    streak = streak + 1 if apply_errors.is_connection(str(e.detail)) else 0
                    if streak >= max_streak:
                        aborted[account_id] = str(e.detail)[:300]
                except Exception as e:  # noqa: BLE001
                    s.rollback()
                    log.exception("Rollback failed for proposal %s", pid)
                    results.put((pid, f"Unexpected error: {e}"[:500]))
        finally:
            s.close()

    t0, last_flush = time.monotonic(), 0.0

    def flush(force: bool = False) -> None:
        nonlocal last_flush
        now = time.monotonic()
        if not force and now - last_flush < 1.0:
            return
        last_flush = now
        elapsed = now - t0
        live["rate_per_min"] = round(60 * live["done"] / elapsed, 1) if elapsed > 1 else 0.0
        left = live["total"] - live["done"]
        live["eta_s"] = round(left * elapsed / live["done"]) if live["done"] and left else (0 if not left else None)
        live["causes"] = sorted(({**c, "types": dict(c["types"].most_common(6))} for c in causes.values()),
                                key=lambda c: -c["count"])
        live["cancelled"] = cancel.is_set()
        progress(live["done"], f"{live['applied']} rolled back, {live['failed']} failed", live)

    errors = []
    with ThreadPoolExecutor(max_workers=n_workers, thread_name_prefix="rollback") as pool:
        futures = [pool.submit(run_account, acc, pids) for acc, pids in groups.items()]
        while live["done"] < live["total"]:
            try:
                pid, err = results.get(timeout=1)
            except queue.Empty:
                if all(f.done() for f in futures) and results.empty():
                    break
                continue
            m = meta[pid]
            status = "applied" if err is None else "skipped" if err == rs.SKIPPED else \
                "unreachable" if apply_errors.is_connection(err) else "failed"
            for counters in (live, per_account[m["account_id"]]):
                counters["done"] += 1
                counters[status] = counters.get(status, 0) + 1
            if status != "skipped":
                item = {"at": datetime.now(timezone.utc), "resource_id": m["resource_id"], "name": m["name"],
                        "resource_type": m["resource_type"], "account": accounts.get(m["account_id"], "?"),
                        "status": status}
                if err is not None:
                    info = apply_errors.classify(err)
                    c = causes.setdefault(info["cause"], {"cause": info["cause"], "action": info["action"],
                                                          "resource_policy": info["resource_policy"], "count": 0,
                                                          "handled": 0, "types": Counter(), "sample": scrub(err)[:300]})
                    c["count"] += 1
                    c["types"][m["resource_type"]] += 1
                    item |= {"cause": info["cause"], "error": scrub(err)[:300]}
                    errors.append({"id": pid, "error": scrub(err)[:300]})
                live["recent"] = ([item] + live["recent"])[:RECENT_MAX]
            flush()
    live["aborted"] = [{"account": accounts.get(a, "?"), "error": scrub(e)} for a, e in aborted.items()]
    flush(force=True)
    return live | {"errors": errors[:200], "cancelled": cancel.is_set()}
