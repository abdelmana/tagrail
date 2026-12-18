"""Persisting evaluations and re-scoring the stored inventory (no AWS call)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..models.inventory import Resource, ResourceEvent
from ..models.remediation import Proposal
from . import regression_lifecycle, resource_state
from .rules_engine import Evaluation, evaluate
from .settings_service import get_platform_settings
from .taxonomy_service import load_taxonomy


def store(res: Resource, ev: Evaluation) -> None:
    keys = sorted({v.key for v in ev.violations})
    res.compliant, res.score = ev.compliant, ev.score
    res.violations_json = json.dumps([v.to_dict() for v in ev.violations])
    res.warnings_json = json.dumps([v.to_dict() for v in ev.warnings])
    res.violation_keys = "," + ",".join(keys) + "," if keys else ""


def prune_stale_proposals(db: Session, account_id: str | None = None) -> dict[str, int]:
    """Supersede open proposals that no longer match AWS: resource deleted or waived, or tags changed since the
    proposal was computed (its before/after would be wrong; the next analysis recomputes it)."""
    q = db.query(Proposal, Resource).join(Resource, Resource.id == Proposal.resource_id) \
        .filter(Proposal.status.in_(("pending", "approved")))
    if account_id:
        q = q.filter(Resource.account_id == account_id)
    counts: dict[str, int] = {}
    for prop, res in q.all():
        before = json.loads(prop.before_tags_json or "null")
        reason = ("deleted" if res.deleted_at is not None else "waived" if res.waived
                  else "tags_changed" if before is not None and before != res.tags else None)
        if reason is None:
            continue
        prop.status = "superseded"
        prop.meta_json = json.dumps(prop.meta | {"superseded_reason": reason})
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def supersede_previous_analyses(db: Session, job_id: str, started_at, scope: dict) -> int:
    """The latest complete analysis is the source of truth for its scope: pending proposals of earlier analyses
    (other settings) in that scope are superseded. Manual proposals and approved ones (human decisions) stay.
    scope: account_ids, resource_types (globs), region, service, search, keys — empty = no restriction."""
    import fnmatch

    accounts = set(scope.get("account_ids") or [])
    types = [t.lower() for t in scope.get("resource_types") or []]
    keys = {k.lower() for k in scope.get("keys") or []}
    region, service, search = scope.get("region") or "", scope.get("service") or "", (scope.get("search") or "").lower()
    regions = [region] if isinstance(region, str) else list(region)
    services = [service] if isinstance(service, str) else list(service)
    q = db.query(Proposal, Resource).join(Resource, Resource.id == Proposal.resource_id) \
        .filter(Proposal.status == "pending", Proposal.source != "manual", Proposal.created_at < started_at,
                (Proposal.job_id.is_(None)) | (Proposal.job_id != job_id))
    if accounts:
        q = q.filter(Resource.account_id.in_(accounts))
    if region:
        q = q.filter(Resource.region.in_(regions))
    if service:
        q = q.filter(Resource.service.in_(services))
    n = 0
    for prop, res in q.all():
        if types and not any(fnmatch.fnmatchcase(res.resource_type, t) for t in types):
            continue
        if search and search not in f"{res.arn} {res.name} {res.tags_json}".lower():
            continue
        if keys and not keys & {str(c.get("key", "")).lower() for c in prop.changes}:
            continue
        prop.status = "superseded"
        prop.meta_json = json.dumps(prop.meta | {"superseded_reason": "newer_analysis", "superseded_by_job": job_id})
        n += 1
    return n


def reevaluate_inventory(db: Session, dry_run: bool = True) -> dict:
    """Re-score the live inventory with the current taxonomy. dry_run=True → impact preview only."""
    tax = load_taxonomy(db)
    prefixes = get_platform_settings(db).ignored_tag_prefixes
    now = datetime.now(timezone.utc)
    before_ok = after_ok = total = 0
    flipped_bad: list[str] = []
    flipped_ok = 0
    settled: list[str] = []
    rescored: list[str] = []
    for res in db.query(Resource).filter(Resource.deleted_at.is_(None), Resource.waived.is_(False)).yield_per(500):
        ev = evaluate(tax, res.resource_type, res.tags, prefixes)
        total += 1
        before_ok += int(res.compliant)
        after_ok += int(ev.compliant)
        if res.compliant and not ev.compliant and len(flipped_bad) < 20:
            flipped_bad.append(res.arn)
        if not res.compliant and ev.compliant:
            flipped_ok += 1
        if not dry_run:
            if res.compliant != ev.compliant:
                res.status_changed_at = now
            if not res.compliant and ev.compliant:
                rescored.append(res.id)
            if ev.compliant and not ev.warnings:
                settled.append(res.id)
            state = resource_state.of(res)
            store(res, ev)
            if state[1] != res.compliant:  # same tags, other taxonomy: traced to explain the compliance change
                db.add(resource_state.stamp(ResourceEvent(
                    id=str(uuid.uuid4()), resource_id=res.id, kind="rescored", at=now, before_tags_json=res.tags_json,
                    after_tags_json=res.tags_json, detail_json=json.dumps({"taxonomy_version": tax.version})),
                    state, resource_state.of(res)))
    superseded = 0
    if not dry_run:
        # Nothing left to fix on these resources (e.g. a dimension was deactivated).
        for i in range(0, len(settled), 500):
            superseded += db.query(Proposal).filter(Proposal.resource_id.in_(settled[i:i + 500]),
                                                    Proposal.status == "pending") \
                .update({"status": "superseded"}, synchronize_session=False)
        regression_lifecycle.close_many(db, rescored, "rescored", now)
        db.commit()
    return {
        "dry_run": dry_run, "total": total, "taxonomy_version": tax.version,
        "compliant_before": before_ok, "compliant_after": after_ok,
        "rate_before": round(100 * before_ok / total, 1) if total else None,
        "rate_after": round(100 * after_ok / total, 1) if total else None,
        "newly_non_compliant_sample": flipped_bad, "newly_compliant": flipped_ok, "superseded_proposals": superseded,
    }
