"""configurable limits of the mass rollback: parallel accounts under SQLite, previews per user and minute

Revision ID: 0016_rollback_limits
Revises: 0015_apply_guards
Create Date: 2026-10-20 16:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0016_rollback_limits'
down_revision = '0015_apply_guards'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('rollback_sqlite_workers', sa.Integer(), nullable=False, server_default='2'))
        batch_op.add_column(sa.Column('rollback_preview_per_minute', sa.Integer(), nullable=False, server_default='10'))


def downgrade() -> None:
    with op.batch_alter_table('tw_settings', schema=None) as batch_op:
        batch_op.drop_column('rollback_preview_per_minute')
        batch_op.drop_column('rollback_sqlite_workers')
