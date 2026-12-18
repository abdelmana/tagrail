"""
Copilot tools. Read tools only query the Tagrail database (inventory already scanned, referential, history).
Preview tools compute a change plan on a scope and store it as a DRAFT: nothing is written on AWS or in the inventory
until the user validates the plan card in the UI (copilot_plans.apply_plan, RBAC + audit). No tool calls AWS or
returns credentials. Sensitive dimension values, secret-like strings and AWS account numbers are masked.
"""
from __future__ import annotations

import json
from collections import Counter
from typing import Literal

from sqlalchemy.orm import Session
from strands import ToolContext, tool

from ..database import SessionLocal
from ..models.account import Account
from ..models.agent import Agent, AgentRun
from ..models.inventory import Resource, ResourceEvent, ScanRun
from ..models.remediation import Proposal
from ..models.taxonomy import TagDimension
from ..services import copilot_plans, report_service, value_stats
from ..services.rules_engine import validate_value
from ..services.taxonomy_service import load_taxonomy
from . import digest, redact
from .engine import Engine

MAX_OUT = 7000


def _out(obj) -> str:
    """Tool result for the model, framed as untrusted data (a value can never close the frame)."""
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    s = s if len(s) <= MAX_OUT else s[:MAX_OUT] + "…(truncated)"
    return "<data>" + s.replace("</", "<\\/") + "</data>"


def _check(ctx: ToolContext, perm: str) -> None:
    if perm not in ctx.invocation_state.get("perms", ()):
        raise PermissionError(f"Permission '{perm}' required for this tool.")


def _sensitive(db: Session) -> set[str]:
    return digest.sensitive_keys(digest.active_dimensions(db))


def _accounts(db: Session) -> dict[str, str]:
    return {a.id: redact.scrub(a.name) for a in db.query(Account.id, Account.name)}


def _find(db: Session, ref: str) -> Resource | None:
    ref = (ref or "").strip()
    return db.get(Resource, ref) or db.query(Resource).filter(Resource.arn == ref).first()


def _res_brief(r: Resource, accounts: dict[str, str]) -> dict:
    return {"id": r.id, "name": redact.scrub(r.name)[:120], "type": r.resource_type, "region": r.region,
            "account": accounts.get(r.account_id), "score": r.score, "compliant": r.compliant,
            "managed_by": r.managed_by or "unknown", "iac_tool": r.iac_tool,
            "issues": sorted({v.get("key") for v in r.violations})[:10]}


def _scope(account: str, service: str, resource_type: str, region: str, text: str, tags: list[str] | None,
           compliant: bool | None = None, issue_key: str = "") -> dict:
    return {"account": account.strip(), "service": service.strip(), "resource_type": resource_type.strip(),
            "region": region.strip(), "text": text.strip(), "tags": [str(t)[:300] for t in (tags or [])][:10],
            "compliant": compliant, "issue_key": issue_key.strip()}


def _plan_out(build) -> str:
    with SessionLocal() as db:
        try:
            return _out(copilot_plans.brief(build(db)))
        except copilot_plans.PlanError as e:
            return _out({"error": e.detail, **e.info})


@tool(context=True)
def compliance_overview(tool_context: ToolContext) -> str:
    """Global compliance KPIs: rate, score, regressions/fixes (7 days), pending proposals, most violated tag keys,
    worst accounts and largest services."""
    _check(tool_context, "inventory:read")
    with SessionLocal() as db:
        ov = report_service.overview(db)
        return _out({
            "kpis": ov["kpis"], "regressions_7d": ov["regressions_7d"], "fixed_7d": ov["fixed_7d"],
            "pending_proposals": ov["pending_proposals"], "top_violations": ov["top_violations"],
            "worst_accounts": [{k: a[k] for k in ("name", "total", "rate")} for a in ov["by_account"][:8]],
            "services": [{k: s[k] for k in ("service", "total", "rate")} for s in ov["by_service"][:8]],
            "infra_as_code": ov["iac"], "compliant_with_tolerated_warnings": ov["tolerated"],
            "last_scan": (ov["last_scan"] or {}).get("finished_at"),
        })


@tool(context=True)
def search_resources(tool_context: ToolContext, text: str = "", service: str = "", resource_type: str = "",
                     region: str = "", account: str = "", tags: list[str] | None = None, compliant: bool | None = None,
                     issue_key: str = "", limit: int = 10) -> str:
    """Search the scanned inventory (exempted resources included). text matches name/ARN; account = account name;
    resource_type = 'service:type', glob allowed (e.g. 'ec2:*'); issue_key = a tag key that is missing or invalid;
    tags = tag filters, all must match: 'Key=Value', 'Key!=Value', 'Key' (present), '!Key' (missing or empty) —
    keys and values case-insensitive. Returns the total, counts by account and type, and up to `limit` (max 20)
    resources, worst score first."""
    _check(tool_context, "inventory:read")
    with SessionLocal() as db:
        try:
            rows, info = copilot_plans.resolve_scope(db, _scope(account, service, resource_type, region, text, tags,
                                                                compliant, issue_key) | {"include_waived": True})
        except copilot_plans.PlanError as e:
            return _out({"error": e.detail, **e.info})
        accounts = _accounts(db)
        rows.sort(key=lambda r: r.score)
        return _out({"total": len(rows), "scope": info["chips"],
                     "by_account": Counter(accounts.get(r.account_id) for r in rows).most_common(8),
                     "by_type": Counter(r.resource_type for r in rows).most_common(8),
                     "items": [_res_brief(r, accounts) | {"waived": r.waived}
                               for r in rows[:max(1, min(int(limit or 10), 20))]]})


@tool(context=True)
def get_resource(tool_context: ToolContext, ref: str) -> str:
    """Details of one resource (ref = id or ARN): tags, violations, last actor and the 5 latest events."""
    _check(tool_context, "inventory:read")
    with SessionLocal() as db:
        r = _find(db, ref)
        if r is None:
            return _out({"error": "not found"})
        sens = _sensitive(db)
        events = db.query(ResourceEvent).filter(ResourceEvent.resource_id == r.id) \
            .order_by(ResourceEvent.at.desc()).limit(5).all()
        return _out({
            **_res_brief(r, _accounts(db)), "arn": redact.arn(r.arn), "tags": redact.tags(r.tags, sens),
            "violations": [{"code": v.get("code"), "key": v.get("key"),
                            "current": redact.tag_value(v.get("key", ""), v.get("current"), sens)} for v in r.violations],
            "last_actor": redact.text(r.last_actor), "last_actor_tool": r.last_actor_tool,
            "events": [{"kind": e.kind, "at": e.at, "actor": redact.text(e.actor), "tool": e.tool} for e in events],
        })


@tool(context=True)
def suggest_tags(tool_context: ToolContext, ref: str) -> str:
    """Deterministic + neighbour-vote suggestions for one resource (no LLM, nothing is written). Keys left in
    'unresolved' need the AI stage, available from the resource's Suggestions tab."""
    _check(tool_context, "inventory:read")
    with SessionLocal() as db:
        r = _find(db, ref)
        if r is None:
            return _out({"error": "not found"})
        e = Engine(db, use_ai=False)
        sugg, pending, ev = e.local(r)
        return _out({
            "compliant": ev.compliant,
            "suggestions": [{"key": s.key, "value": redact.tag_value(s.key, s.value, e.sensitive), "op": s.op,
                             "confidence": s.confidence, "source": s.source,
                             "evidence": [] if s.key.lower() in e.sensitive else s.evidence} for s in sugg],
            "unresolved": pending.keys if pending else [],
        })


@tool(context=True)
def list_dimensions(tool_context: ToolContext) -> str:
    """The tag referential: dimensions with format, required flag, number of values and how many are described."""
    _check(tool_context, "taxonomy:read")
    with SessionLocal() as db:
        out = []
        for d in digest.active_dimensions(db):
            active = [v for v in d.values if v.is_active]
            out.append({"key": d.key, "label": d.label, "format": d.value_type, "pattern": d.pattern,
                        "required": d.required, "enforcement": d.enforcement, "values": len(active),
                        "described": sum(1 for v in active if v.description.strip()),
                        "description": (d.description or "")[:160], "sensitive": d.sensitive})
        return _out(out)


@tool(context=True)
def get_dimension(tool_context: ToolContext, key: str, limit: int = 40) -> str:
    """One dimension of the referential: description, format, values (most used first, with description and usage)
    and the most frequent observed values not yet in the referential."""
    _check(tool_context, "taxonomy:read")
    with SessionLocal() as db:
        d = db.query(TagDimension).filter(TagDimension.key.ilike(key)).first()
        if d is None:
            return _out({"error": "unknown dimension"})
        counts, seen, total = value_stats.collect(db, value_stats.dimension_keys(d))
        limit = max(1, min(int(limit or 40), 80))
        info = {"key": d.key, "label": d.label, "description": d.description, "format": d.value_type,
                "pattern": d.pattern, "case": d.case_policy, "required": d.required, "resources_with_key": total,
                "active": d.is_active, "enforcement": d.enforcement, "keys_seen": dict(seen)}
        if d.sensitive:
            return _out(info | {"values": "masked (sensitive dimension)"})
        values = sorted((v for v in d.values if v.is_active), key=lambda v: -counts.get(v.value, 0))[:limit]
        unknown = [i for i in value_stats.classify(d, counts, 400) if i["status"] == "unknown"][:15]
        return _out(info | {
            "values": [{"value": v.value, "description": v.description[:120], "usage": counts.get(v.value, 0),
                        "aliases": v.aliases[:5]} for v in values],
            "not_referenced": [{"value": redact.scrub(i["value"]), "usage": i["count"]} for i in unknown],
        })


@tool(context=True)
def list_regressions(tool_context: ToolContext, days: int = 7, limit: int = 15) -> str:
    """Recent tag regressions: a compliant resource (or a tag fixed by Tagrail) broken again, with who/when/which tool.
    A resource discovered non-compliant is not a regression."""
    _check(tool_context, "reports:read")
    with SessionLocal() as db:
        sens = _sensitive(db)
        items = report_service.regressions(db, days=max(1, min(int(days or 7), 90)), limit=max(1, min(int(limit or 15), 30)))
        out = []
        for i in items:
            before, after = i.get("before") or {}, i.get("after") or {}
            changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
            out.append({"event_id": i["id"], "at": i["at"], "actor": redact.text(i.get("actor")), "tool": i.get("tool"),
                        "resource": {"id": i["resource"]["id"], "name": redact.scrub(i["resource"]["name"])[:120],
                                     "type": i["resource"]["resource_type"]},
                        "changed": [{"key": k, "before": redact.tag_value(k, before.get(k), sens),
                                     "after": redact.tag_value(k, after.get(k), sens)} for k in changed[:8]]})
        return _out(out)


@tool(context=True)
def attribution(tool_context: ToolContext, days: int = 30) -> str:
    """Who/what causes regressions: top actors (masked) and tools, mean time to remediate, open regressions."""
    _check(tool_context, "reports:read")
    with SessionLocal() as db:
        b = report_service.attribution_board(db, days=max(1, min(int(days or 30), 90)))
        b["actors"] = [{**a, "actor": redact.text(a["actor"])} for a in b["actors"][:10]]
        return _out(b)


@tool(context=True)
def list_proposals(tool_context: ToolContext, status: str = "pending", source: str = "", limit: int = 15) -> str:
    """Remediation proposals (status pending|approved|applied|rejected|failed; source rule|neighbour|ai|hybrid|manual)."""
    _check(tool_context, "remediation:read")
    with SessionLocal() as db:
        q = db.query(Proposal)
        if status and status != "all":
            q = q.filter(Proposal.status == status)
        if source:
            q = q.filter(Proposal.source == source)
        total = q.count()
        sens = _sensitive(db)
        rows = q.order_by(Proposal.confidence.asc()).limit(max(1, min(int(limit or 15), 30))).all()
        names = {r.id: r.name for r in db.query(Resource.id, Resource.name).filter(Resource.id.in_({p.resource_id for p in rows}))}
        return _out({"total": total, "items": [{
            "id": p.id, "resource_id": p.resource_id, "resource": redact.scrub(names.get(p.resource_id, ""))[:120],
            "source": p.source, "confidence": p.confidence, "status": p.status,
            "changes": [f"{c['key']}: {redact.tag_value(c['key'], c.get('from'), sens)} → {redact.tag_value(c['key'], c.get('to'), sens)}"
                        for c in p.changes][:6]} for p in rows]})


@tool(context=True)
def agents_activity(tool_context: ToolContext, limit: int = 5) -> str:
    """Latest runs of the autonomous agents and scans (status, summary, errors)."""
    _check(tool_context, "agents:read")
    with SessionLocal() as db:
        agents = {a.id: a.name for a in db.query(Agent.id, Agent.name)}
        n = max(1, min(int(limit or 5), 10))
        runs = db.query(AgentRun).order_by(AgentRun.started_at.desc()).limit(n).all()
        scans = db.query(ScanRun).order_by(ScanRun.started_at.desc()).limit(n).all()
        return _out({
            "agent_runs": [{"agent": agents.get(r.agent_id), "status": r.status, "started_at": r.started_at,
                            "summary": redact.text(r.summary)[:300] if r.summary else "",
                            "errors": [redact.text(str(s.get("message")))[:200] for s in json.loads(r.steps_json or "[]")
                                       if s.get("status") == "failed"][:3]} for r in runs],
            "scans": [{"status": s.status, "started_at": s.started_at, "total": s.total, "score": s.score,
                       "errors": [redact.text(str(e))[:200] for e in s.errors[:3]]} for s in scans],
        })


@tool(context=True)
def value_cooccurrence(tool_context: ToolContext, key: str, value: str, limit: int = 8) -> str:
    """For resources tagged key=value: the most frequent values of the other tags and sample names. Helps explain
    what a value means (e.g. which application or team uses it)."""
    _check(tool_context, "inventory:read")
    with SessionLocal() as db:
        sens = _sensitive(db)
        if key.lower() in sens:
            return _out({"error": "sensitive dimension"})
        rows = db.query(Resource.name, Resource.tags_json).filter(
            Resource.deleted_at.is_(None), Resource.tags_json.contains(json.dumps(value))).limit(3000)
        other: dict[str, Counter] = {}
        names, n = [], 0
        for name, raw in rows:
            tags = json.loads(raw or "{}")
            if tags.get(key) != value:
                continue
            n += 1
            if len(names) < 5:
                names.append(redact.scrub(name)[:80])
            for k, v in tags.items():
                if k != key and not k.startswith("aws:") and k.lower() not in sens and not redact.is_secret_key(k):
                    other.setdefault(k, Counter())[v] += 1
        top = sorted(other.items(), key=lambda kv: -sum(kv[1].values()))[: max(1, min(int(limit or 8), 15))]
        return _out({"resources": n, "sample_names": names,
                     "tags": {k: [[redact.scrub(v)[:80], c] for v, c in cnt.most_common(3)] for k, cnt in top}})


@tool(context=True)
def tag_values(tool_context: ToolContext, key: str, account: str = "", service: str = "", resource_type: str = "",
               region: str = "", tags: list[str] | None = None, limit: int = 20) -> str:
    """Distribution of the values of one tag key on a scope (same filters as search_resources): how many resources
    carry each value, whether the value is allowed by the referential, and how many lack the key. Use it to understand
    a perimeter before preparing a change."""
    _check(tool_context, "inventory:read")
    with SessionLocal() as db:
        try:
            rows, info = copilot_plans.resolve_scope(db, _scope(account, service, resource_type, region, "", tags))
        except copilot_plans.PlanError as e:
            return _out({"error": e.detail, **e.info})
        sens, tax = _sensitive(db), load_taxonomy(db)
        counts, missing = Counter(), 0
        for r in rows:
            v = next((val for k, val in r.tags.items() if k.lower() == key.lower()), None)
            if v is None or not v.strip():
                missing += 1
            else:
                counts[v] += 1
        n = max(1, min(int(limit or 20), 50))
        return _out({"key": key, "scope": info["chips"], "resources": len(rows), "missing": missing,
                     "distinct": len(counts), "exempted_excluded": info["waived_excluded"],
                     "values": [{"value": redact.tag_value(key, v, sens), "count": c,
                                 "allowed": validate_value(tax, key, v) == (True, v)} for v, c in counts.most_common(n)]})


@tool(context=True)
def preview_tag_change(tool_context: ToolContext, set_tags: dict[str, str] | None = None,
                       remove_keys: list[str] | None = None, account: str = "", service: str = "",
                       resource_type: str = "", region: str = "", text: str = "", tags: list[str] | None = None,
                       overwrite: bool = False) -> str:
    """PREVIEW (writes nothing): bulk tagging of a precise perimeter. set_tags = {key: value} to add or replace,
    remove_keys = keys to delete. Perimeter = same filters as search_resources (tags = 'Key=Value', 'Key!=Value',
    'Key', '!Key'). Values are checked against the referential. A valid existing value is kept unless overwrite=true.
    Exempted resources are left out. Returns a plan shown to the user as a card; the user validates or cancels it."""
    _check(tool_context, "remediation:propose")
    changes = [{"op": "set", "key": k, "value": v} for k, v in (set_tags or {}).items()] + \
              [{"op": "remove", "key": k} for k in (remove_keys or [])]
    actor = tool_context.invocation_state.get("actor", "copilot")
    return _plan_out(lambda db: copilot_plans.tag_plan(
        db, actor, _scope(account, service, resource_type, region, text, tags), changes, bool(overwrite)))


@tool(context=True)
def preview_fix(tool_context: ToolContext, account: str = "", service: str = "", resource_type: str = "",
                region: str = "", text: str = "", tags: list[str] | None = None, keys: list[str] | None = None,
                use_ai: bool = False) -> str:
    """PREVIEW (writes nothing): on-demand correction of the non-compliant resources of a perimeter with the
    suggestion pipeline (referential rules, business skills, linked resources and neighbours; with use_ai=true the
    LLM also answers for what is left, up to 40 resources). keys = only these tag keys. Returns a plan card with
    every proposed value, its source and confidence; the user validates or cancels it."""
    _check(tool_context, "remediation:propose")
    actor = tool_context.invocation_state.get("actor", "copilot")
    return _plan_out(lambda db: copilot_plans.fix_plan(
        db, actor, _scope(account, service, resource_type, region, text, tags), keys, bool(use_ai)))


@tool(context=True)
def preview_apply_proposals(tool_context: ToolContext, account: str = "", service: str = "", resource_type: str = "",
                            region: str = "", tags: list[str] | None = None, status: Literal["pending", "approved"] = "pending",
                            min_confidence: float = 0.0, source: str = "", keys: list[str] | None = None) -> str:
    """PREVIEW (writes nothing): apply existing remediation proposals of a perimeter. min_confidence 0-1;
    source = rule|skill|neighbour|ai|hybrid|manual; keys = only proposals touching these tag keys. Returns a plan card;
    the proposals are applied on AWS only when the user validates it."""
    _check(tool_context, "remediation:apply")
    actor = tool_context.invocation_state.get("actor", "copilot")
    return _plan_out(lambda db: copilot_plans.proposals_plan(
        db, actor, _scope(account, service, resource_type, region, "", tags), status,
        max(0.0, min(1.0, float(min_confidence or 0))), source, keys))


@tool(context=True)
def preview_exemption(tool_context: ToolContext, action: Literal["waive", "lift"], reason: str = "", account: str = "",
                      service: str = "", resource_type: str = "", region: str = "", text: str = "",
                      tags: list[str] | None = None) -> str:
    """PREVIEW (writes nothing): exempt the resources of a perimeter from compliance (action=waive, reason required)
    or lift their exemption (action=lift). Returns a plan card; nothing changes until the user validates it."""
    _check(tool_context, "inventory:waive")
    actor = tool_context.invocation_state.get("actor", "copilot")
    return _plan_out(lambda db: copilot_plans.exemption_plan(
        db, actor, _scope(account, service, resource_type, region, text, tags), action == "lift", reason))


@tool(context=True)
def preview_restore_regressions(tool_context: ToolContext, account: str = "", service: str = "", resource_type: str = "",
                                region: str = "", text: str = "", tags: list[str] | None = None,
                                include_invalid: bool = False) -> str:
    """PREVIEW (writes nothing): restore in one go the tags removed or changed by every OPEN (not closed) regression of
    a perimeter (no filter = all open regressions). Only referential keys are restored, one restore per resource (its
    latest regression). Skipped: tags changed since, already fixed, exempted resource, protected key. include_invalid=true
    also restores old values that violate today's referential (only if the user asks). Returns a plan card; nothing
    changes until the user validates it."""
    _check(tool_context, "remediation:propose")
    actor = tool_context.invocation_state.get("actor", "copilot")
    return _plan_out(lambda db: copilot_plans.regression_plan(
        db, actor, _scope(account, service, resource_type, region, text, tags), bool(include_invalid)))


READ_TOOLS = [compliance_overview, search_resources, tag_values, get_resource, suggest_tags, list_dimensions,
              get_dimension, list_regressions, attribution, list_proposals, agents_activity, value_cooccurrence]
PLAN_TOOLS = [preview_tag_change, preview_fix, preview_apply_proposals, preview_exemption, preview_restore_regressions]
TOOLS = READ_TOOLS + PLAN_TOOLS


def describe() -> list[dict]:
    """Public list of tools (shown in Settings → AI guardrails). Plan tools only prepare drafts for human validation."""
    return [{"name": t.tool_name, "description": (t.tool_spec.get("description") or "").split("\n")[0][:200],
             "read_only": t not in PLAN_TOOLS} for t in TOOLS]
