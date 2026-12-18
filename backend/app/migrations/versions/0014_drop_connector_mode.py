"""drop the connector merge/replace mode, ignored since syncs produce reviewed drafts

Revision ID: 0014_drop_connector_mode
Revises: 0013_connector_schedule
Create Date: 2026-10-19 22:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0014_drop_connector_mode'
down_revision = '0013_connector_schedule'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        batch_op.drop_column('mode')


def downgrade() -> None:
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        batch_op.add_column(sa.Column('mode', sa.String(length=16), nullable=False, server_default='merge'))
