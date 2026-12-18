"""generic connector request (method, JSON body) and OAuth client-credentials auth

Revision ID: 0009_connector_request_auth
Revises: 0008_connector_verify_tls
Create Date: 2026-10-16 16:00:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0009_connector_request_auth'
down_revision = '0008_connector_verify_tls'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        batch_op.add_column(sa.Column('method', sa.String(length=8), nullable=False, server_default='GET'))
        batch_op.add_column(sa.Column('body_json', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('auth_kind', sa.String(length=24), nullable=False, server_default='none'))
        batch_op.add_column(sa.Column('oauth_token_url', sa.String(length=1024), nullable=True))
        batch_op.add_column(sa.Column('oauth_client_id', sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column('oauth_secret_enc', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('oauth_scope', sa.String(length=512), nullable=True))
        batch_op.add_column(sa.Column('oauth_client_auth', sa.String(length=8), nullable=False, server_default='basic'))


def downgrade() -> None:
    with op.batch_alter_table('tw_connectors', schema=None) as batch_op:
        for col in ('oauth_client_auth', 'oauth_scope', 'oauth_secret_enc', 'oauth_client_id', 'oauth_token_url',
                    'auth_kind', 'body_json', 'method'):
            batch_op.drop_column(col)
