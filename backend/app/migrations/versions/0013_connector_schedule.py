"""scheduled sync of referential connectors (one cron per connector)

Revision ID: 0013_connector_schedule
Revises: 0012_waiver_origin_cause
Create Date: 2026-10-19 20:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0013_connector_schedule'
down_revision = '0012_waiver_origin_cause'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        batch_op.add_column(sa.Column('schedule_cron', sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        batch_op.drop_column('schedule_cron')
