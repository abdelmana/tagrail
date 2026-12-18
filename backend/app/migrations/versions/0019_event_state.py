"""resource state (in scope, compliant, score) before / after each timeline event, to explain compliance changes

Revision ID: 0019_event_state
Revises: 0018_regression_lifecycle
Create Date: 2026-11-12 18:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0019_event_state'
down_revision = '0018_regression_lifecycle'
branch_labels = None
depends_on = None

_COLS = (('in_scope_before', sa.Boolean), ('in_scope_after', sa.Boolean), ('compliant_before', sa.Boolean),
         ('compliant_after', sa.Boolean), ('score_before', sa.Integer), ('score_after', sa.Integer))


def upgrade() -> None:
    # No backfill: older events cannot be replayed exactly, the explanation reports them apart.
    with op.batch_alter_table('tw_resource_events', schema=None) as batch_op:
        for name, type_ in _COLS:
            batch_op.add_column(sa.Column(name, type_(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('tw_resource_events', schema=None) as batch_op:
        for name, _ in reversed(_COLS):
            batch_op.drop_column(name)
