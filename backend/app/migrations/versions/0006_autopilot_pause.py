"""global autopilot pause

Revision ID: 0006_autopilot_pause
Revises: 0005_account_write_enabled
Create Date: 2026-10-14 10:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0006_autopilot_pause'
down_revision = '0005_account_write_enabled'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('autopilot_paused', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('autopilot_paused_by', sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column('autopilot_paused_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('tw_settings', schema=None) as batch_op:
        batch_op.drop_column('autopilot_paused_at')
        batch_op.drop_column('autopilot_paused_by')
        batch_op.drop_column('autopilot_paused')
