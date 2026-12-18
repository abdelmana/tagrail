"""account write_enabled flag

Revision ID: 0005_account_write_enabled
Revises: 0004_copilot_protected_keys
Create Date: 2026-10-13 14:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0005_account_write_enabled'
down_revision = '0004_copilot_protected_keys'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('accounts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('write_enabled', sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table('accounts', schema=None) as batch_op:
        batch_op.drop_column('write_enabled')
