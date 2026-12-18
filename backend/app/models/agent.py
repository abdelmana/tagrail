"""Autonomous compliance agents and their runs."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text

from ..database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


def _loads(raw: str | None, default):
    try:
        return json.loads(raw) if raw else default
    except ValueError:
        return default


class Agent(Base):
    __tablename__ = "tw_agents"

    id = Column(String(36), primary_key=True, default=_uuid)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=False, default="")
    enabled = Column(Boolean, nullable=False, default=True)
    mode = Column(String(16), nullable=False, default="propose")  # observe | propose | autopilot
    schedule_cron = Column(String(64), nullable=True)  # crontab; empty = manual only
    account_ids_json = Column(Text, nullable=False, default="[]")  # empty = all enabled accounts
    resource_types_json = Column(Text, nullable=False, default="[]")  # glob service:type; empty = all
    use_ai = Column(Boolean, nullable=False, default=True)
    engine = Column(String(16), nullable=False, default="full")  # rules | neighbour | full (LLM for the rest)
    token_budget = Column(Integer, nullable=False, default=100_000)
    min_confidence = Column(Float, nullable=False, default=0.9)
    max_changes_per_run = Column(Integer, nullable=False, default=50)
    protected_keys_json = Column(Text, nullable=False, default="[]")
    target_keys_json = Column(Text, nullable=False, default="[]")  # empty = every dimension
    allow_overwrite = Column(Boolean, nullable=False, default=False)
    dry_run = Column(Boolean, nullable=False, default=False)
    notify = Column(Boolean, nullable=False, default=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)

    @property
    def account_ids(self) -> list[str]:
        return _loads(self.account_ids_json, [])

    @property
    def resource_types(self) -> list[str]:
        return _loads(self.resource_types_json, [])

    @property
    def protected_keys(self) -> list[str]:
        return _loads(self.protected_keys_json, [])

    @property
    def target_keys(self) -> list[str]:
        return _loads(self.target_keys_json, [])


class AgentSkill(Base):
    """A business rule compiled into a declarative spec (see services/skills.py), executed by its agent."""
    __tablename__ = "tw_agent_skills"

    id = Column(String(36), primary_key=True, default=_uuid)
    agent_id = Column(String(36), ForeignKey("tw_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=False, default="")  # the business rule, as written by the user
    spec_json = Column(Text, nullable=False, default="{}")
    enabled = Column(Boolean, nullable=False, default=True)
    auto_apply = Column(Boolean, nullable=False, default=False)  # autopilot may apply its fixes
    chat_json = Column(Text, nullable=False, default="[]")  # design conversation, kept for later refinement
    stats_json = Column(Text, nullable=False, default="{}")  # last preview on the inventory
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)

    @property
    def spec(self) -> dict:
        return _loads(self.spec_json, {})

    @property
    def chat(self) -> list[dict]:
        return _loads(self.chat_json, [])

    @property
    def stats(self) -> dict:
        return _loads(self.stats_json, {})


class AgentRun(Base):
    __tablename__ = "tw_agent_runs"

    id = Column(String(36), primary_key=True, default=_uuid)
    agent_id = Column(String(36), ForeignKey("tw_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    trigger = Column(String(16), nullable=False, default="manual")
    triggered_by = Column(String(255), nullable=True)
    status = Column(String(16), nullable=False, default="running")  # running | success | failed
    started_at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    scan_id = Column(String(36), nullable=True)
    findings = Column(Integer, nullable=False, default=0)
    proposals_created = Column(Integer, nullable=False, default=0)
    auto_applied = Column(Integer, nullable=False, default=0)
    failed = Column(Integer, nullable=False, default=0)
    summary = Column(Text, nullable=False, default="")
    steps_json = Column(Text, nullable=False, default="[]")
    params_json = Column(Text, nullable=False, default="{}")  # effective settings of this run (agent + overrides)
    progress_json = Column(Text, nullable=False, default="{}")  # live counters per phase

    @property
    def steps(self) -> list[dict]:
        return _loads(self.steps_json, [])

    @property
    def params(self) -> dict:
        return _loads(self.params_json, {})

    @property
    def progress(self) -> dict:
        return _loads(self.progress_json, {})
