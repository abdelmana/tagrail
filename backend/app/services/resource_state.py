"""State of a resource as the scans count it, stamped on its timeline events.

A resource counts in a scan's total when it is in scope (seen, not excluded, not waived) and in its compliant count when
it is also compliant. Every event that changes this state carries it before / after, so that over the window between two
snapshots of an account, the sum of the deltas of its events equals the change of the snapshot."""
from __future__ import annotations

State = tuple[bool, bool, int]  # in scope, compliant, score
OUT: State = (False, False, 0)


def of(res) -> State:
    return (res.deleted_at is None and not res.waived, bool(res.compliant), int(res.score or 0))


def stamp(ev, before: State, after: State):
    ev.in_scope_before, ev.compliant_before, ev.score_before = before
    ev.in_scope_after, ev.compliant_after, ev.score_after = after
    return ev


def delta(ev) -> tuple[int, int] | None:
    """(Δ total, Δ compliant) brought by the event; None for an event without state (older than migration 0019)."""
    if ev.in_scope_before is None or ev.in_scope_after is None:
        return None
    return (int(ev.in_scope_after) - int(ev.in_scope_before),
            int(bool(ev.in_scope_after and ev.compliant_after)) - int(bool(ev.in_scope_before and ev.compliant_before)))
