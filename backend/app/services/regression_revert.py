"""Restore the tags a regression removed or changed (taxonomy dimensions only), as reviewable proposals.

The server always rebuilds the changes from the regression event and the current inventory: a client never sends them.
Status per event: ok | invalid_before (old value violates today's taxonomy: allowed, unselected by default) |
conflict (tags moved since the event) | superseded (newer fix / regression / remediation) | deleted | waived | no_change.
Lists also show the outcome of the latest restore proposal: pending | restored | conflict | failed | rolled_back."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from ..models.inventory import Resource, ResourceEvent
from ..models.remediation import Proposal
from .rules_engine import Taxonomy, validate_tag_key, validate_value
from .taxonomy_service import load_taxonomy

SOURCE = "regression_revert"
REVERTABLE = ("ok", "invalid_before")
NEWER_KINDS = ("fixed", "regression", "remediated")
RESTORE_STATE = {"pending": "pending", "approved": "pending", "applied": "restored", "rolled_back": "rolled_back"}


def _dimension_key(tax: Taxonomy, key: str) -> str | None:
    if tax.dimension(key) is not None:
        return key
    return next((d.key for d in tax.dimensions if d.matches_key(key)), None)


def _changes(tax: Taxonomy, ev: ResourceEvent) -> list[dict]:
    detail = ev.detail
    before = json.loads(ev.before_tags_json or "{}")
    after = json.loads(ev.after_tags_json or "{}")
    keys = sorted(set(detail.get("removed_keys") or []) | set(detail.get("changed_keys") or []))
    out = []
    for k in keys:
        dim = _dimension_key(tax, k)
        if dim is None or k not in before or not validate_tag_key(k):  # never touch a key outside the taxonomy
            continue
        ok, _ = validate_value(tax, dim, str(before[k]))
        out.append({"op": "set", "key": k, "from": after.get(k), "to": before[k], "valid": ok,
                    "reason": f"regression_revert:{ev.id}", "confidence": 1.0, "source": SOURCE})
    return out


def preview(db: Session, event_ids: list[str]) -> list[dict]:
    tax = load_taxonomy(db)
    events = db.query(ResourceEvent).filter(ResourceEvent.id.in_(event_ids), ResourceEvent.kind == "regression").all()
    res = {r.id: r for r in db.query(Resource).filter(Resource.id.in_({e.resource_id for e in events}))} if events else {}
    newer = {}
    if events:
        for rid, at in db.query(ResourceEvent.resource_id, ResourceEvent.at) \
                .filter(ResourceEvent.resource_id.in_(list(res)), ResourceEvent.kind.in_(NEWER_KINDS)):
            newer.setdefault(rid, []).append(at)
    order = {eid: i for i, eid in enumerate(event_ids)}
    out = []
    for ev in sorted(events, key=lambda e: order[e.id]):
        r = res.get(ev.resource_id)
        if r is None:
            continue
        changes = _changes(tax, ev)
        current = r.tags
        if r.deleted_at is not None:
            status = "deleted"
        elif r.waived:
            status = "waived"
        elif any(at > ev.at for at in newer.get(r.id, []) if at and ev.at):
            status = "superseded"
        elif not changes:
            status = "no_change"
        elif any(current.get(c["key"]) != c["from"] for c in changes):
            status = "conflict"
        elif not all(c["valid"] for c in changes):
            status = "invalid_before"
        else:
            status = "ok"
        out.append({"event_id": ev.id, "at": ev.at.isoformat() if ev.at else None, "status": status,
                    "actor": ev.actor, "tool": ev.tool, "reason": ev.detail.get("reason"),
                    "resource": {"id": r.id, "name": r.name or r.resource_id, "arn": r.arn,
                                 "resource_type": r.resource_type, "region": r.region, "account_id": r.account_id},
                    "changes": [{k: c[k] for k in ("key", "from", "to", "valid")} | {"current": current.get(c["key"])}
                                for c in changes]})
    return out


def create_proposals(db: Session, event_ids: list[str], actor: str, include_invalid: bool = False
                     ) -> tuple[list[Proposal], list[dict], list[str]]:
    """One pending proposal per revertable event (latest event wins for a resource); older pending proposals superseded.
    An old value that violates today's taxonomy is restored only when explicitly asked (include_invalid)."""
    items = preview(db, event_ids)
    tax = load_taxonomy(db)
    events = {e.id: e for e in db.query(ResourceEvent).filter(ResourceEvent.id.in_([i["event_id"] for i in items]))}
    picked: dict[str, dict] = {}
    for it in items:
        if it["status"] == "ok" or (include_invalid and it["status"] == "invalid_before"):
            prev = picked.get(it["resource"]["id"])
            if prev is None or (it["at"] or "") > (prev["at"] or ""):
                picked[it["resource"]["id"]] = it
    props, replaced = [], []
    for rid, it in picked.items():
        res = db.get(Resource, rid)
        ev = events[it["event_id"]]
        changes = [{k: v for k, v in c.items() if k != "valid"} for c in _changes(tax, ev)]
        # Approved proposals are left alone: superseding a reviewed change is not a proposer's call.
        for old in db.query(Proposal).filter(Proposal.resource_id == rid, Proposal.status == "pending"):
            old.status = "superseded"
            replaced.append(old.id)
        p = Proposal(resource_id=rid, arn=res.arn, source=SOURCE, status="pending", changes_json=json.dumps(changes),
                     before_tags_json=json.dumps(res.tags), confidence=1.0, created_by=actor,
                     rationale=f"Restore the tags removed or changed by regression {ev.id} "
                               f"({ev.at.isoformat() if ev.at else '?'}, {ev.actor or 'unknown author'}).",
                     meta_json=json.dumps({"event_id": ev.id, "regression_at": it["at"], "regression_actor": ev.actor}))
        db.add(p)
        props.append(p)
    db.commit()
    return props, items, replaced


def _restore_state(p: Proposal) -> str | None:
    if p.status == "failed":
        return "conflict" if (p.error or "").startswith("Conflict:") else "failed"
    return RESTORE_STATE.get(p.status)  # rejected / superseded: no restore in flight


def list_status(db: Session, event_ids: list[str]) -> dict[str, dict]:
    """Per regression event, for the lists: can it be restored (and why not), and the latest restore proposal."""
    items = preview(db, event_ids)
    out = {it["event_id"]: {"revertable": it["status"] in REVERTABLE, "revert_status": it["status"], "restore": None}
           for it in items}
    if not out:
        return out
    rids = {it["resource"]["id"] for it in items}
    for p in db.query(Proposal).filter(Proposal.source == SOURCE, Proposal.resource_id.in_(rids))             .order_by(Proposal.created_at.asc()):
        row = out.get(p.meta.get("event_id"))
        state = _restore_state(p)
        if row is not None and state:  # the latest live proposal wins
            row["restore"] = {"proposal_id": p.id, "state": state}
    return out
