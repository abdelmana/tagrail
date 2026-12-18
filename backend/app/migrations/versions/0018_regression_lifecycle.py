"""regression lifecycle: closed_at / close_cause / closed_by_event_id / reopened_count on regression events, and the
backfill of the existing history

Revision ID: 0018_regression_lifecycle
Revises: 0017_waiver_backfill
Create Date: 2026-11-06 10:00:00.000000
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op


revision = '0018_regression_lifecycle'
down_revision = '0017_waiver_backfill'
branch_labels = None
depends_on = None

_ev = sa.table('tw_resource_events', sa.column('id', sa.String), sa.column('resource_id', sa.String),
               sa.column('kind', sa.String), sa.column('at', sa.DateTime(timezone=True)), sa.column('detail_json', sa.Text),
               sa.column('closed_at', sa.DateTime(timezone=True)), sa.column('close_cause', sa.String),
               sa.column('closed_by_event_id', sa.String))
_res = sa.table('tw_resources', sa.column('id', sa.String), sa.column('compliant', sa.Boolean),
                sa.column('deleted_at', sa.DateTime(timezone=True)))
_KINDS = ('regression', 'fixed', 'rescored', 'deleted', 'remediated', 'rolled_back', 'tags_changed')
_CHUNK = 500


def replay(events: list, compliant: bool, deleted_at, now: datetime) -> dict:
    """events: (id, kind, at, reason, open) sorted by time, `open` for regressions not closed yet.
    Returns {regression id: (closed_at, cause, closing event id | None)} for the open ones that are in fact closed."""
    out: dict = {}
    pending: list = []
    remediation = change = None  # last Tagrail write / manual refresh since the oldest pending regression

    def close(at, cause, by):
        nonlocal remediation, change
        for rid in pending:
            out[rid] = (at, cause, by)
        pending.clear()
        remediation = change = None

    def guess(at):
        if remediation is not None:
            return remediation[2], 'remediated', remediation[0]
        if change is not None:
            return change[2], 'fixed', change[0]
        return at, 'rescored', None

    for ev in events:
        eid, kind, at, reason, is_open = ev
        if kind == 'regression':
            if pending and reason == 'tags_changed':  # compliant just before: the pending ones were closed meanwhile
                close(*guess(at))
            if is_open:
                pending.append(eid)
        elif not pending:
            continue
        elif kind in ('fixed', 'rescored', 'deleted'):
            close(at, kind, eid)
        elif kind == 'remediated':
            remediation = ev
        elif kind == 'rolled_back':
            remediation = None
        elif kind == 'tags_changed':
            change = ev
    if pending:
        if deleted_at is not None:
            close(deleted_at, 'deleted', None)
        elif compliant:
            close(*guess(now))
    return out


def backfill(conn, now: datetime | None = None) -> dict:
    """Close the open regressions whose resource was corrected, rescored or deleted since. Idempotent."""
    now = now or datetime.now(timezone.utc)
    rids = [r for (r,) in conn.execute(sa.select(_ev.c.resource_id).distinct()
                                       .where(_ev.c.kind == 'regression', _ev.c.closed_at.is_(None)))]
    counts: dict = {}
    for i in range(0, len(rids), _CHUNK):
        chunk = rids[i:i + _CHUNK]
        state = {r.id: r for r in conn.execute(sa.select(_res.c.id, _res.c.compliant, _res.c.deleted_at)
                                                .where(_res.c.id.in_(chunk)))}
        timeline: dict = {}
        for e in conn.execute(sa.select(_ev.c.id, _ev.c.resource_id, _ev.c.kind, _ev.c.at, _ev.c.detail_json,
                                         _ev.c.closed_at).where(_ev.c.resource_id.in_(chunk), _ev.c.kind.in_(_KINDS))
                              .order_by(_ev.c.at, _ev.c.id)):
            try:
                reason = (json.loads(e.detail_json or '{}') or {}).get('reason')
            except ValueError:
                reason = None
            timeline.setdefault(e.resource_id, []).append(
                (e.id, e.kind, e.at, reason, e.kind == 'regression' and e.closed_at is None))
        for rid, events in timeline.items():
            res = state.get(rid)
            if res is None:
                continue
            for reg_id, (at, cause, by) in replay(events, bool(res.compliant), res.deleted_at, now).items():
                conn.execute(sa.update(_ev).where(_ev.c.id == reg_id, _ev.c.closed_at.is_(None))
                             .values(closed_at=at, close_cause=cause, closed_by_event_id=by))
                counts[cause] = counts.get(cause, 0) + 1
    return counts


def upgrade() -> None:
    with op.batch_alter_table('tw_resource_events', schema=None) as batch_op:
        batch_op.add_column(sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('close_cause', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('closed_by_event_id', sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column('reopened_count', sa.Integer(), nullable=False, server_default='0'))
        batch_op.create_index('ix_tw_resource_events_kind_closed', ['kind', 'closed_at'], unique=False)
    backfill(op.get_bind())


def downgrade() -> None:
    with op.batch_alter_table('tw_resource_events', schema=None) as batch_op:
        batch_op.drop_index('ix_tw_resource_events_kind_closed')
        batch_op.drop_column('reopened_count')
        batch_op.drop_column('closed_by_event_id')
        batch_op.drop_column('close_cause')
        batch_op.drop_column('closed_at')
