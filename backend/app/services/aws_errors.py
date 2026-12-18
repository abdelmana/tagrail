"""AWS errors page: failed tag writes grouped by cause, fix snippets, retry after a fix on AWS, CSV, journal import."""
from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field
from sqlalchemy import and_, case, distinct, func, or_
from sqlalchemy.orm import Session

from ..models.account import Account
from ..models.inventory import Resource
from ..models.remediation import ApplyError, Proposal
from . import error_log, waivers
from .apply_errors import RETRYABLE_CAUSES, details
from .report_service import csv_cell

NONE = "none"  # filter value matching a missing action / type / account
MAX_ROWS = 50_000
MAX_RETRY = 5000
ROLE_PLACEHOLDER = "<TAGRAIL_ROLE_ARN>"
_SAFE = re.compile(r"^[A-Za-z0-9_-]+$")  # key id / region pasted into shell commands
_ARN = re.compile(r"^arn:(aws[a-z-]*):([a-z0-9-]+):([a-z0-9-]*):(\d{12})?:")


class ErrorFilter(BaseModel):
    cause: str = Field(default="", max_length=32)
    action: str = Field(default="", max_length=128)
    account_id: str = Field(default="", max_length=36)
    resource_type: str = Field(default="", max_length=128)
    status: str = Field(default="open", pattern="^(open|resolved|all)$")
    days: int = Field(default=0, ge=0, le=3650)  # 0 = whole history


def _match(q, column, value: str):
    if not value:
        return q
    return q.filter(column.is_(None)) if value == NONE else q.filter(column == value)


def query(db: Session, f: ErrorFilter, status: str | None = None, cols: tuple = ()):
    """Superseded attempts (a newer failure of the same resource) only appear in the resource history.
    cols: selected columns / aggregates instead of the (ApplyError, Resource) rows."""
    q = db.query(*(cols or (ApplyError, Resource))).select_from(ApplyError) \
        .outerjoin(Resource, Resource.id == ApplyError.resource_id) \
        .filter(or_(ApplyError.resolution.is_(None), ApplyError.resolution != "superseded"))
    q = _match(q, ApplyError.cause, f.cause)
    q = _match(q, ApplyError.missing_action, f.action)
    q = _match(q, ApplyError.account_id, f.account_id)
    q = _match(q, ApplyError.resource_type, f.resource_type)
    if f.days:
        q = q.filter(ApplyError.at >= datetime.now(timezone.utc) - timedelta(days=f.days))
    status = status or f.status
    if status == "open":
        q = q.filter(ApplyError.resolved_at.is_(None), Resource.deleted_at.is_(None))
    elif status == "resolved":
        q = q.filter(or_(ApplyError.resolved_at.isnot(None), Resource.deleted_at.isnot(None)))
    return q


def is_open(e: ApplyError, r: Resource | None) -> bool:
    return e.resolved_at is None and (r is None or r.deleted_at is None)


def _open():
    """SQL counterpart of is_open (Resource is outer-joined by query)."""
    return and_(ApplyError.resolved_at.is_(None), Resource.deleted_at.is_(None))


def _names(db: Session) -> dict[str, str]:
    return {a: n for a, n in db.query(Account.id, Account.name)}


_GROUP_COLS = {"account": (ApplyError.account_id,), "type": (ApplyError.resource_type,),
               "cause": (ApplyError.cause, ApplyError.missing_action)}
_LAST = func.max(ApplyError.at)
_TARGET = func.coalesce(ApplyError.resource_id, ApplyError.arn, "")  # resource counted once
_ACCOUNT = func.coalesce(ApplyError.account_id, "")


def groups(db: Session, f: ErrorFilter, group_by: str) -> dict:
    """Groups of errors with open / resolved counts; kpi = open errors of the filter, whatever the status shown.
    Aggregated in SQL: no error row is loaded in Python."""
    names = _names(db)
    opened = case((_open(), 1), else_=0)
    month = datetime.now(timezone.utc) - timedelta(days=30)
    k_open, k_res, k_acc, k_month = query(db, f, "all", (
        func.sum(opened), func.count(distinct(case((_open(), _TARGET)))), func.count(distinct(case((_open(), _ACCOUNT)))),
        func.sum(case((ApplyError.resolved_at >= month, 1), else_=0)))).one()
    by_cause = dict(query(db, f, "all", (ApplyError.cause, func.count())).filter(_open()).group_by(ApplyError.cause).all())

    cols = _GROUP_COLS[group_by]
    n = len(cols)
    retryable = case((and_(_open(), ApplyError.cause.in_(sorted(RETRYABLE_CAUSES))), 1), else_=0)
    out: dict[tuple, dict] = {}
    for row in query(db, f, None, (*cols, func.sum(opened), func.count(), func.sum(retryable), _LAST,
                                   func.count(distinct(_TARGET)), func.count(distinct(_ACCOUNT)))) \
            .group_by(*cols).order_by(_LAST.desc()):
        k, (n_open, total, n_retry, last_at, n_res, n_acc) = tuple(row[:n]), row[n:]
        out[k] = {
            "key": "|".join(x or NONE for x in k), "cause": k[0] if group_by == "cause" else None,
            "action": k[1] if group_by == "cause" else None,
            "account_id": k[0] if group_by == "account" else None,
            "account_name": names.get(k[0] or "", "") if group_by == "account" else None,
            "resource_type": k[0] if group_by == "type" else None,
            "open": n_open or 0, "resolved": total - (n_open or 0), "last_at": last_at, "retryable": n_retry or 0,
            "resources": n_res, "accounts": n_acc,
            "_types": Counter(), "_causes": Counter(), "_policies": Counter(),
        }
    # Most recent first: on a tie, most_common keeps the value of the most recent error.
    for row in query(db, f, None, (*cols, ApplyError.resource_type, ApplyError.cause, ApplyError.policy, func.count())) \
            .group_by(*cols, ApplyError.resource_type, ApplyError.cause, ApplyError.policy).order_by(_LAST.desc()):
        g = out[tuple(row[:n])]
        rtype, cause, policy, count = row[n:]
        g["_types"][rtype or ""] += count
        g["_causes"][cause] += count
        if policy:
            g["_policies"][policy] += count
    items = []
    for g in out.values():
        g["types"] = [{"type": t, "count": c} for t, c in g.pop("_types").most_common(3)]
        g["causes"] = dict(g.pop("_causes"))
        g["policy"] = (g.pop("_policies").most_common(1) or [(None, 0)])[0][0]
        items.append(g)
    items.sort(key=lambda g: (-g["open"], -g["resolved"]))
    return {"items": items, "kpi": {"open": k_open or 0, "resources": k_res, "accounts": k_acc,
                                    "resolved_30d": k_month or 0, "by_cause": by_cause}}


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _status(e: ApplyError, r: Resource | None) -> str:
    if r is not None and r.deleted_at is not None and e.resolved_at is None:
        return "deleted"
    return e.resolution or "open"


def row_to_dict(e: ApplyError, r: Resource | None, names: dict[str, str], prop_status: str | None) -> dict:
    return {
        "id": e.id, "at": e.at, "cause": e.cause, "action": e.missing_action, "policy": e.policy, "principal": e.principal,
        "handled": e.handled, "status": _status(e, r), "resolved_at": e.resolved_at,
        "account_id": e.account_id, "account_name": names.get(e.account_id or "", ""), "aws_account_id": e.aws_account_id,
        "region": e.region, "resource_type": e.resource_type, "resource_id": e.resource_id, "name": e.name, "arn": e.arn,
        "proposal_id": e.proposal_id, "proposal_status": prop_status, "source": e.source,
        "changes": json.loads(e.changes_json or "[]"), "error": e.error,
        "waived": bool(r and r.waived), "waiver_by": r.waiver_by if r else None,
    }


def rows(db: Session, f: ErrorFilter, offset: int = 0, limit: int = 50) -> dict:
    q = query(db, f)
    page = q.order_by(ApplyError.at.desc()).offset(offset).limit(limit).all()
    pids = [e.proposal_id for e, _ in page if e.proposal_id]
    statuses = dict(db.query(Proposal.id, Proposal.status).filter(Proposal.id.in_(pids))) if pids else {}
    names = _names(db)
    return {"total": q.count(),
            "items": [row_to_dict(e, r, names, statuses.get(e.proposal_id or "")) for e, r in page]}


def history(db: Session, resource_id: str) -> list[dict]:
    names = _names(db)
    r = db.get(Resource, resource_id)
    return [row_to_dict(e, r, names, None) for e in db.query(ApplyError).filter(ApplyError.resource_id == resource_id)
            .order_by(ApplyError.at.desc()).limit(50)]


# ── Fix snippets (built from the errors themselves: role, accounts, regions, ARNs) ─────────────────────────────

def counterpart(action: str) -> str | None:
    """The IAM action that removes what `action` writes (Tagrail also removes tags)."""
    svc, _, name = action.partition(":")
    for a, b in (("AddTagsTo", "RemoveTagsFrom"), ("AddTags", "RemoveTags"), ("CreateTags", "DeleteTags"), ("Tag", "Untag")):
        if name.startswith(a):
            return f"{svc}:{b}{name[len(a):]}"
    return None


def _statement(sid: str, actions: list[str], resources: list[str] | str, principals: list[str] | None = None) -> dict:
    st: dict = {"Sid": sid, "Effect": "Allow"}
    if principals is not None:
        st["Principal"] = {"AWS": principals[0] if len(principals) == 1 else principals}
    st["Action"] = actions[0] if len(actions) == 1 else actions
    st["Resource"] = resources
    return st


def _scopes(arns: list[str]) -> list[str]:
    """arn:aws:svc:region:account:* for each distinct service / region / account of the failing resources."""
    out: list[str] = []
    for arn in arns:
        if (m := _ARN.match(arn or "")) and (s := f"arn:{m.group(1)}:{m.group(2)}:{m.group(3)}:{m.group(4) or ''}:*") not in out:
            out.append(s)
    return out[:20] or ["*"]


def _recent(sel, col) -> list:
    """Distinct non-empty values of a column, most recent error first."""
    return [v for v, in sel((col,)).filter(col.isnot(None)).group_by(col).order_by(_LAST.desc()).limit(MAX_ROWS) if v]


def _top(sel, col):
    """Most frequent value (None included), the most recent one on a tie."""
    return sel((col,)).group_by(col).order_by(func.count().desc(), _LAST.desc()).first()[0]


def fix(db: Session, f: ErrorFilter) -> dict:
    """What to change on AWS for a group of errors: kind (explained by the UI) and copyable snippets.
    Built from SQL aggregates and distinct values of the dominant cause, not from the error rows."""
    if not query(db, f, None, (func.count(),)).scalar():
        f = f.model_copy(update={"status": "all"})
    top = query(db, f, None, (ApplyError.cause, func.count())).group_by(ApplyError.cause) \
        .order_by(func.count().desc(), _LAST.desc()).first()
    if top is None:
        return {"kind": "none", "snippets": [], "principals": [], "accounts": [], "count": 0}
    cause, count = top

    def sel(cols: tuple):
        return query(db, f, None, cols).filter(ApplyError.cause == cause)

    principals = _recent(sel, ApplyError.principal)
    if not principals:
        ids = _recent(sel, ApplyError.account_id)
        roles = {a.id: a.role_arn for a in db.query(Account).filter(Account.id.in_(ids))}
        principals = list(dict.fromkeys(roles[a] for a in ids if roles.get(a)))
    out = {"cause": cause, "count": count, "principals": principals, "role_known": bool(principals),
           "accounts": sorted(_recent(sel, ApplyError.aws_account_id)),
           "regions": sorted(_recent(sel, ApplyError.region)), "snippets": [], "policy_arns": []}
    principals = principals or [ROLE_PLACEHOLDER]
    if cause != "AccessDenied":
        out["kind"] = cause
        if cause == "AssumeRole":
            out["snippets"].append({"id": "sso", "lang": "shell", "code": "aws sso login --profile <profile>"})
        return out
    policy = _top(sel, ApplyError.policy)
    actions = _recent(sel, ApplyError.missing_action)
    with_undo = list(dict.fromkeys(x for a in actions for x in (a, counterpart(a)) if x))
    out["policy"] = policy
    if policy == "resource":
        kms = sel((ApplyError.arn, ApplyError.region)).filter(ApplyError.resource_type.startswith("kms:")) \
            .group_by(ApplyError.arn, ApplyError.region).order_by(_LAST.desc()).limit(MAX_ROWS).all()
        out["kind"] = "kms_key_policy" if kms else "resource_policy"
        kms_actions = ["kms:TagResource", "kms:UntagResource", "kms:ListResourceTags"]
        st = _statement("TagrailTagging", kms_actions if kms else with_undo or ["tag:TagResources"], "*", principals)
        out["snippets"].append({"id": "statement", "lang": "json", "code": json.dumps(st, indent=2)})
        if kms:
            keys = [(k, r) for k, r in dict.fromkeys(((arn or "").rsplit("/", 1)[-1], region or "") for arn, region in kms)
                    if _SAFE.match(k) and _SAFE.match(r)][:10]
            cmds = [f"aws kms get-key-policy --region {r} --key-id {k} --policy-name default --query Policy --output text"
                    f" > policy-{k}.json" for k, r in keys]
            cmds.append("# add the statement above to each policy-<key>.json, then:")
            cmds += [f"aws kms put-key-policy --region {r} --key-id {k} --policy-name default --policy file://policy-{k}.json"
                     for k, r in keys]
            out["snippets"].append({"id": "cli", "lang": "shell", "code": "\n".join(cmds)})
            out["keys"] = len({arn for arn, _ in kms})
        return out
    if policy == "scp":
        out["kind"] = "scp"
        found: list[str] = []
        for error, in sel((ApplyError.error,)).group_by(ApplyError.error).order_by(_LAST.desc()).limit(MAX_ROWS):
            if (a := details(error)["policy_arn"]) and a not in found:
                found.append(a)
                if len(found) == 10:
                    break
        out["policy_arns"] = found
        out["snippets"].append({"id": "denied", "lang": "text", "code": "\n".join(actions or ["?"])})
        return out
    out["kind"] = "iam_policy" if actions else "iam_generic"
    st = _statement("TagrailTagging", with_undo or ["tag:TagResources", "tag:UntagResources"], _scopes(_recent(sel, ApplyError.arn)) if actions else "*")
    out["snippets"].append({"id": "statement", "lang": "json",
                            "code": json.dumps({"Version": "2012-10-17", "Statement": [st]}, indent=2)})
    out["boundary"] = policy in ("boundary", "session")
    return out


# ── Retry after a fix on AWS ─────────────────────────────────────────────────────

def retry_selection(db: Session, f: ErrorFilter) -> dict:
    """The proposal that failed, for each active error of the filter (reopened if failed, as is if still open: account
    causes), and exclusions. Tagrail waivers are lifted by the successful write itself (apply_proposal)."""
    open_f = f.model_copy(update={"status": "open"})
    pairs = query(db, open_f).order_by(ApplyError.at.desc()).limit(MAX_ROWS).all()
    accounts = {a.id: a for a in db.query(Account)}
    excluded: Counter = Counter()
    ids: list[str] = []
    waived = 0
    by_account: Counter = Counter()
    pids = list({e.proposal_id for e, _ in pairs if e.proposal_id})
    status: dict[str, str] = {}
    for i in range(0, len(pids), 500):
        status.update(db.query(Proposal.id, Proposal.status).filter(Proposal.id.in_(pids[i:i + 500])))
    for e, r in pairs:
        acc = accounts.get(e.account_id or "")
        if e.cause not in RETRYABLE_CAUSES:
            excluded["not_retryable"] += 1
        elif r is None:
            excluded["deleted"] += 1
        elif acc is not None and not acc.write_enabled:
            excluded["read_only"] += 1
        elif r.waived and waivers.origin(r) != "tagrail":
            excluded["human_waiver"] += 1
        elif status.get(e.proposal_id or "") not in ("failed", "pending", "approved"):
            excluded["stale"] += 1  # rejected, superseded, rolled back or applied since: nothing to retry
        elif e.proposal_id not in ids:
            ids.append(e.proposal_id)
            if len(ids) <= MAX_RETRY:
                by_account[e.account_id or ""] += 1
                waived += bool(r.waived)
    names = {a.id: a.name for a in accounts.values()}
    return {"ids": ids[:MAX_RETRY], "total": len(ids), "waived": waived, "excluded": dict(excluded),
            "by_account": [{"account_id": a, "name": names.get(a, a), "count": n} for a, n in by_account.most_common()]}


def reopen(db: Session, ids: list[str], actor: str) -> None:
    """Failed proposals back to pending: approved again (four-eyes included) before being written."""
    now = datetime.now(timezone.utc).isoformat()
    for i in range(0, len(ids), 500):
        for p in db.query(Proposal).filter(Proposal.id.in_(ids[i:i + 500])):
            if p.status == "failed":
                p.status, p.decided_by, p.decided_at = "pending", None, None
            p.error = None
            p.meta_json = json.dumps(p.meta | {"retry": {"at": now, "by": actor}})
    db.commit()


# ── CSV and journal import ───────────────────────────────────────────────────────

CSV_COLUMNS = ["at", "status", "cause", "action", "policy", "principal", "account", "aws_account_id", "region",
               "resource_type", "name", "arn", "handled", "proposal_status", "resolved_at", "error"]


def to_csv(db: Session, f: ErrorFilter) -> tuple[str, int]:
    names = _names(db)
    pairs = query(db, f).order_by(ApplyError.at.desc()).limit(MAX_ROWS).all()
    pids = list({e.proposal_id for e, _ in pairs if e.proposal_id})
    statuses: dict[str, str] = {}
    for i in range(0, len(pids), 500):
        statuses.update(db.query(Proposal.id, Proposal.status).filter(Proposal.id.in_(pids[i:i + 500])))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    for e, r in pairs:
        d = row_to_dict(e, r, names, statuses.get(e.proposal_id or ""))
        d["account"] = d["account_name"]
        w.writerow([csv_cell(d[c].isoformat() if isinstance(d[c], datetime) else d[c]) for c in CSV_COLUMNS])
    return buf.getvalue(), len(pairs)


def import_journal(db: Session, path: str) -> dict:
    """Load the JSONL journal written before the AWS errors page (idempotent on at + proposal + ARN). Only the latest
    failure of a resource stays active; it is resolved if a proposal was applied on the resource afterwards."""
    seen = {(_aware(a).isoformat(), p, n) for a, p, n in db.query(ApplyError.at, ApplyError.proposal_id, ApplyError.arn)}
    accounts = {a.aws_account_id: a.id for a in db.query(Account) if a.aws_account_id}
    by_name = {n: i for i, n in db.query(Account.id, Account.name)}
    added, skipped = 0, 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
                at = _aware(datetime.fromisoformat(entry["at"]))
            except (ValueError, KeyError, TypeError):
                skipped += 1
                continue
            if (at.isoformat(), entry.get("proposal_id"), entry.get("arn")) in seen:
                skipped += 1
                continue
            res = db.get(Resource, entry["resource_id"]) if entry.get("resource_id") else None
            entry["resource_id"] = res.id if res else None
            entry.setdefault("account_id", res.account_id if res else
                             by_name.get(entry.get("account") or "") or accounts.get(entry.get("aws_account_id")))
            db.add(error_log.to_row(db, entry, at))
            seen.add((at.isoformat(), entry.get("proposal_id"), entry.get("arn")))
            added += 1
    db.flush()
    latest: dict[str, ApplyError] = {}
    for e in db.query(ApplyError).filter(ApplyError.resolved_at.is_(None), ApplyError.resource_id.isnot(None)) \
            .order_by(ApplyError.at):
        if (prev := latest.get(e.resource_id)) is not None:
            prev.resolved_at, prev.resolution = e.at, "superseded"
        latest[e.resource_id] = e
    applied: dict[str, datetime] = defaultdict(lambda: datetime.min.replace(tzinfo=timezone.utc))
    rids = list(latest)
    for i in range(0, len(rids), 500):
        for rid, at in db.query(Proposal.resource_id, Proposal.applied_at).filter(
                Proposal.resource_id.in_(rids[i:i + 500]), Proposal.applied_at.isnot(None)):
            applied[rid] = max(applied[rid], _aware(at))
    resolved = 0
    for rid, e in latest.items():
        if applied[rid] > _aware(e.at):
            e.resolved_at, e.resolution = applied[rid], "succeeded"
            resolved += 1
    db.commit()
    return {"added": added, "skipped": skipped, "resolved": resolved}
