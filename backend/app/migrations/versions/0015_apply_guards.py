"""configurable guards of the writes on AWS: AccessDenied breaker and consecutive connection errors, per account

Revision ID: 0015_apply_guards
Revises: 0014_drop_connector_mode
Create Date: 2026-10-20 12:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0015_apply_guards'
down_revision = '0014_drop_connector_mode'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('apply_denied_min_attempts', sa.Integer(), nullable=False, server_default='10'))
        batch_op.add_column(sa.Column('apply_denied_max_rate_pct', sa.Integer(), nullable=False, server_default='50'))
        batch_op.add_column(sa.Column('apply_max_connection_errors', sa.Integer(), nullable=False, server_default='3'))


def downgrade() -> None:
    with op.batch_alter_table('tw_settings', schema=None) as batch_op:
        batch_op.drop_column('apply_max_connection_errors')
        batch_op.drop_column('apply_denied_max_rate_pct')
        batch_op.drop_column('apply_denied_min_attempts')
