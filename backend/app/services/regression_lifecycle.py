"""Regression lifecycle: a regression stays open until its resource is compliant again or gone.

close_cause: fixed (tags corrected outside Tagrail) | remediated (Tagrail wrote them) | rescored (taxonomy change, same
tags) | deleted. The rollback of the remediation that closed a regression reopens it. Pure SQL updates: callers commit.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from ..models.inventory import ResourceEvent

CAUSES = ("fixed", "remediated", "rescored", "deleted")
_CHUNK = 500


def _open(db: Session, resource_ids: list[str]):
    return db.query(ResourceEvent).filter(ResourceEvent.kind == "regression", ResourceEvent.closed_at.is_(None),
                                          ResourceEvent.resource_id.in_(resource_ids))


def close(db: Session, resource_id: str, cause: str, at: datetime, by: ResourceEvent | None = None) -> int:
    """Close every open regression of the resource (several when a Tagrail fix was reverted meanwhile)."""
    return _open(db, [resource_id]).update(
        {"closed_at": at, "close_cause": cause, "closed_by_event_id": by.id if by is not None else None},
        synchronize_session=False)


def close_many(db: Session, resource_ids: list[str], cause: str, at: datetime) -> int:
    n = 0
    for i in range(0, len(resource_ids), _CHUNK):
        n += _open(db, resource_ids[i:i + _CHUNK]).update(
            {"closed_at": at, "close_cause": cause, "closed_by_event_id": None}, synchronize_session=False)
    return n


def reopen_after_rollback(db: Session, resource_id: str, proposal_id: str) -> int:
    """Reopen the regressions closed by the remediation of this proposal (call when the resource is non-compliant again)."""
    closing = [e.id for e in db.query(ResourceEvent).filter(ResourceEvent.resource_id == resource_id,
                                                           ResourceEvent.kind == "remediated")
               if e.detail.get("proposal_id") == proposal_id]
    if not closing:
        return 0
    return db.query(ResourceEvent).filter(ResourceEvent.kind == "regression",
                                          ResourceEvent.closed_by_event_id.in_(closing)).update(
        {"closed_at": None, "close_cause": None, "closed_by_event_id": None,
         "reopened_count": ResourceEvent.reopened_count + 1}, synchronize_session=False)
