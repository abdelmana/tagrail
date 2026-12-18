"""backfill of the waiver origin and cause (derived until now), and a review date for older automatic waivers

Revision ID: 0017_waiver_backfill
Revises: 0016_rollback_limits
Create Date: 2026-10-20 18:00:00.000000
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from alembic import op


revision = '0017_waiver_backfill'
down_revision = '0016_rollback_limits'
branch_labels = None
depends_on = None

# Self-contained copy of services/waivers.py (origin / cause / AUTO_REVIEW_DAYS) as of this revision.
_REVIEW_DAYS = 30
_CAUSE = re.compile(r"^Remediation failed \((\w+)\)")
_res = sa.table('tw_resources', sa.column('id', sa.String), sa.column('waived', sa.Boolean),
                sa.column('waiver_by', sa.String), sa.column('waiver_reason', sa.Text),
                sa.column('waiver_until', sa.DateTime(timezone=True)), sa.column('waiver_origin', sa.String),
                sa.column('waiver_cause', sa.String))


def _cause(reason: str | None) -> str:
    reason = reason or ""
    if reason.startswith("Not taggable on AWS"):
        return "Unsupported"
    m = _CAUSE.match(reason)
    return m.group(1)[:32] if m else "Other"


def backfill(conn, now: datetime | None = None) -> int:
    """Waived rows without an origin get it stored; automatic ones also get their cause and, if they had none, a review
    date at J+30. Idempotent: rows already structured are left alone."""
    until = (now or datetime.now(timezone.utc)) + timedelta(days=_REVIEW_DAYS)
    rows = conn.execute(sa.select(_res.c.id, _res.c.waiver_by, _res.c.waiver_reason, _res.c.waiver_until)
                        .where(_res.c.waived.is_(True), _res.c.waiver_origin.is_(None))).all()
    for rid, by, reason, current in rows:
        values = ({"waiver_origin": "tagrail", "waiver_cause": _cause(reason), "waiver_until": current or until}
                  if (by or "") == "tagrail" else {"waiver_origin": "user"})
        conn.execute(sa.update(_res).where(_res.c.id == rid).values(**values))
    conn.execute(sa.update(_res).where(_res.c.waived.is_(True), _res.c.waiver_origin == 'tagrail',
                                       _res.c.waiver_cause.is_(None)).values(waiver_cause='Other'))
    return len(rows)


def upgrade() -> None:
    backfill(op.get_bind())


def downgrade() -> None:
    pass  # the stored values are the ones previously derived: nothing to undo
