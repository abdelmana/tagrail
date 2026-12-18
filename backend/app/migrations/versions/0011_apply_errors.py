"""failed tag writes stored in database (AWS errors page)

Revision ID: 0011_apply_errors
Revises: 0010_proposal_applied_job
Create Date: 2026-10-19 14:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0011_apply_errors'
down_revision = '0010_proposal_applied_job'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'tw_apply_errors',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('cause', sa.String(length=32), nullable=False),
        sa.Column('missing_action', sa.String(length=128), nullable=True),
        sa.Column('policy', sa.String(length=16), nullable=True),
        sa.Column('principal', sa.String(length=2048), nullable=True),
        sa.Column('handled', sa.String(length=16), nullable=True),
        sa.Column('account_id', sa.String(length=36), nullable=True),
        sa.Column('aws_account_id', sa.String(length=12), nullable=True),
        sa.Column('region', sa.String(length=32), nullable=True),
        sa.Column('resource_type', sa.String(length=128), nullable=True),
        sa.Column('resource_id', sa.String(length=36), nullable=True),
        sa.Column('name', sa.String(length=512), nullable=True),
        sa.Column('arn', sa.String(length=2048), nullable=True),
        sa.Column('proposal_id', sa.String(length=36), nullable=True),
        sa.Column('source', sa.String(length=32), nullable=True),
        sa.Column('agent_run_id', sa.String(length=36), nullable=True),
        sa.Column('changes_json', sa.Text(), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolution', sa.String(length=16), nullable=True),
        sa.ForeignKeyConstraint(['resource_id'], ['tw_resources.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('tw_apply_errors', schema=None) as batch_op:
        batch_op.create_index('ix_tw_apply_errors_group', ['cause', 'missing_action', 'account_id', 'resource_type'], unique=False)
        batch_op.create_index(batch_op.f('ix_tw_apply_errors_account_id'), ['account_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_tw_apply_errors_at'), ['at'], unique=False)
        batch_op.create_index(batch_op.f('ix_tw_apply_errors_proposal_id'), ['proposal_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_tw_apply_errors_resolved_at'), ['resolved_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_tw_apply_errors_resource_id'), ['resource_id'], unique=False)


def downgrade() -> None:
    op.drop_table('tw_apply_errors')
