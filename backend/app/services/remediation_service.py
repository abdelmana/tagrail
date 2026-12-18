"""Remediation: manual proposals, review, apply on AWS, roll back. Suggestions come from app/ai/engine.py."""
from __future__ import annotations

import json
import logging
import queue
import threading
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..ai.redact import secrets
from ..database import SessionLocal
from ..models.account import Account
from ..models.inventory import Resource, ResourceEvent
from ..models.remediation import Proposal
from . import apply_errors, error_log, evaluation, iac, regression_lifecycle, resource_state, tagger, value_stats, waivers
from .aws_service import get_cached_session
from .rules_engine import apply_changes, evaluate, inverse_changes, validate_tag_key, validate_value
from .settings_service import get_platform_settings
from .taxonomy_service import load_taxonomy

log = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RemediationError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# ── Proposals ──────────────────────────────────────────────────────────────

def manual_proposal(db: Session, res: Resource, changes_in: list[dict], actor: str) -> Proposal:
    tax = load_taxonomy(db)
    changes = []
    for c in changes_in:
        key = str(c.get("key", ""))
        if not validate_tag_key(key):
            raise RemediationError(422, f"Invalid key '{key}'.")
        if c.get("op") == "remove":
            changes.append({"op": "remove", "key": key, "from": res.tags.get(key), "to": None,
                            "reason": "manual", "confidence": 1.0, "source": "manual"})
            continue
        ok, normalized = validate_value(tax, key, str(c.get("to", "")))
        if not ok:
            raise RemediationError(422, f"Value '{c.get('to')}' is not allowed for '{key}'.")
        changes.append({"op": "set", "key": key, "from": res.tags.get(key), "to": normalized,
                         "reason": str(c.get("reason") or "manual")[:500], "confidence": 1.0, "source": "manual"})
    if not changes:
        raise RemediationError(422, "No changes.")
    db.query(Proposal).filter(Proposal.resource_id == res.id, Proposal.status.in_(("pending", "approved"))) \
        .update({"status": "superseded"}, synchronize_session=False)
    prop = Proposal(resource_id=res.id, arn=res.arn, source="manual", status="pending",
                    changes_json=json.dumps(changes), before_tags_json=json.dumps(res.tags),
                    confidence=1.0, rationale="Manual change", created_by=actor)
    db.add(prop)
    db.commit()
    return prop


def update_changes(db: Session, prop: Proposal, changes_in: list[dict], actor: str) -> Proposal:
    if prop.status not in ("pending", "approved"):
        raise RemediationError(409, f"Proposal is {prop.status}.")
    res = db.get(Resource, prop.resource_id)
    new = manual_proposal(db, res, changes_in, actor)
    return new


def decide(db: Session, prop: Proposal, approve: bool, actor: str) -> Proposal:
    if prop.status != "pending":
        raise RemediationError(409, f"Proposal is {prop.status}.")
    if approve and get_platform_settings(db).four_eyes and prop.created_by == actor:
        raise RemediationError(403, "Four-eyes policy: a proposal cannot be approved by its author.")
    prop.status = "approved" if approve else "rejected"
    prop.decided_by = actor
    prop.decided_at = utcnow()
    db.commit()
    return prop


def _session_for(db: Session, res: Resource) -> tuple:
    account = db.get(Account, res.account_id) if res.account_id else None
    if account is None:
        raise RemediationError(409, "The AWS account of this resource is no longer configured.")
    try:
        return get_cached_session(account), account
    except Exception as e:  # noqa: BLE001 — SSO / AssumeRole failures
        raise RemediationError(502, f"AWS error: {type(e).__name__}: {e}") from e


def read_only_error(db: Session, account_id: str | None) -> str | None:
    """Refusal message when the account, or another entry for the same AWS account, is read-only in Tagrail."""
    account = db.get(Account, account_id) if account_id else None
    if account is None or (msg := tagger.read_only_error(account)):
        return msg if account is not None else None
    if account.aws_account_id:
        twin = db.query(Account).filter(Account.aws_account_id == account.aws_account_id, Account.id != account.id,
                                        Account.write_enabled.is_(False)).first()
        return tagger.read_only_error(twin)
    return None


def ensure_writable(db: Session, res: Resource) -> None:
    """Refuse before any AWS call when the resource's account is read-only in Tagrail."""
    if msg := read_only_error(db, res.account_id):
        raise RemediationError(409, msg)


def _record_event(db: Session, res: Resource, kind: str, before: dict, after: dict, actor: str, detail: dict,
                  state: resource_state.State) -> ResourceEvent:
    """state: the resource state before the change (the current one is the state after)."""
    ev = ResourceEvent(
        id=str(uuid.uuid4()), resource_id=res.id, kind=kind, at=utcnow(), before_tags_json=json.dumps(before),
        after_tags_json=json.dumps(after), actor=actor, actor_source="tagrail", tool="tagrail", detail_json=json.dumps(detail),
    )
    resource_state.stamp(ev, state, resource_state.of(res))
    db.add(ev)
    return ev


def reevaluate_resource(db: Session, res: Resource, tags: dict) -> None:
    value_stats.invalidate_index()
    tax = load_taxonomy(db)
    settings = get_platform_settings(db)
    ev = evaluate(tax, res.resource_type, tags, settings.ignored_tag_prefixes)
    if res.compliant != ev.compliant:
        res.status_changed_at = utcnow()
    res.tags_json = json.dumps(tags)
    evaluation.store(res, ev)
    iac.apply(res, settings.iac_rules, tags)


def _execute(db: Session, res: Resource, changes: list[dict], expected_before: dict | None) -> tuple[dict, dict]:
    session, account = _session_for(db, res)
    try:
        current = tagger.get_current_tags(session, account, res.region, res.arn)
    except tagger.TagError as e:
        raise RemediationError(502, str(e)) from e
    except Exception as e:  # noqa: BLE001 — credentials, SSO, network: classified by the caller
        raise RemediationError(502, f"AWS error: {type(e).__name__}: {e}") from e
    if expected_before is not None:
        for c in changes:
            if current.get(c["key"]) != c.get("from"):
                raise RemediationError(
                    409, f"Conflict: tag '{c['key']}' changed on AWS since the proposal "
                         f"(expected {c.get('from')!r}, found {current.get(c['key'])!r}). Regenerate the proposal.",
                )
    set_tags = {c["key"]: c["to"] for c in changes if c.get("op", "set") == "set"}
    remove = [c["key"] for c in changes if c.get("op") == "remove"]
    try:
        tagger.apply(session, account, res.region, res.arn, set_tags, remove, current=current)
    except tagger.TagError as e:
        raise RemediationError(502, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise RemediationError(502, f"AWS error: {type(e).__name__}: {e}") from e
    return current, apply_changes(current, changes)


# Transient or account-wide failures say nothing about the resource itself: never waive on them.
NO_WAIVE_CAUSES = {"NotFound", "Throttling"} | apply_errors.ACCOUNT_CAUSES
# Default guards, configurable in Settings › Platform (apply_guards). Per account: stop after N consecutive connection
# errors; AccessDenied breaker = once enough writes reached AWS on an account, stop it if most were refused (IAM role
# broken there). The other accounts go on.
MAX_CONNECTION_ERRORS = 3
ACCESS_DENIED_MIN_ATTEMPTS = 10
ACCESS_DENIED_MAX_RATE_PCT = 50


def apply_guards(settings) -> dict:
    """Write guards of the platform settings row (defaults when a column is unset)."""
    return {"apply_denied_min_attempts": settings.apply_denied_min_attempts or ACCESS_DENIED_MIN_ATTEMPTS,
            "apply_denied_max_rate_pct": settings.apply_denied_max_rate_pct or ACCESS_DENIED_MAX_RATE_PCT,
            "apply_max_connection_errors": settings.apply_max_connection_errors or MAX_CONNECTION_ERRORS}


def waiver_reason(info: dict, message: str) -> str:
    if info["cause"] == "Unsupported":
        return f"Not taggable on AWS: {message[:250]}"
    detail = f"missing {info['action']}" if info.get("action") else message[:220]
    return f"Remediation failed ({info['cause']}): {detail}"


def _handle_failure(db: Session, res: Resource, prop: Proposal, message: str) -> dict:
    """Definitive AWS answers are acted upon so the resource does not fail again on every run."""
    info = apply_errors.classify(message)
    raw, message = message, secrets(message)  # stored messages: AWS may echo request parameters back
    handled = None
    conflict = message.startswith("Conflict:")  # tags moved since the proposal: stale proposal, not a resource problem
    if info["cause"] == "NotFound" and res.deleted_at is None:
        # The Tagging API keeps records of some deleted resources: AWS confirmed it is gone, the scanner must not revive it.
        state = resource_state.of(res)
        res.deleted_at, res.gone_reason, handled = utcnow(), "not_found_on_aws", "removed"
        gone = ResourceEvent(id=str(uuid.uuid4()), resource_id=res.id, kind="deleted", at=res.deleted_at,
                             before_tags_json=json.dumps(res.tags), actor="tagrail", actor_source="tagrail", tool="tagrail",
                             detail_json=json.dumps({"reason": "not_found_on_aws", "error": message[:300]}))
        db.add(resource_state.stamp(gone, state, resource_state.of(res)))
        regression_lifecycle.close(db, res.id, "deleted", res.deleted_at, gone)
    elif info["cause"] not in NO_WAIVE_CAUSES and not conflict and not res.waived:
        # Out of the compliance scope until a human lifts the exemption or a later write succeeds (AWS errors retry).
        waivers.waive(res, waiver_reason(info, message), "tagrail", cause=info["cause"], db=db)
        handled = "waived"
    if handled:
        db.query(Proposal).filter(Proposal.resource_id == res.id, Proposal.id != prop.id,
                                  Proposal.status.in_(("pending", "approved"))) \
            .update({"status": "superseded"}, synchronize_session=False)
    _log_failure(db, res, prop, info, raw, handled)
    return info | {"handled": handled}


def _log_failure(db: Session, res: Resource, prop: Proposal, info: dict, message: str, handled: str | None) -> None:
    account = db.get(Account, res.account_id) if res.account_id else None
    error_log.record({
        "cause": info["cause"], "missing_action": info["action"], "resource_policy": info["resource_policy"],
        "handled": handled, "account": account.name if account else None, "account_id": res.account_id,
        "aws_account_id": res.aws_account_id or (account.aws_account_id if account else None), "region": res.region,
        "resource_type": res.resource_type, "resource_id": res.id, "name": res.name, "arn": res.arn,
        "proposal_id": prop.id, "source": prop.source, "agent_run_id": prop.agent_run_id, "job_id": prop.job_id,
        "changes": [{k: c.get(k) for k in ("op", "key", "from", "to")} for c in prop.changes], "error": message,
    }, db)


def _record_failure(db: Session, res: Resource, prop: Proposal, message: str) -> None:
    failure = _handle_failure(db, res, prop, message)
    message = secrets(message)
    if failure["cause"] in apply_errors.ACCOUNT_CAUSES:
        # Unreachable or read-only account: the proposal stays open and is retried once the account allows it.
        prop.error = message
        prop.meta_json = json.dumps(prop.meta | {"connection_error": failure})
    else:
        prop.status = "failed"
        prop.error = message
        prop.meta_json = json.dumps(prop.meta | {"failure": failure})


def apply_proposal(db: Session, prop: Proposal, actor: str, auto_approve: bool = False,
                   defer_access_denied: bool = False) -> Proposal:
    """defer_access_denied: an AccessDenied leaves the proposal open, without waiver — the caller (apply_many and its
    circuit breaker) records the failure once it knows whether the whole IAM role is broken."""
    if prop.status == "pending" and auto_approve:
        decide(db, prop, True, actor)
    if prop.status != "approved":
        raise RemediationError(409, f"Proposal must be approved first (status: {prop.status}).")
    res = db.get(Resource, prop.resource_id)
    if res is None:
        raise RemediationError(404, "Resource not found.")
    try:
        ensure_writable(db, res)
        before, after = _execute(db, res, prop.changes, expected_before=json.loads(prop.before_tags_json or "{}"))
    except RemediationError as e:
        if defer_access_denied and apply_errors.classify(str(e.detail))["cause"] == "AccessDenied":
            prop.error = secrets(str(e.detail))
        else:
            _record_failure(db, res, prop, str(e.detail))
        db.commit()
        raise
    state = resource_state.of(res)
    reevaluate_resource(db, res, after)
    detail = {"proposal_id": prop.id, "source": prop.source}
    if res.waived and waivers.origin(res) == "tagrail":
        # Tagrail waived it after a failed write: the write now goes through, the resource is back in scope.
        detail["waiver_lifted"] = res.waiver_reason
        waivers.clear(res)
    ev = _record_event(db, res, "remediated", before, after, actor, detail, state)
    if res.compliant:  # a partial fix leaves the regression open
        regression_lifecycle.close(db, res.id, "remediated", ev.at, ev)
    prop.status = "applied"
    prop.applied_by = actor
    prop.applied_at = utcnow()
    prop.error = None
    error_log.resolve(db, res.id, "succeeded")
    db.commit()
    return prop


SKIPPED = "__skipped__"


def apply_many(db: Session, proposal_ids: list[str], actor: str, *, auto_approve: bool = False, max_parallel: int = 4,
               progress: Callable[[int, int, int], None] | None = None,
               on_result: Callable[[str, str | None, str | None], None] | None = None,
               cancel: threading.Event | None = None) -> dict:
    """Apply proposals on AWS: one worker per account in parallel, sequential within an account (API throttling).
    progress(done, applied, failed) and on_result(proposal_id, arn, error | SKIPPED | None) run in the caller's thread.
    Proposals no longer open (superseded meanwhile) or not reached before `cancel` is set are skipped."""
    guards = apply_guards(get_platform_settings(db))
    min_attempts, max_rate = guards["apply_denied_min_attempts"], guards["apply_denied_max_rate_pct"] / 100
    max_streak = guards["apply_max_connection_errors"]
    order = {pid: i for i, pid in enumerate(proposal_ids)}
    groups: dict[str, list[str]] = defaultdict(list)
    for i in range(0, len(proposal_ids), 500):
        for pid, account_id in db.query(Proposal.id, Resource.account_id).join(Resource, Resource.id == Proposal.resource_id) \
                .filter(Proposal.id.in_(proposal_ids[i:i + 500])):
            groups[account_id or ""].append(pid)
    for pids in groups.values():
        pids.sort(key=order.__getitem__)
    total = sum(len(p) for p in groups.values())
    results: queue.Queue = queue.Queue()
    aborted: dict[str, str] = {}
    refused: dict[str, str] = {}  # read-only accounts: not attempted, not a failure
    lock = threading.Lock()
    tripped: dict[str, dict] = {}  # AccessDenied breaker per account: {denied, attempted, error} once it fires
    deferred: list[tuple[str, str, str]] = []  # (account, proposal, error): AccessDenied recorded once the breaker is known

    def count_attempt(account_id: str, denials: dict, err: str | None) -> None:
        """Writes that reached AWS feed the account's AccessDenied breaker (connection errors, conflicts, NotFound excluded).
        Each account runs in a single worker: its counters need no lock."""
        cause = apply_errors.classify(err)["cause"] if err is not None else None
        if cause == "NotFound" or (err or "").startswith("Conflict:"):
            return
        denials["attempted"] += 1
        if cause == "AccessDenied":
            denials["denied"] += 1
        n, d = denials["attempted"], denials["denied"]
        if n >= min_attempts and d / n >= max_rate:
            tripped[account_id] = {"denied": d, "attempted": n, "error": (err or "")[:300]}
            log.warning("Apply stopped for account %s: %d AccessDenied out of %d attempts", account_id, d, n)

    def run_account(account_id: str, pids: list[str]) -> None:
        s = SessionLocal()
        streak = 0
        denials = {"attempted": 0, "denied": 0}
        try:
            if read_only := read_only_error(s, account_id):
                # Nothing is sent to AWS: every proposal of the account is reported with the refusal and stays open.
                refused[account_id] = read_only
                for pid in pids:
                    results.put((pid, getattr(s.get(Proposal, pid), "arn", None), read_only))
                return
            for pid in pids:
                prop = s.get(Proposal, pid)
                if (cancel is not None and cancel.is_set()) or account_id in aborted or account_id in tripped or prop is None \
                        or prop.status not in ("pending", "approved") or (prop.status == "pending" and not auto_approve):
                    results.put((pid, getattr(prop, "arn", None), SKIPPED))
                    continue
                try:
                    apply_proposal(s, prop, actor, auto_approve=auto_approve, defer_access_denied=True)
                    results.put((pid, prop.arn, None))
                    streak = 0
                    count_attempt(account_id, denials, None)
                except RemediationError as e:
                    results.put((pid, prop.arn, e.detail))
                    connection = apply_errors.is_connection(str(e.detail))
                    streak = streak + 1 if connection else 0
                    if not connection:
                        count_attempt(account_id, denials, str(e.detail))
                        if apply_errors.classify(str(e.detail))["cause"] == "AccessDenied":
                            with lock:
                                deferred.append((account_id, pid, str(e.detail)))
                    if streak >= max_streak:
                        # Stop hammering an unreachable account (SSO expired, role or network down): the rest is skipped.
                        aborted[account_id] = str(e.detail)[:300]
                        log.warning("Apply stopped for account %s after %d connection errors: %s", account_id, streak, e.detail)
                except Exception as e:  # noqa: BLE001
                    s.rollback()
                    log.exception("Apply failed for proposal %s", pid)
                    error_log.record({"cause": "Unexpected", "proposal_id": pid, "arn": getattr(prop, "arn", None),
                                      "account_id": account_id or None, "error": f"{type(e).__name__}: {e}"[:2000]})
                    results.put((pid, getattr(prop, "arn", None), f"Unexpected error: {e}"[:500]))
        finally:
            s.close()

    applied, errors, done, skipped, unreachable, read_only = 0, [], 0, 0, 0, 0
    with ThreadPoolExecutor(max_workers=max(1, min(len(groups), max_parallel, 16)), thread_name_prefix="apply") as pool:
        futures = [pool.submit(run_account, acc, pids) for acc, pids in groups.items()]
        while done < total:
            try:
                pid, arn, err = results.get(timeout=1)
            except queue.Empty:
                if all(f.done() for f in futures) and results.empty():
                    break
                continue
            done += 1
            if err is None:
                applied += 1
            elif err == SKIPPED:
                skipped += 1
            elif apply_errors.classify(err)["cause"] == "ReadOnly":
                read_only += 1  # the account forbids writes: the proposal stays open
            elif apply_errors.is_connection(err):
                unreachable += 1  # not a resource failure: the proposal stays open
            else:
                errors.append({"id": pid, "arn": arn, "error": err})
            if on_result:
                on_result(pid, arn, err)
            if progress:
                progress(done, applied, len(errors))
    if deferred:
        _record_deferred([(pid, m) for a, pid, m in deferred if a not in tripped], waive=True)
        _record_deferred([(pid, m) for a, pid, m in deferred if a in tripped], waive=False)
    names = dict(db.query(Account.id, Account.name).filter(Account.id.in_(list(tripped)))) if tripped else {}
    return {"applied": applied, "failed": len(errors), "skipped": skipped, "unreachable": unreachable, "errors": errors,
            "read_only": read_only, "read_only_accounts": [{"account_id": a, "error": m} for a, m in refused.items()],
            "accounts": len(groups), "cancelled": bool(cancel is not None and cancel.is_set()),
            "aborted": [{"account_id": a, "error": m} for a, m in aborted.items()],
            "guards": guards, "access_denied": [{"account_id": a, "account": names.get(a, "?")} | t for a, t in tripped.items()] or None}


def _record_deferred(failures: list[tuple[str, str]], waive: bool = True) -> None:
    """Isolated AccessDenied (the breaker did not fire): usual failure handling, waiver included.
    waive=False (breaker fired, the IAM role is broken): only logged, the proposals stay open for a retry."""
    s = SessionLocal()
    try:
        for pid, message in failures:
            prop = s.get(Proposal, pid)
            res = s.get(Resource, prop.resource_id) if prop else None
            if res is not None and prop.status in ("pending", "approved"):
                if waive:
                    _record_failure(s, res, prop, message)
                else:
                    _log_failure(s, res, prop, apply_errors.classify(message), message, None)
                s.commit()
    finally:
        s.close()


def rollback_proposal(db: Session, prop: Proposal, actor: str, detail: dict | None = None) -> Proposal:
    """detail: extra context stored on the resource event (e.g. the mass-rollback job)."""
    if prop.status != "applied":
        raise RemediationError(409, "Only applied proposals can be rolled back.")
    res = db.get(Resource, prop.resource_id)
    if res is None:
        raise RemediationError(404, "Resource not found.")
    inverse = inverse_changes(prop.changes)
    ensure_writable(db, res)
    before, after = _execute(db, res, inverse, expected_before={})
    state = resource_state.of(res)
    reevaluate_resource(db, res, after)
    _record_event(db, res, "rolled_back", before, after, actor, {"proposal_id": prop.id} | (detail or {}), state)
    if not res.compliant:
        regression_lifecycle.reopen_after_rollback(db, res.id, prop.id)
    prop.status = "rolled_back"
    db.commit()
    return prop


def pending_query(db: Session):
    return db.query(Proposal).filter(or_(Proposal.status == "pending", Proposal.status == "approved"))
