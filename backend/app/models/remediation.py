"""Remediation proposals and background jobs."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Float, ForeignKey, Index, Integer, String, Text

from ..database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class Proposal(Base):
    """A set of tag changes for one resource. Status: pending → approved → applied (or rejected/failed/rolled_back/superseded)."""
    __tablename__ = "tw_proposals"
    __table_args__ = (Index("ix_tw_proposals_status_resource", "status", "resource_id"),)  # hot query path

    id = Column(String(36), primary_key=True, default=_uuid)
    resource_id = Column(String(36), ForeignKey("tw_resources.id", ondelete="CASCADE"), nullable=False, index=True)
    arn = Column(String(2048), nullable=False)
    source = Column(String(32), nullable=False, default="rule")  # rule | neighbour | ai | hybrid | manual | skill | regression_revert
    status = Column(String(16), nullable=False, default="pending", index=True)
    changes_json = Column(Text, nullable=False, default="[]")  # [{key, from, to, reason, confidence, source}]
    before_tags_json = Column(Text, nullable=True)
    confidence = Column(Float, nullable=False, default=0.0)
    rationale = Column(Text, nullable=False, default="")
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)
    created_by = Column(String(255), nullable=False, default="system")
    decided_by = Column(String(255), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    applied_by = Column(String(255), nullable=True)
    applied_at = Column(DateTime(timezone=True), nullable=True)
    error = Column(Text, nullable=True)
    agent_run_id = Column(String(36), nullable=True, index=True)
    job_id = Column(String(36), nullable=True, index=True)  # AI analysis job that produced it
    applied_job_id = Column(String(36), nullable=True, index=True)  # apply job that wrote it on AWS (campaigns)
    meta_json = Column(Text, nullable=False, default="{}")  # model, tokens, stage counts

    @property
    def meta(self) -> dict:
        try:
            return json.loads(self.meta_json or "{}")
        except ValueError:
            return {}

    @property
    def changes(self) -> list[dict]:
        try:
            return json.loads(self.changes_json or "[]")
        except ValueError:
            return []


class Job(Base):
    """Long-running background task tracked in DB (works with several API replicas)."""
    __tablename__ = "tw_jobs"

    id = Column(String(36), primary_key=True, default=_uuid)
    kind = Column(String(32), nullable=False)
    status = Column(String(16), nullable=False, default="running")  # running | success | failed
    progress = Column(Integer, nullable=False, default=0)
    total = Column(Integer, nullable=False, default=0)
    message = Column(Text, nullable=False, default="")
    result_json = Column(Text, nullable=False, default="{}")
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class ApplyError(Base):
    """A failed tag write on AWS (AWS errors page). Active while resolved_at is null: at most one per resource,
    a newer failure supersedes the previous one and a successful apply resolves it."""
    __tablename__ = "tw_apply_errors"
    __table_args__ = (Index("ix_tw_apply_errors_group", "cause", "missing_action", "account_id", "resource_type"),)

    id = Column(String(36), primary_key=True, default=_uuid)
    at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)
    cause = Column(String(32), nullable=False)
    missing_action = Column(String(128), nullable=True)
    policy = Column(String(16), nullable=True)  # identity | resource | scp | boundary | session: the policy AWS blames
    principal = Column(String(2048), nullable=True)  # IAM ARN of the caller, as reported by AWS
    handled = Column(String(16), nullable=True)  # removed | waived: what Tagrail did about it
    account_id = Column(String(36), nullable=True, index=True)
    aws_account_id = Column(String(12), nullable=True)
    region = Column(String(32), nullable=True)
    resource_type = Column(String(128), nullable=True)
    resource_id = Column(String(36), ForeignKey("tw_resources.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(512), nullable=True)
    arn = Column(String(2048), nullable=True)
    proposal_id = Column(String(36), nullable=True, index=True)
    source = Column(String(32), nullable=True)
    agent_run_id = Column(String(36), nullable=True)
    changes_json = Column(Text, nullable=False, default="[]")
    error = Column(Text, nullable=False, default="")
    resolved_at = Column(DateTime(timezone=True), nullable=True, index=True)
    resolution = Column(String(16), nullable=True)  # succeeded | superseded | deleted
