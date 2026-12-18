"""Agent skills on the inventory: preview, detection during runs, suggestions for the remediation engine."""
from __future__ import annotations

import fnmatch
import logging
from itertools import zip_longest

from sqlalchemy.orm import Session

from ..models.account import Account
from ..models.agent import Agent, AgentSkill
from ..models.inventory import Resource
from .skills import CompiledSkill, SkillError, Subject, compile_spec
from .taxonomy_service import load_taxonomy

log = logging.getLogger(__name__)

MAX_EXAMPLES = 8
PREVIEW_PIPELINE_MAX = 3000


def account_names(db: Session) -> dict[str, str]:
    return {a.id: a.name for a in db.query(Account.id, Account.name)}


def subject_of(res, accounts: dict[str, str]) -> Subject:
    return Subject(res.resource_type, getattr(res, "service", "") or res.resource_type.split(":")[0], res.region,
                   accounts.get(res.account_id, ""), getattr(res, "arn", ""), res.name or "", dict(res.tags))


def compile_skill(db: Session, skill: AgentSkill, tax=None) -> CompiledSkill:
    return compile_spec(skill.spec, skill_id=skill.id, name=skill.name, tax=tax or load_taxonomy(db))


def load_compiled(db: Session, agent_id: str) -> list[CompiledSkill]:
    """Enabled skills of an agent; a skill that no longer validates (referential changed) is skipped, not fatal."""
    tax = load_taxonomy(db)
    out = []
    for s in db.query(AgentSkill).filter(AgentSkill.agent_id == agent_id, AgentSkill.enabled.is_(True)) \
            .order_by(AgentSkill.created_at):
        try:
            out.append(compile_skill(db, s, tax))
        except SkillError as e:
            log.warning("Skill %s (%s) skipped: %s", s.name, s.id, e)
    return out


def _scope_query(db: Session, account_ids: list[str]):
    q = db.query(Resource).filter(Resource.deleted_at.is_(None), Resource.waived.is_(False))
    if account_ids:
        q = q.filter(Resource.account_id.in_(account_ids))
    return q


def _type_ok(patterns: list[str], resource_type: str) -> bool:
    return not patterns or any(fnmatch.fnmatchcase(resource_type, p) for p in patterns)


def evaluate_scope(db: Session, account_ids: list[str], resource_types: list[str], skills: list[CompiledSkill],
                   examples: int = MAX_EXAMPLES) -> tuple[dict[str, dict], list[str]]:
    """Run skills on every live resource of the agent scope. Returns per-skill stats and violating resource ids."""
    accounts = account_names(db)
    stats = {s.id or "draft": {"skill_id": s.id, "name": s.name, "in_scope": 0, "matched": 0, "violated": 0, "fixable": 0,
                               "unresolved": 0, "fallback": 0, "examples": []} for s in skills}
    hits: list[str] = []
    if not skills:
        return stats, hits
    for res in _scope_query(db, account_ids).yield_per(1000):
        if not _type_ok(resource_types, res.resource_type):
            continue
        subject = subject_of(res, accounts)
        hit_any = False
        for s in skills:
            st = stats[s.id or "draft"]
            st["in_scope"] += 1
            h = s.run(subject)
            if not h.applies:
                continue
            st["matched"] += 1
            if not h.violated:
                continue
            hit_any = True
            st["violated"] += 1
            st["fixable" if h.resolves else "unresolved"] += 1
            if not h.resolves and h.fallback:
                st["fallback"] += 1
            # Half fixable / half not, one per resource type first, so the sample shows every outcome.
            bucket = st.setdefault("_ex", {True: [], False: []})[h.resolves]
            types = st.setdefault("_types", {True: set(), False: set()})[h.resolves]
            if len(bucket) < examples and (res.resource_type not in types or len(bucket) < examples // 2):
                types.add(res.resource_type)
                bucket.append({"resource_id": res.id, "name": res.name or res.resource_id, "resource_type": res.resource_type,
                               "account": accounts.get(res.account_id, ""), "failed": h.failed[:3],
                               "changes": h.changes[:5], "fallback": h.fallback[:3]})
        if hit_any:
            hits.append(res.id)
    for st in stats.values():
        ex = st.pop("_ex", {True: [], False: []})
        st.pop("_types", None)
        half = examples // 2
        fix, other = ex[True], ex[False]
        st["examples"] = (fix[:max(half, examples - len(other))] + other)[:examples]
    return stats, hits


def preview(db: Session, agent: Agent, skill: CompiledSkill) -> dict:
    """Skill stats on the agent scope, plus how the agent would really fix each breach (skill fix, neighbour vote, AI,
    then the skill's default) — the same pipeline as a run, without calling the LLM."""
    from ..ai.engine import Engine

    stats, hits = evaluate_scope(db, agent.account_ids, agent.resource_types, [skill])
    st = next(iter(stats.values()))
    keys = {k.lower() for k in skill.check_keys} | {f.key.lower() for f in skill.fixes}
    engine = Engine(db, use_ai=False, skills=[skill])
    origin = {"skill": 0, "neighbour": 0, "ai": 0, "none": 0}
    ai_default = 0
    samples: dict[str, list] = {k: [] for k in origin}
    accounts = account_names(db)
    sample = hits[:PREVIEW_PIPELINE_MAX]
    for i in range(0, len(sample), 500):
        for res in db.query(Resource).filter(Resource.id.in_(sample[i:i + 500])):
            sugg, pend, _ev = engine.local(res)
            mine = [s for s in sugg if s.key.lower() in keys]
            open_keys = [k for k in (pend.keys if pend else []) if k.lower() in keys]
            fallback = engine.fallbacks(res, sugg) if open_keys else []
            kind = "ai" if open_keys else "neighbour" if any(s.source == "neighbour" for s in mine) else "skill" if mine else "none"
            origin[kind] += 1
            ai_default += 1 if fallback else 0
            seen_types = {x["resource_type"] for x in samples[kind]}
            if len(samples[kind]) < MAX_EXAMPLES and (len(samples[kind]) < 2 or res.resource_type not in seen_types):
                samples[kind].append({
                    "resource_id": res.id, "name": res.name or res.resource_id, "resource_type": res.resource_type,
                    "account": accounts.get(res.account_id, ""), "origin": kind, "open_keys": open_keys,
                    "changes": [{"op": s.op, "key": s.key, "from": s.current, "to": s.value, "source": s.source} for s in mine][:5],
                    "fallback": [{"key": s.key, "to": s.value} for s in fallback][:3],
                })
    st["by_origin"] = origin
    st["ai_default"] = ai_default
    st["pipeline_sampled"] = len(hits) > len(sample)
    # Round-robin across outcomes so every way of fixing shows up in the sample.
    st["examples"] = [x for group in zip_longest(*samples.values()) for x in group if x][:MAX_EXAMPLES + 2]
    return st
