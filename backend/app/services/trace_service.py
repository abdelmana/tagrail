"""Read side of execution traces (agent runs): summary per phase, filtered spans, per-resource decision paths."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

from sqlalchemy.orm import Session

from ..ai import digest, redact
from ..models.account import Account
from ..models.agent import AgentRun
from ..models.ai import TraceSpan
from ..models.inventory import Resource
from .report_service import iso

PHASES = ("scan", "analyse", "local", "llm", "validate", "proposal", "apply")
OUTCOMES = ("rule", "skill", "neighbour", "ai", "none", "rejected", "applied", "failed", "held")


def _span(s: TraceSpan) -> dict:
    return {"seq": s.seq, "phase": s.phase, "name": s.name, "status": s.status, "resource_id": s.resource_id,
            "batch": s.batch, "at": iso(s.started_at), "duration_ms": s.duration_ms, "tokens_in": s.tokens_in,
            "tokens_out": s.tokens_out, "data": s.data}


def _names(db: Session, ids: set[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    ids = {i for i in ids if i}
    for chunk in [list(ids)[i:i + 500] for i in range(0, len(ids), 500)]:
        for rid, name, rtype in db.query(Resource.id, Resource.name, Resource.resource_type).filter(Resource.id.in_(chunk)):
            out[rid] = {"name": name, "type": rtype}
    return out


def summary(db: Session, run: AgentRun) -> dict:
    rows = db.query(TraceSpan.phase, TraceSpan.name, TraceSpan.status, TraceSpan.started_at, TraceSpan.duration_ms,
                    TraceSpan.tokens_in, TraceSpan.tokens_out).filter(TraceSpan.agent_run_id == run.id).all()
    phases: dict[str, dict] = {}
    tools, llm_calls, repairs, rejected, tin, tout = Counter(), 0, 0, 0, 0, 0
    for phase, name, status, at, dur, ti, to in rows:
        ph = phases.setdefault(phase, {"phase": phase, "count": 0, "start": at, "end": at, "busy_ms": 0, "tokens": 0,
                                       "statuses": Counter()})
        end = at + timedelta(milliseconds=dur or 0)
        ph["count"] += 1
        ph["start"], ph["end"] = min(ph["start"], at), max(ph["end"], end)
        ph["busy_ms"] += dur or 0
        ph["tokens"] += ti + to
        ph["statuses"][status] += 1
        tools[name.split(":")[0] if name.startswith("skill:") else name] += 1
        if name.startswith("bedrock.converse"):
            llm_calls += 1
            repairs += "repair" in name
        rejected += phase == "validate" and status == "rejected"
        tin, tout = tin + ti, tout + to
    start = min((p["start"] for p in phases.values()), default=run.started_at)
    end = run.finished_at or max((p["end"] for p in phases.values()), default=run.started_at)
    return {
        "available": bool(rows), "spans": len(rows), "llm_calls": llm_calls, "repairs": repairs, "rejected": rejected,
        "tokens_in": tin, "tokens_out": tout, "tool_calls": sum(n for k, n in tools.items() if not k.startswith("bedrock")),
        "tools": [{"name": k, "count": n} for k, n in tools.most_common()],
        "start": iso(start), "end": iso(end), "duration_ms": round((end - start).total_seconds() * 1000) if rows else 0,
        "phases": [{**p, "start": iso(p["start"]), "end": iso(p["end"]), "statuses": dict(p["statuses"])}
                   for p in sorted(phases.values(), key=lambda p: (PHASES.index(p["phase"]) if p["phase"] in PHASES else 99))],
    }


def spans(db: Session, run: AgentRun, *, phase: str = "", status: str = "", name: str = "", batch: int | None = None,
          q: str = "", offset: int = 0, limit: int = 200) -> dict:
    query = db.query(TraceSpan).filter(TraceSpan.agent_run_id == run.id)
    if phase:
        query = query.filter(TraceSpan.phase == phase)
    if status:
        query = query.filter(TraceSpan.status == status)
    if name:
        query = query.filter(TraceSpan.name.like(f"{name.replace('%', '')}%"))
    if batch is not None:
        query = query.filter(TraceSpan.batch == batch)
    if q:
        ids = [rid for (rid,) in db.query(TraceSpan.resource_id).filter(TraceSpan.agent_run_id == run.id,
                                                                         TraceSpan.resource_id.isnot(None)).distinct()]
        hits = [rid for chunk in [ids[i:i + 500] for i in range(0, len(ids), 500)]
                for (rid,) in db.query(Resource.id).filter(Resource.id.in_(chunk),
                                                           Resource.name.ilike(f"%{q}%") | Resource.arn.ilike(f"%{q}%"))]
        query = query.filter(TraceSpan.resource_id.in_(hits or [""]))
    total = query.count()
    rows = query.order_by(TraceSpan.seq).offset(offset).limit(limit).all()
    return {"total": total, "items": [_span(s) for s in rows], "resources": _names(db, {s.resource_id for s in rows})}


def resources(db: Session, run: AgentRun, *, outcome: str = "", q: str = "", offset: int = 0, limit: int = 100) -> dict:
    """Every resource the run reasoned about, with how it ended (stage that answered, rejections, AWS outcome)."""
    base = db.query(TraceSpan).filter(TraceSpan.agent_run_id == run.id)
    saved = {s.resource_id: s for s in base.filter(TraceSpan.name == "proposal.save")}
    rejected = {rid for (rid,) in db.query(TraceSpan.resource_id).filter(
        TraceSpan.agent_run_id == run.id, TraceSpan.phase == "validate", TraceSpan.status == "rejected").distinct()}
    applied: dict[str, str] = {}
    for rid, name, status in db.query(TraceSpan.resource_id, TraceSpan.name, TraceSpan.status).filter(
            TraceSpan.agent_run_id == run.id, TraceSpan.phase == "apply", TraceSpan.resource_id.isnot(None)):
        applied[rid] = ("applied" if status == "ok" else "failed" if status == "failed" else
                        "held" if name in ("autopilot.hold", "autopilot.dry_run") else applied.get(rid, ""))
    names = _names(db, set(saved))
    items, counts = [], Counter()
    for rid, s in saved.items():
        d = s.data
        sources = d.get("sources") or []
        tags = set(sources) or {"none"}
        if rid in rejected:
            tags.add("rejected")
        if applied.get(rid):
            tags.add(applied[rid])
        counts.update(tags)
        info = names.get(rid) or {"name": d.get("name") or rid, "type": d.get("type")}
        if outcome and outcome not in tags:
            continue
        if q and q.lower() not in (info["name"] or "").lower():
            continue
        items.append({"resource_id": rid, "name": info["name"], "type": info["type"], "sources": sources,
                      "proposal": s.status == "ok", "rejected": rid in rejected, "apply": applied.get(rid) or None,
                      "confidence": d.get("confidence"), "changes": len(d.get("changes") or []),
                      "unresolved": d.get("unresolved") or [], "seq": s.seq})
    items.sort(key=lambda x: x["seq"])
    return {"total": len(items), "counts": {k: counts.get(k, 0) for k in OUTCOMES},
            "items": items[offset:offset + limit]}


def resource_path(db: Session, run: AgentRun, resource_id: str) -> dict:
    """Ordered spans of one resource, with the LLM calls of the batches it was part of."""
    own = db.query(TraceSpan).filter(TraceSpan.agent_run_id == run.id, TraceSpan.resource_id == resource_id).all()
    batches = {s.batch for s in own if s.batch is not None}
    calls = db.query(TraceSpan).filter(TraceSpan.agent_run_id == run.id, TraceSpan.batch.in_(batches),
                                       TraceSpan.resource_id.is_(None)).all() if batches else []
    res = db.get(Resource, resource_id)
    brief = None
    if res is not None:
        sens = digest.sensitive_keys(digest.active_dimensions(db))
        account = db.get(Account, res.account_id) if res.account_id else None
        brief = {"id": res.id, "name": res.name, "type": res.resource_type, "region": res.region,
                 "account": account.name if account else None, "tags": redact.tags(res.tags, sens),
                 "compliant": res.compliant}
    return {"resource": brief, "spans": [_span(s) for s in sorted(own + calls, key=lambda s: s.seq)]}
