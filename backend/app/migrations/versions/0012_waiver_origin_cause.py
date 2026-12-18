"""structured origin and cause of resource waivers (automatic exemptions)

Revision ID: 0012_waiver_origin_cause
Revises: 0011_apply_errors
Create Date: 2026-10-19 18:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0012_waiver_origin_cause'
down_revision = '0011_apply_errors'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No backfill: older waivers get their origin and cause derived from waiver_by / waiver_reason (services/waivers.py).
    with op.batch_alter_table('tw_resources', schema=None) as batch_op:
        batch_op.add_column(sa.Column('waiver_origin', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('waiver_cause', sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('tw_resources', schema=None) as batch_op:
        batch_op.drop_column('waiver_cause')
        batch_op.drop_column('waiver_origin')
