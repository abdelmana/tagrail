"""copilot protected keys

Revision ID: 0004_copilot_protected_keys
Revises: 0003_hot_path_indexes
Create Date: 2026-10-13 10:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0004_copilot_protected_keys'
down_revision = '0003_hot_path_indexes'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('copilot_protected_keys_json', sa.Text(), nullable=False, server_default='[]'))


def downgrade() -> None:
    with op.batch_alter_table('tw_settings', schema=None) as batch_op:
        batch_op.drop_column('copilot_protected_keys_json')
