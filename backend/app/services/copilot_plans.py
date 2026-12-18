"""
Change plans prepared by the copilot. A preview tool computes the exact diff on a scope and stores it as a draft;
nothing is written (AWS or Tagrail) until the plan's author validates it. Validation goes through the usual path:
proposals → (approval) → apply via the tagger, audited, with rollback data kept on each proposal.
"""
from __future__ import annotations

import difflib
import fnmatch
import json
import re
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from ..ai import digest, llm, redact
from ..models.account import Account
from ..models.ai import CopilotPlan
from ..models.inventory import Resource, ResourceEvent
from ..models.remediation import Proposal
from . import apply_campaign, audit, jobs, regression_revert, waivers
from .rules_engine import AWS_MAX_KEY_LEN, validate_tag_key, validate_value
from .settings_service import get_platform_settings
from .taxonomy_service import load_taxonomy

PLAN_TTL = timedelta(minutes=30)
MAX_PLAN = 2000
MAX_AI_RESOURCES = 40
SAMPLES = 5
MAX_FILTER_VALUE = 64
CONFIRM_ABOVE = 50  # above this many resources, or with any removal / overwrite, the author types a confirmation


class PlanError(Exception):
    def __init__(self, status_code: int, detail: str, **info):
        super().__init__(detail)
        self.status_code, self.detail, self.info = status_code, detail, info


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


# ── Scope ─────────────────────────────────────────────────────────────────

def parse_tag_filter(expr: str) -> tuple[str, str, str | None]:
    """'Key=Value' | 'Key!=Value' | 'Key' (present, non-empty) | '!Key' (missing or empty)."""
    expr = (expr or "").strip()
    if expr.startswith("!") and "=" not in expr:
        return expr[1:].strip(), "missing", None
    if "!=" in expr:
        k, v = expr.split("!=", 1)
        return k.strip(), "ne", v.strip()
    if "=" in expr:
        k, v = expr.split("=", 1)
        return k.strip(), "eq", v.strip()
    return expr, "exists", None


# Characters AWS allows in tag keys and values (letters, digits, spaces and + - = . _ : / @).
_TAG_CHARS = re.compile(r"[\w +\-=.:/@]*")


def _checked_filter(expr: str) -> tuple[str, str, str | None]:
    """A scope filter ends up as a chip on the plan card: reject a key AWS would refuse (aws: allowed, reading only)
    and a value longer than MAX_FILTER_VALUE."""
    key, op, value = parse_tag_filter(expr)
    readable = key[4:] if key.lower().startswith("aws:") else key
    if not validate_tag_key(readable) or len(key) > AWS_MAX_KEY_LEN or not _TAG_CHARS.fullmatch(key):
        raise PlanError(400, f"Invalid tag key in scope filter: '{key[:64]}'.")
    if value is not None and (len(value) > MAX_FILTER_VALUE or not _TAG_CHARS.fullmatch(value)):
        raise PlanError(400, f"Invalid value for '{key}' in scope filter (at most {MAX_FILTER_VALUE} characters).")
    return key, op, value


def _tag_ok(tags: dict, key: str, op: str, value: str | None) -> bool:
    lower = {k.lower(): (v or "").strip() for k, v in tags.items()}
    cur = lower.get(key.lower(), "")
    if op == "missing":
        return not cur
    if op == "exists":
        return bool(cur)
    same = cur.lower() == (value or "").lower()
    return same if op == "eq" else not same


def _accounts(db: Session, ref: str) -> dict[str, str]:
    rows = {a.id: a.name for a in db.query(Account.id, Account.name)}
    if not ref:
        return rows
    ref_l = ref.strip().lower()
    exact = {i: n for i, n in rows.items() if i == ref or n.lower() == ref_l}
    found = exact or {i: n for i, n in rows.items() if ref_l in n.lower()}
    if not found:
        raise PlanError(404, f"No AWS account matches '{ref}'.", accounts=sorted(rows.values()))
    return found


def resolve_scope(db: Session, scope: dict) -> tuple[list[Resource], dict]:
    accounts = _accounts(db, scope.get("account") or "")
    filters = [_checked_filter(str(t)) for t in scope.get("tags") or [] if str(t).strip()]
    q = db.query(Resource).filter(Resource.deleted_at.is_(None))
    if scope.get("account"):
        q = q.filter(Resource.account_id.in_(list(accounts)))
    for col in ("service", "region"):
        if scope.get(col):
            q = q.filter(getattr(Resource, col) == scope[col])
    rtype = scope.get("resource_type") or ""
    if rtype and not any(c in rtype for c in "*?["):
        q = q.filter(Resource.resource_type == rtype)
    if scope.get("text"):
        like = f"%{scope['text']}%"
        q = q.filter(Resource.name.ilike(like) | Resource.arn.ilike(like))
    if scope.get("compliant") is not None:
        q = q.filter(Resource.compliant.is_(bool(scope["compliant"])))
    if scope.get("issue_key"):
        q = q.filter(Resource.violation_keys.like(f"%,{str(scope['issue_key']).replace('%', '')},%"))
    out, waived = [], 0
    for r in q.yield_per(1000):
        if rtype and not fnmatch.fnmatchcase(r.resource_type, rtype):
            continue
        if not all(_tag_ok(r.tags, k, op, v) for k, op, v in filters):
            continue
        if r.waived and not scope.get("include_waived"):
            waived += 1
            continue
        out.append(r)
    chips = []
    if scope.get("account"):
        chips.append(f"account: {', '.join(sorted(accounts.values()))}")
    for col in ("service", "resource_type", "region"):
        if scope.get(col):
            chips.append(f"{col}: {scope[col]}")
    if scope.get("text"):
        chips.append(f"name ~ {scope['text']}")
    chips += [f"tag {t}" for t in scope.get("tags") or []]
    if scope.get("compliant") is not None:
        chips.append("compliant" if scope["compliant"] else "non-compliant")
    if scope.get("issue_key"):
        chips.append(f"issue: {scope['issue_key']}")
    return out, {"chips": chips or ["all resources"], "waived_excluded": waived, "account_names": accounts}


def _brief(r: Resource, names: dict[str, str]) -> dict:
    return {"resource_id": r.id, "name": redact.scrub(r.name or r.resource_id or r.arn)[:160], "type": r.resource_type,
            "region": r.region, "account": names.get(r.account_id, "")}


def _too_many(resources: list[Resource], names: dict[str, str]) -> PlanError:
    by_acc = Counter(names.get(r.account_id, "?") for r in resources)
    by_type = Counter(r.resource_type for r in resources)
    return PlanError(413, f"{len(resources)} resources match: more than the {MAX_PLAN} a plan may hold. Narrow the scope.",
                     total=len(resources), by_account=by_acc.most_common(10), by_type=by_type.most_common(10))


def _protected(db: Session) -> set[str]:
    return {k.lower() for k in get_platform_settings(db).copilot_protected_keys}


def _writable_key(db: Session, key: str) -> str:
    """The copilot only writes keys of the referential, never a protected one."""
    key = (key or "").strip()
    dims = {d.key.lower(): d.key for d in digest.active_dimensions(db)}
    canon = dims.get(key.lower())
    if canon is None or not validate_tag_key(canon):
        raise PlanError(422, f"'{key}' is not a key of the tag referential: the copilot only writes referential keys.",
                        keys=sorted(dims.values())[:50])
    if canon.lower() in _protected(db):
        raise PlanError(422, f"'{canon}' is a protected key: the copilot may not change it.")
    return canon


def _writable_keys(db: Session) -> set[str]:
    return {d.key.lower() for d in digest.active_dimensions(db) if validate_tag_key(d.key)} - _protected(db)


def _empty(db: Session) -> set[str]:
    return {v.strip().lower() for v in get_platform_settings(db).empty_values} | {""}


def _is_overwrite(tax, empty: set[str], key: str, cur: str | None, new: str | None) -> bool:
    """Replacing a valid, filled value of the referential (what the typed confirmation guards)."""
    return (cur is not None and cur != new and cur.strip().lower() not in empty
            and validate_value(tax, key, cur) == (True, cur))


def _closest(tax, key: str, value: str) -> list[str]:
    dim = tax.dimension(key)
    if dim is None or not dim.values:
        return []
    canon = {v.value.lower(): v.value for v in dim.values}
    return [canon[c] for c in difflib.get_close_matches(value.lower(), list(canon), n=3, cutoff=0.4)]


def _new_plan(db: Session, kind: str, actor: str, title: str, params: dict, items: list[dict], summary: dict) -> CopilotPlan:
    plan = CopilotPlan(kind=kind, title=title[:300], created_by=actor, expires_at=utcnow() + PLAN_TTL,
                       params_json=json.dumps(params, default=str), items_json=json.dumps(items, default=str),
                       summary_json=json.dumps(summary, default=str))
    db.add(plan)
    db.commit()
    return plan


def _groups(items: list[dict]) -> list[dict]:
    g: Counter = Counter()
    for it in items:
        for c in it["changes"]:
            g[(c["key"], c.get("op", "set"), c.get("from"), c.get("to"))] += 1
    return [{"key": k, "op": op, "from": f, "to": t, "count": n} for (k, op, f, t), n in g.most_common(30)]


# ── Plans ─────────────────────────────────────────────────────────────────

def tag_plan(db: Session, actor: str, scope: dict, changes: list[dict], overwrite: bool = False) -> CopilotPlan:
    """Set / remove tags on every resource of a scope."""
    tax = load_taxonomy(db)
    sens = digest.sensitive_keys(digest.active_dimensions(db))
    empty = _empty(db)
    wanted = []
    for c in changes or []:
        op = c.get("op", "set")
        if op not in ("set", "remove"):
            raise PlanError(422, f"Invalid change {c!r}: op must be set|remove.")
        key = _writable_key(db, str(c.get("key", "")))
        if op == "set":
            ok, value = validate_value(tax, key, str(c.get("value", "")))
            if not ok:
                raise PlanError(422, f"'{c.get('value')}' is not an allowed value for {key}.",
                                closest=_closest(tax, key, str(c.get("value", ""))))
            wanted.append(("set", key, value))
        else:
            wanted.append(("remove", key, None))
    if not wanted:
        raise PlanError(422, "No change requested.")
    resources, info = resolve_scope(db, scope)
    if not resources:
        raise PlanError(404, "No resource matches this scope.", scope=info["chips"], waived_excluded=info["waived_excluded"])
    names = {a.id: a.name for a in db.query(Account.id, Account.name)}
    items, skipped, samples, overwrites = [], Counter(), {}, 0
    for r in resources:
        tags, diff, reason = r.tags, [], None
        for op, key, value in wanted:
            cur = tags.get(key)
            if op == "remove":
                if key in tags:
                    diff.append({"op": "remove", "key": key, "from": cur, "to": None})
                else:
                    reason = reason or "absent"
                continue
            if cur == value:
                reason = reason or "already"
                continue
            has_valid = _is_overwrite(tax, empty, key, cur, value)
            if has_valid and not overwrite:
                reason = reason or "has_valid_value"
                continue
            overwrites += has_valid
            diff.append({"op": "set", "key": key, "from": cur, "to": value, "overwrite": has_valid})
        if diff:
            items.append(_brief(r, names) | {"changes": diff})
        else:
            skipped[reason] += 1
            samples.setdefault(reason, []).append(redact.scrub(r.name or r.arn)[:80])
    if len(items) > MAX_PLAN:
        raise _too_many([db.get(Resource, i["resource_id"]) for i in items], names)
    masked = [it | {"changes": [c | {"from": redact.tag_value(c["key"], c["from"], sens),
                                     "to": redact.tag_value(c["key"], c["to"], sens)} for c in it["changes"]]}
              for it in items]
    summary = {"scope": info["chips"], "matched": len(resources), "resources": len(items),
               "changes": sum(len(i["changes"]) for i in items), "overwrites": overwrites,
               "skipped": dict(skipped), "skipped_samples": {k: v[:SAMPLES] for k, v in samples.items()},
               "waived_excluded": info["waived_excluded"], "groups": _groups(masked)}
    label = ", ".join(f"{k}={redact.tag_value(k, v, sens)}" if op == "set" else f"-{k}" for op, k, v in wanted)
    # Titles are built from validated parameters only: never from the model's text nor free scope filters.
    return _new_plan(db, "tag", actor, f"Tag {label}",
                     {"scope": scope, "changes": wanted, "overwrite": overwrite}, items, summary)


def fix_plan(db: Session, actor: str, scope: dict, keys: list[str] | None = None, use_ai: bool = False) -> CopilotPlan:
    """Run the suggestion pipeline (rules → neighbours → optionally the LLM) on a scope and keep what it found."""
    from ..ai import engine as eng

    keys = [_writable_key(db, k) for k in keys or []]
    resources, info = resolve_scope(db, scope | {"compliant": False} if scope.get("compliant") is None else scope)
    if not resources:
        raise PlanError(404, "No non-compliant resource matches this scope.", scope=info["chips"])
    names = {a.id: a.name for a in db.query(Account.id, Account.name)}
    if len(resources) > MAX_PLAN:
        raise _too_many(resources, names)
    e = eng.Engine(db, use_ai=use_ai, only_keys=keys or None)
    found: dict[str, list] = {}
    pending = []
    for r in resources:
        sugg, pend, _ev = e.local(r)
        found[r.id] = sugg
        if pend:
            pending.append(pend)
    ai_note, ai_used = None, 0
    if pending and use_ai and e.use_ai:
        try:
            llm.ensure_budget(db, 2000)
            e.prepare_ai()
            todo = pending[:MAX_AI_RESOURCES]
            ai_used = len(todo)
            batches = [todo[i:i + eng.AI_BATCH] for i in range(0, len(todo), eng.AI_BATCH)]
            usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
            with ThreadPoolExecutor(max_workers=3) as pool:
                for out, u in pool.map(e.ai_batch, batches):
                    for rid, items in out.items():
                        found.setdefault(rid, []).extend(items)
                    for k in usage:
                        usage[k] += u.get(k, 0)
            llm.record(db, "copilot", usage, actor)
            if len(pending) > MAX_AI_RESOURCES:
                ai_note = f"AI limited to {MAX_AI_RESOURCES} of {len(pending)} resources; run an agent for the rest."
        except llm.AIUnavailable as ex:
            ai_note = str(ex)
    elif pending and use_ai:
        ai_note = "AI is not enabled: rules and neighbours only."
    sens = e.sensitive
    writable = _writable_keys(db)
    tax, empty = load_taxonomy(db), _empty(db)
    items, by_source, unresolved = [], Counter(), 0
    for r in resources:
        sugg = [s for s in found.get(r.id, []) if s.key.lower() in writable]
        if not sugg:
            unresolved += 1
            continue
        changes = []
        for s in sugg:
            by_source[s.source] += 1
            changes.append({"op": s.op, "key": s.key, "from": s.current, "to": s.value, "source": s.source,
                            "overwrite": s.op == "set" and _is_overwrite(tax, empty, s.key, s.current, s.value),
                            "confidence": s.confidence, "evidence": [x.get("text") or x.get("value") or x.get("group")
                                                                     for x in s.evidence][:2]})
        items.append(_brief(r, names) | {"changes": changes, "confidence": min(c["confidence"] for c in changes)})
    masked = [it | {"changes": [c | {"from": redact.tag_value(c["key"], c["from"], sens),
                                     "to": redact.tag_value(c["key"], c["to"], sens)} for c in it["changes"]]}
              for it in items]
    summary = {"scope": info["chips"], "matched": len(resources), "resources": len(items),
               "changes": sum(len(i["changes"]) for i in items),
               "overwrites": sum(1 for i in items for c in i["changes"] if c["overwrite"]),
               "skipped": {"no_suggestion": unresolved} if unresolved else {}, "by_source": dict(by_source),
               "ai_resources": ai_used, "note": ai_note, "groups": _groups(masked),
               "waived_excluded": info["waived_excluded"]}
    if not items:
        raise PlanError(404, "No stage found a value for these resources.", **summary)
    head = f"Fix {', '.join(keys)}" if keys else "Fix missing / invalid tags"
    return _new_plan(db, "fix", actor, head + (" (AI)" if use_ai else ""),
                     {"scope": scope, "keys": keys, "use_ai": use_ai}, items, summary)


def proposals_plan(db: Session, actor: str, scope: dict, status: str = "pending", min_confidence: float = 0.0,
                   source: str = "", keys: list[str] | None = None) -> CopilotPlan:
    resources, info = resolve_scope(db, scope)
    ids = {r.id: r for r in resources}
    names = {a.id: a.name for a in db.query(Account.id, Account.name)}
    wanted = {k.lower() for k in keys or []}
    writable, tax, empty = _writable_keys(db), load_taxonomy(db), _empty(db)
    items, blocked = [], 0
    rids = list(ids)
    for i in range(0, len(rids), 500):
        q = db.query(Proposal).filter(Proposal.resource_id.in_(rids[i:i + 500]), Proposal.status == status,
                                      Proposal.confidence >= float(min_confidence or 0))
        if source:
            q = q.filter(Proposal.source == source)
        for p in q:
            if wanted and not any(c["key"].lower() in wanted for c in p.changes):
                continue
            if any(c["key"].lower() not in writable for c in p.changes):
                blocked += 1  # touches a key outside the referential or a protected one
                continue
            items.append(_brief(ids[p.resource_id], names) | {
                "proposal_id": p.id, "source": p.source, "confidence": p.confidence, "own": p.created_by == actor,
                "changes": [{k: c.get(k) for k in ("op", "key", "from", "to", "source", "confidence")}
                            | {"overwrite": c.get("op", "set") == "set"
                               and _is_overwrite(tax, empty, c["key"], c.get("from"), c.get("to"))}
                            for c in p.changes]})
    if not items:
        raise PlanError(404, "No open proposal matches these filters.", scope=info["chips"], protected_keys=blocked)
    if len(items) > MAX_PLAN:
        raise _too_many([ids[i["resource_id"]] for i in items], names)
    sens = digest.sensitive_keys(digest.active_dimensions(db))
    masked = [it | {"changes": [c | {"from": redact.tag_value(c["key"], c["from"], sens),
                                     "to": redact.tag_value(c["key"], c["to"], sens)} for c in it["changes"]]}
              for it in items]
    summary = {"scope": info["chips"] + [f"status: {status}", f"confidence ≥ {round(float(min_confidence or 0) * 100)}%"]
               + ([f"source: {source}"] if source else []), "matched": len(resources), "resources": len(items),
               "changes": sum(len(i["changes"]) for i in items),
               "overwrites": sum(1 for i in items for c in i["changes"] if c["overwrite"]),
               "skipped": {"protected_keys": blocked} if blocked else {},
               "by_source": dict(Counter(i["source"] for i in items)), "groups": _groups(masked),
               "own": sum(1 for i in items if i["own"]), "waived_excluded": info["waived_excluded"]}
    return _new_plan(db, "proposals", actor, f"Apply {len(items)} proposal(s)",
                     {"scope": scope, "status": status, "min_confidence": min_confidence, "source": source,
                      "keys": keys or []}, items, summary)


def exemption_plan(db: Session, actor: str, scope: dict, lift: bool, reason: str = "") -> CopilotPlan:
    if not lift and len((reason or "").strip()) < 3:
        raise PlanError(422, "An exemption needs a reason (at least 3 characters).")
    resources, info = resolve_scope(db, scope | {"include_waived": True})
    targets = [r for r in resources if r.waived == lift]
    if not targets:
        raise PlanError(404, "No exempted resource in this scope." if lift else "Every resource of this scope is already exempted.",
                        scope=info["chips"])
    names = {a.id: a.name for a in db.query(Account.id, Account.name)}
    if len(targets) > MAX_PLAN:
        raise _too_many(targets, names)
    items = [_brief(r, names) | {"changes": [], "waiver_reason": redact.scrub(r.waiver_reason or "")[:200] if lift else None}
             for r in targets]
    summary = {"scope": info["chips"], "matched": len(resources), "resources": len(items), "changes": 0, "overwrites": 0,
               "skipped": {"already": len(resources) - len(targets)} if len(resources) > len(targets) else {},
               "reasons": dict(Counter(i["waiver_reason"] for i in items).most_common(8)) if lift else {},
               "reason": reason.strip()[:500], "groups": []}
    kind = "unwaive" if lift else "waive"
    return _new_plan(db, kind, actor, "Lift exemptions" if lift else "Exempt resources",
                     {"scope": scope, "reason": reason.strip()[:500]}, items, summary)


def _revert_ids(db: Session, event_ids: list[str], include_invalid: bool) -> tuple[list[dict], list[dict]]:
    """regression_revert preview split into (restorable now, skipped); a protected key blocks the whole restore."""
    protected = _protected(db)
    keep, skipped = [], []
    for it in regression_revert.preview(db, event_ids):
        if any(c["key"].lower() in protected for c in it["changes"]):
            skipped.append(it | {"status": "protected_keys"})
        elif it["status"] == "ok" or (include_invalid and it["status"] == "invalid_before"):
            keep.append(it)
        else:
            skipped.append(it)
    return keep, skipped


def regression_plan(db: Session, actor: str, scope: dict, include_invalid: bool = False) -> CopilotPlan:
    """Restore the tags removed or changed by every open regression of a scope (same rules as regression_revert)."""
    resources, info = resolve_scope(db, scope | {"include_waived": True})
    rids = [r.id for r in resources]
    event_ids: list[str] = []
    for i in range(0, len(rids), 500):
        event_ids += [e for (e,) in db.query(ResourceEvent.id).filter(
            ResourceEvent.resource_id.in_(rids[i:i + 500]), ResourceEvent.kind == "regression",
            ResourceEvent.closed_at.is_(None))]
    if not event_ids:
        raise PlanError(404, "No open regression in this scope.", scope=info["chips"])
    keep, skipped = _revert_ids(db, event_ids, include_invalid)
    latest: dict[str, dict] = {}
    for it in keep:  # one restore per resource: its latest regression
        prev = latest.get(it["resource"]["id"])
        if prev is None or (it["at"] or "") > (prev["at"] or ""):
            latest[it["resource"]["id"]] = it
    skip_count = Counter(it["status"] for it in skipped) + Counter({"superseded": len(keep) - len(latest)})
    samples: dict[str, list[str]] = {}
    for it in skipped:
        samples.setdefault(it["status"], []).append(redact.scrub(it["resource"]["name"] or "")[:80])
    by_id = {r.id: r for r in resources}
    names = {a.id: a.name for a in db.query(Account.id, Account.name)}
    tax, empty = load_taxonomy(db), _empty(db)
    items = [_brief(by_id[rid], names) | {
        "event_id": it["event_id"], "regression_at": it["at"], "actor": redact.text(it["actor"]),
        "changes": [{"op": "set", "key": c["key"], "from": c["from"], "to": c["to"], "source": regression_revert.SOURCE,
                     "confidence": 1.0, "valid": c["valid"],
                     "overwrite": _is_overwrite(tax, empty, c["key"], c["from"], c["to"])} for c in it["changes"]]}
        for rid, it in latest.items()]
    if not items:
        raise PlanError(404, "None of the open regressions of this scope can be restored.", scope=info["chips"],
                        skipped=dict(skip_count))
    if len(items) > MAX_PLAN:
        raise _too_many([by_id[i["resource_id"]] for i in items], names)
    sens = digest.sensitive_keys(digest.active_dimensions(db))
    masked = [it | {"changes": [c | {"from": redact.tag_value(c["key"], c["from"], sens),
                                     "to": redact.tag_value(c["key"], c["to"], sens)} for c in it["changes"]]}
              for it in items]
    summary = {"scope": info["chips"] + ["open regressions"] + (["incl. invalid old values"] if include_invalid else []),
               "matched": len(event_ids), "resources": len(items), "changes": sum(len(i["changes"]) for i in items),
               "overwrites": sum(1 for i in items for c in i["changes"] if c["overwrite"]),
               "invalid": sum(1 for i in items for c in i["changes"] if not c["valid"]),
               "skipped": {k: n for k, n in skip_count.items() if n},
               "skipped_samples": {k: v[:SAMPLES] for k, v in samples.items()},
               "by_source": {regression_revert.SOURCE: len(items)}, "groups": _groups(masked), "waived_excluded": 0}
    return _new_plan(db, "revert", actor, f"Restore {len(items)} open regression(s)",
                     {"scope": scope, "include_invalid": include_invalid}, items, summary)


# ── Read / apply ──────────────────────────────────────────────────────────

def plan_to_dict(db: Session, plan: CopilotPlan) -> dict:
    job = None
    if plan.job_id:
        from ..models.remediation import Job

        j = db.get(Job, plan.job_id)
        job = jobs.job_to_dict(j) if j else None
        if plan.status == "applying" and job and job["status"] != "running":
            plan.status = "done"
            plan.result_json = json.dumps(plan.result | {"job_status": job["status"]}, default=str)
            db.commit()
    status = plan.status
    if status == "draft" and _aware(plan.expires_at) < utcnow():
        status = "expired"
    sens = digest.sensitive_keys(digest.active_dimensions(db))
    items = [it | {"changes": [c | {"from": redact.tag_value(c["key"], c.get("from"), sens),
                                    "to": redact.tag_value(c["key"], c.get("to"), sens)} for c in it["changes"]]}
             for it in plan.items]
    return {"id": plan.id, "kind": plan.kind, "status": status, "title": plan.title, "params": plan.params,
            "summary": plan.summary, "items": items, "result": plan.result, "job": job,
            "created_by": plan.created_by, "created_at": _aware(plan.created_at).isoformat(),
            "expires_at": _aware(plan.expires_at).isoformat(), "four_eyes": get_platform_settings(db).four_eyes,
            "max": MAX_PLAN, "confirm_above": CONFIRM_ABOVE}


def brief(plan: CopilotPlan) -> dict:
    """What the model gets back from a preview tool."""
    s = plan.summary
    return {"plan_id": plan.id, "title": plan.title, "resources": s.get("resources"), "changes": s.get("changes"),
            "overwrites": s.get("overwrites"), "skipped": s.get("skipped"), "groups": s.get("groups", [])[:10],
            "by_source": s.get("by_source"), "note": s.get("note"), "scope": s.get("scope"),
            "sample": [{"name": i["name"], "type": i["type"], "account": i["account"]} for i in plan.items[:SAMPLES]],
            "next": "Shown to the user as a plan card with Validate / Proposals only / Cancel buttons. "
                    "NOTHING is applied until the user validates it in the card."}


def _start_apply(db: Session, ids: list[str], actor: str) -> str:
    max_parallel = get_platform_settings(db).max_parallel_accounts
    job_id = str(uuid.uuid4())

    def work(jdb: Session, progress, cancel) -> dict:
        return apply_campaign.run(jdb, ids, actor, auto_approve=True, max_parallel=max_parallel,
                                  progress=progress, cancel=cancel, job_id=job_id)

    return jobs.start_job(db, "apply", len(ids), actor, work, job_id=job_id).id


def _need(user, *perms: str) -> None:
    missing = [p for p in perms if not user.has_permission(p)]
    if missing:
        raise PlanError(403, f"Permission '{missing[0]}' required.")


def confirmation(db: Session, items: list[dict]) -> str | None:
    """Text the author must type before a large or destructive plan is applied (None = a click is enough).
    Overwrites are recomputed against the current referential, not only read from the stored flags."""
    tax, empty = load_taxonomy(db), _empty(db)
    risky = len(items) > CONFIRM_ABOVE or any(
        c.get("op") == "remove" or c.get("overwrite") or _is_overwrite(tax, empty, c["key"], c.get("from"), c.get("to"))
        for it in items for c in it["changes"])
    return str(len(items)) if risky else None


def apply_plan(db: Session, plan: CopilotPlan, user, mode: str, exclude: list[str], ip: str | None,
               confirm: str = "") -> CopilotPlan:
    if plan.created_by != user.email:
        raise PlanError(403, "Only the author of a plan can validate it.")
    if plan.status != "draft":
        raise PlanError(409, f"This plan is {plan.status}.")
    if _aware(plan.expires_at) < utcnow():
        raise PlanError(410, "This plan has expired: ask the copilot to prepare it again.")
    skip = set(exclude or [])
    items = [i for i in plan.items if i["resource_id"] not in skip]
    if not items:
        raise PlanError(422, "Every resource was excluded.")
    # Proposals-only on tag / fix / revert plans writes nothing: the confirmation guards what changes AWS or the inventory.
    writes = plan.kind not in ("tag", "fix", "revert") or (mode == "apply" and not get_platform_settings(db).four_eyes)
    expected = confirmation(db, items) if writes else None
    if expected and (confirm or "").strip() != expected:
        raise PlanError(428, f"Type {expected} (the number of resources) to confirm this plan.", expected=expected)
    # Claim the plan atomically: a double click (or two tabs) must never apply it twice.
    claimed = db.query(CopilotPlan).filter(CopilotPlan.id == plan.id, CopilotPlan.status == "draft")         .update({"status": "applying"}, synchronize_session=False)
    db.commit()
    if not claimed:
        db.refresh(plan)
        raise PlanError(409, f"This plan is {plan.status}.")
    db.refresh(plan)
    try:
        return _apply_claimed(db, plan, user, mode, items, ip)
    except Exception:
        db.rollback()
        # Nothing was launched: give the plan back to its author.
        db.query(CopilotPlan).filter(CopilotPlan.id == plan.id, CopilotPlan.status == "applying",
                                     CopilotPlan.job_id.is_(None)).update({"status": "draft"}, synchronize_session=False)
        db.commit()
        raise


def _apply_claimed(db: Session, plan: CopilotPlan, user, mode: str, items: list[dict], ip: str | None) -> CopilotPlan:
    four_eyes = get_platform_settings(db).four_eyes
    result: dict = {"mode": mode, "excluded": len(plan.items) - len(items)}
    job_id = None

    if plan.kind in ("tag", "fix"):
        _need(user, "remediation:propose")
        if mode == "apply" and four_eyes:
            mode = result["mode"] = "propose"  # the author may not approve their own changes
        if mode == "apply":
            _need(user, "remediation:approve", "remediation:apply")
        created, stale = [], 0
        for it in items:
            res = db.get(Resource, it["resource_id"])
            if res is None or res.deleted_at is not None:
                stale += 1
                continue
            tags = res.tags
            if any(tags.get(c["key"]) != c.get("from") for c in it["changes"]):
                stale += 1  # tags moved since the preview: never apply a diff computed on other values
                continue
            changes = [{"op": c.get("op", "set"), "key": c["key"], "from": c.get("from"), "to": c.get("to"),
                        "reason": f"copilot: {plan.title}"[:500], "confidence": c.get("confidence", 1.0),
                        "source": c.get("source", "manual"), "kind": c.get("source", "manual")} for c in it["changes"]]
            sources = {c["source"] for c in changes if c["op"] == "set"} or {"manual"}
            db.query(Proposal).filter(Proposal.resource_id == res.id, Proposal.status.in_(("pending", "approved"))) \
                .update({"status": "superseded"}, synchronize_session=False)
            prop = Proposal(resource_id=res.id, arn=res.arn, source=sources.pop() if len(sources) == 1 else "hybrid",
                            status="pending", changes_json=json.dumps(changes), before_tags_json=json.dumps(tags),
                            confidence=min(float(c["confidence"]) for c in changes), rationale=f"Copilot plan: {plan.title}"[:2000],
                            created_by=user.email, meta_json=json.dumps({"plan_id": plan.id}))
            db.add(prop)
            db.flush()
            created.append(prop.id)
        db.commit()
        result |= {"proposals": len(created), "stale": stale}
        if mode == "apply" and created:
            job_id = _start_apply(db, created, user.email)
    elif plan.kind == "revert":
        _need(user, "remediation:propose")
        if mode == "apply" and four_eyes:
            mode = result["mode"] = "propose"
        if mode == "apply":
            _need(user, "remediation:approve", "remediation:apply")
        include_invalid = bool(plan.params.get("include_invalid"))
        # Rebuilt from the events and the current inventory: a regression fixed or moved since the preview is skipped.
        keep, _ = _revert_ids(db, [it["event_id"] for it in items], include_invalid)
        props, _, replaced = regression_revert.create_proposals(db, [it["event_id"] for it in keep], user.email,
                                                                include_invalid) if keep else ([], [], [])
        result |= {"proposals": len(props), "stale": len(items) - len(props), "superseded": len(replaced),
                   "proposal_ids": [p.id for p in props]}
        if not props:
            raise PlanError(409, "None of these regressions can be restored any more (tags changed or already fixed).")
        if mode == "apply":
            job_id = _start_apply(db, [p.id for p in props], user.email)
    elif plan.kind == "proposals":
        _need(user, "remediation:apply", "remediation:approve")
        ids, own, closed, blocked = [], 0, 0, 0
        writable = _writable_keys(db)
        for it in items:
            p = db.get(Proposal, it["proposal_id"])
            if p is None or p.status not in ("pending", "approved"):
                closed += 1
            elif any(c["key"].lower() not in writable for c in p.changes):
                blocked += 1
            elif four_eyes and p.status == "pending" and p.created_by == user.email:
                own += 1
            else:
                ids.append(p.id)
        result |= {"proposals": len(ids), "four_eyes_skipped": own, "closed": closed, "protected_keys": blocked}
        if not ids:
            raise PlanError(409, "None of these proposals can be applied by you (closed meanwhile or four-eyes policy).")
        job_id = _start_apply(db, ids, user.email)
    elif plan.kind in ("waive", "unwaive"):
        _need(user, "inventory:waive")
        reason = plan.params.get("reason") or "Exempted from the copilot"
        n = 0
        for it in items:
            r = db.get(Resource, it["resource_id"])
            if r is None:
                continue
            if plan.kind == "waive" and not r.waived:
                waivers.waive(r, reason, user.email, db=db)
                db.query(Proposal).filter(Proposal.resource_id == r.id, Proposal.status.in_(("pending", "approved"))) \
                    .update({"status": "superseded"}, synchronize_session=False)
                n += 1
            elif plan.kind == "unwaive" and r.waived:
                waivers.clear(r, db, user.email, {"plan_id": plan.id})
                n += 1
        result |= {"resources": n}
    plan.status = "applying" if job_id else "proposed" if plan.kind in ("tag", "fix", "revert") else "done"
    plan.job_id = job_id
    plan.decided_at = utcnow()
    plan.result_json = json.dumps(result, default=str)
    db.commit()
    audit.record(db, user, f"copilot.plan_{plan.kind}", "copilot_plan", plan.id,
                 {"title": plan.title, "resources": len(items), "job_id": job_id, **result}, ip)
    return plan


def cancel_plan(db: Session, plan: CopilotPlan, user) -> CopilotPlan:
    if plan.created_by != user.email:
        raise PlanError(403, "Only the author of a plan can cancel it.")
    if plan.status != "draft":
        raise PlanError(409, f"This plan is {plan.status}.")
    plan.status = "cancelled"
    plan.decided_at = utcnow()
    db.commit()
    return plan
