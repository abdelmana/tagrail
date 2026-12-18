"""AI analysis jobs and token usage ledger."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Index, Integer, String, Text

from ..database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class AIJob(Base):
    """Batch tag analysis (rules → neighbours → LLM). Status: running | success | cancelled | budget | failed."""
    __tablename__ = "tw_ai_jobs"

    id = Column(String(36), primary_key=True, default=_uuid)
    status = Column(String(16), nullable=False, default="running", index=True)
    scope_json = Column(Text, nullable=False, default="{}")
    use_ai = Column(Integer, nullable=False, default=1)
    total = Column(Integer, nullable=False, default=0)
    processed = Column(Integer, nullable=False, default=0)
    stages_json = Column(Text, nullable=False, default="{}")  # {rule, neighbour, ai, none, ai_batches, ai_batches_total}
    suggestions = Column(Integer, nullable=False, default=0)
    confidence_json = Column(Text, nullable=False, default="{}")  # {high, medium, low}
    proposals_created = Column(Integer, nullable=False, default=0)
    token_budget = Column(Integer, nullable=False, default=0)
    tokens_in = Column(Integer, nullable=False, default=0)
    tokens_out = Column(Integer, nullable=False, default=0)
    tokens_saved = Column(Integer, nullable=False, default=0)
    ai_skipped = Column(Integer, nullable=False, default=0)  # resources left without LLM pass (budget/cancel)
    log_json = Column(Text, nullable=False, default="[]")
    error = Column(Text, nullable=True)
    created_by = Column(String(255), nullable=False, default="system")
    started_at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    @staticmethod
    def _load(raw: str | None, default):
        try:
            return json.loads(raw) if raw else default
        except ValueError:
            return default

    @property
    def stages(self) -> dict:
        return self._load(self.stages_json, {})

    @property
    def log(self) -> list:
        return self._load(self.log_json, [])


class AIUsage(Base):
    """One LLM invocation (or batch) — feeds daily budgets and the usage chart."""
    __tablename__ = "tw_ai_usage"

    id = Column(String(36), primary_key=True, default=_uuid)
    at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)
    feature = Column(String(32), nullable=False)  # copilot | suggest | job | assist | briefing | explain | agent | test
    actor = Column(String(255), nullable=True)
    model_id = Column(String(512), nullable=True)
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    cache_read_tokens = Column(Integer, nullable=False, default=0)
    cache_write_tokens = Column(Integer, nullable=False, default=0)
    saved_tokens = Column(Integer, nullable=False, default=0)  # estimate avoided by rules/neighbour stages
    job_id = Column(String(36), nullable=True, index=True)


class TraceSpan(Base):
    """One real step of an agent run / AI job: a tool call, an LLM call, a validation, a proposal or an AWS apply."""
    __tablename__ = "tw_trace_spans"
    __table_args__ = (Index("ix_tw_trace_spans_run_seq", "agent_run_id", "seq"),)  # hot query path

    id = Column(Integer, primary_key=True, autoincrement=True)
    agent_run_id = Column(String(36), nullable=True, index=True)
    job_id = Column(String(36), nullable=True, index=True)
    seq = Column(Integer, nullable=False, default=0)
    phase = Column(String(16), nullable=False)  # scan | analyse | local | llm | validate | proposal | apply
    name = Column(String(128), nullable=False)
    status = Column(String(16), nullable=False, default="ok")  # ok | rejected | failed | skipped | none
    resource_id = Column(String(36), nullable=True, index=True)
    batch = Column(Integer, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)
    duration_ms = Column(Integer, nullable=True)
    tokens_in = Column(Integer, nullable=False, default=0)
    tokens_out = Column(Integer, nullable=False, default=0)
    data_json = Column(Text, nullable=False, default="{}")

    @property
    def data(self) -> dict:
        return AIJob._load(self.data_json, {})


class CopilotPlan(Base):
    """Changes prepared by the copilot. Nothing is written until its author validates the plan."""
    __tablename__ = "tw_copilot_plans"

    id = Column(String(36), primary_key=True, default=_uuid)
    kind = Column(String(16), nullable=False)  # tag | fix | proposals | waive | unwaive | revert
    status = Column(String(16), nullable=False, default="draft")  # draft | applying | done | proposed | cancelled
    title = Column(String(300), nullable=False, default="")
    params_json = Column(Text, nullable=False, default="{}")
    summary_json = Column(Text, nullable=False, default="{}")
    items_json = Column(Text, nullable=False, default="[]")
    result_json = Column(Text, nullable=False, default="{}")
    job_id = Column(String(36), nullable=True)
    created_by = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    decided_at = Column(DateTime(timezone=True), nullable=True)

    @property
    def params(self) -> dict:
        return AIJob._load(self.params_json, {})

    @property
    def summary(self) -> dict:
        return AIJob._load(self.summary_json, {})

    @property
    def items(self) -> list:
        return AIJob._load(self.items_json, [])

    @property
    def result(self) -> dict:
        return AIJob._load(self.result_json, {})
