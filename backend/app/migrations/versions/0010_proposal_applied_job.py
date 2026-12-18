"""apply job that wrote a proposal on AWS (campaigns and mass rollback)

Revision ID: 0010_proposal_applied_job
Revises: 0009_connector_request_auth
Create Date: 2026-10-19 10:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0010_proposal_applied_job'
down_revision = '0009_connector_request_auth'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_proposals', schema=None) as batch_op:
        batch_op.add_column(sa.Column('applied_job_id', sa.String(length=36), nullable=True))
        batch_op.create_index(batch_op.f('ix_tw_proposals_applied_job_id'), ['applied_job_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('tw_proposals', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_tw_proposals_applied_job_id'))
        batch_op.drop_column('applied_job_id')
