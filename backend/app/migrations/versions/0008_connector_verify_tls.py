"""per-connector TLS certificate verification switch

Revision ID: 0008_connector_verify_tls
Revises: 0007_connector_drafts
Create Date: 2026-10-16 14:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0008_connector_verify_tls'
down_revision = '0007_connector_drafts'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        batch_op.add_column(sa.Column('verify_tls', sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        batch_op.drop_column('verify_tls')
