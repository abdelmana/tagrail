"""Align databases created before migrations with the models (indexes and a column length never applied by hand).

No-op on a database created from the baseline.

Revision ID: 0002_align_legacy_schema
Revises: 0001_baseline
Create Date: 2026-10-12
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_align_legacy_schema"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None

_INDEXES = [
    ("ix_tw_dimension_values_import_id", "tw_dimension_values", "import_id"),
    ("ix_tw_proposals_job_id", "tw_proposals", "job_id"),
    ("ix_tw_resources_managed_by", "tw_resources", "managed_by"),
]


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for name, table, column in _INDEXES:
        if name not in {i["name"] for i in insp.get_indexes(table)}:
            op.create_index(name, table, [column], unique=False)
    source = next(c for c in insp.get_columns("tw_proposals") if c["name"] == "source")
    if getattr(source["type"], "length", None) not in (None, 32):
        with op.batch_alter_table("tw_proposals") as batch:
            batch.alter_column("source", existing_type=source["type"], type_=sa.String(length=32),
                               existing_nullable=False)


def downgrade() -> None:
    pass  # the baseline already holds these indexes and this length
