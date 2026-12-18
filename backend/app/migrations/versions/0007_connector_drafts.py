"""connector syncs produce value-import drafts

Revision ID: 0007_connector_drafts
Revises: 0006_autopilot_pause
Create Date: 2026-10-16 10:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0007_connector_drafts'
down_revision = '0006_autopilot_pause'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        batch_op.add_column(sa.Column('structure_json', sa.Text(), nullable=True))
    with op.batch_alter_table('tw_value_imports', schema=None) as batch_op:
        batch_op.add_column(sa.Column('connector_id', sa.String(length=36), nullable=True))
        batch_op.create_index('ix_tw_value_imports_connector_id', ['connector_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('tw_value_imports', schema=None) as batch_op:
        batch_op.drop_index('ix_tw_value_imports_connector_id')
        batch_op.drop_column('connector_id')
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        batch_op.drop_column('structure_json')
