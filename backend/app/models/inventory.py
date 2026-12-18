"""Inventory: scan runs, current resource state and per-resource timeline."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, String, Text

from ..database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


def _loads(raw: str | None, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


class ScanRun(Base):
    __tablename__ = "tw_scans"

    id = Column(String(36), primary_key=True, default=_uuid)
    trigger = Column(String(16), nullable=False, default="manual")  # manual | schedule | agent
    status = Column(String(16), nullable=False, default="running")  # running | success | partial | failed
    triggered_by = Column(String(255), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    account_ids_json = Column(Text, nullable=False, default="[]")
    taxonomy_version = Column(String(64), nullable=True)
    total = Column(Integer, nullable=False, default=0)
    compliant = Column(Integer, nullable=False, default=0)
    non_compliant = Column(Integer, nullable=False, default=0)
    score = Column(Float, nullable=False, default=0.0)
    regressions = Column(Integer, nullable=False, default=0)
    fixed = Column(Integer, nullable=False, default=0)
    discovered = Column(Integer, nullable=False, default=0)
    by_account_json = Column(Text, nullable=False, default="{}")
    by_dimension_json = Column(Text, nullable=False, default="{}")
    by_service_json = Column(Text, nullable=False, default="{}")
    # {"<account_id>|<resource_type>": [total, compliant, score_sum]} — scoped trends.
    by_slice_json = Column(Text, nullable=False, default="{}")
    errors_json = Column(Text, nullable=False, default="[]")
    progress_json = Column(Text, nullable=False, default="{}")
    # {"<account_id>": {"<exclusion pattern>": {"<resource_type>": count}}} — what the exclusions hid.
    excluded_json = Column(Text, nullable=False, default="{}")

    @property
    def errors(self) -> list:
        return _loads(self.errors_json, [])


class Resource(Base):
    """Latest known state of an AWS resource (one row per ARN)."""
    __tablename__ = "tw_resources"
    __table_args__ = (Index("ix_tw_resources_account_deleted", "account_id", "deleted_at"),)  # hot query path

    id = Column(String(36), primary_key=True, default=_uuid)
    arn = Column(String(2048), nullable=False, unique=True, index=True)
    account_id = Column(String(36), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=True, index=True)
    aws_account_id = Column(String(12), nullable=True, index=True)
    region = Column(String(32), nullable=False, default="", index=True)
    service = Column(String(64), nullable=False, default="", index=True)
    resource_type = Column(String(128), nullable=False, default="", index=True)  # service:type
    resource_id = Column(String(1024), nullable=False, default="")
    name = Column(String(512), nullable=False, default="")
    tags_json = Column(Text, nullable=False, default="{}")
    compliant = Column(Boolean, nullable=False, default=False, index=True)
    score = Column(Integer, nullable=False, default=0)
    violations_json = Column(Text, nullable=False, default="[]")
    violation_keys = Column(Text, nullable=False, default="")  # ",key1,key2," for LIKE filtering
    warnings_json = Column(Text, nullable=False, default="[]")  # deviations tolerated by the dimension enforcement
    managed_by = Column(String(16), nullable=True, index=True)  # iac | manual | NULL = undetermined
    iac_tool = Column(String(64), nullable=True)
    iac_source = Column(String(512), nullable=True)
    links_json = Column(Text, nullable=False, default="[]")  # AWS Config relationships [{arn, rel, type}]
    first_seen_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    last_seen_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    status_changed_at = Column(DateTime(timezone=True), nullable=True)
    deleted_at = Column(DateTime(timezone=True), nullable=True, index=True)
    gone_reason = Column(String(64), nullable=True)  # AWS confirmed the resource no longer exists (stale Tagging API record)
    last_scan_id = Column(String(36), nullable=True)
    waived = Column(Boolean, nullable=False, default=False)
    waiver_reason = Column(Text, nullable=True)
    waiver_until = Column(DateTime(timezone=True), nullable=True)
    waiver_by = Column(String(255), nullable=True)
    waiver_origin = Column(String(16), nullable=True)  # tagrail (failed write) | user; NULL on older rows = derived
    waiver_cause = Column(String(32), nullable=True)  # apply_errors cause of an automatic waiver (AccessDenied, Unsupported…)
    last_actor = Column(String(512), nullable=True)
    last_actor_tool = Column(String(32), nullable=True)

    @property
    def tags(self) -> dict:
        return _loads(self.tags_json, {})

    @property
    def violations(self) -> list:
        return _loads(self.violations_json, [])

    @property
    def warnings(self) -> list:
        return _loads(self.warnings_json, [])

    @property
    def links(self) -> list:
        return _loads(self.links_json, [])


class ResourceEvent(Base):
    """Timeline entry: discovered | reappeared | regression | fixed | rescored | tags_changed | deleted | excluded |
    remediated | rolled_back | waived | waiver_lifted | attributed."""
    __tablename__ = "tw_resource_events"
    __table_args__ = (Index("ix_tw_resource_events_scan_kind", "scan_id", "kind"),  # hot query path
                      Index("ix_tw_resource_events_kind_closed", "kind", "closed_at"))

    id = Column(String(36), primary_key=True, default=_uuid)
    resource_id = Column(String(36), ForeignKey("tw_resources.id", ondelete="CASCADE"), nullable=False, index=True)
    scan_id = Column(String(36), nullable=True)
    kind = Column(String(32), nullable=False, index=True)
    at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)
    before_tags_json = Column(Text, nullable=True)
    after_tags_json = Column(Text, nullable=True)
    actor = Column(String(512), nullable=True)
    actor_source = Column(String(32), nullable=True)  # cloudtrail | tagrail | unknown
    tool = Column(String(32), nullable=True)  # console | terraform | cloudformation | cli | sdk | tagrail
    detail_json = Column(Text, nullable=False, default="{}")
    # Regression lifecycle (kind == "regression" only): open while closed_at is NULL, see services/regression_lifecycle.py.
    closed_at = Column(DateTime(timezone=True), nullable=True)
    close_cause = Column(String(16), nullable=True)  # fixed | remediated | rescored | deleted
    closed_by_event_id = Column(String(36), nullable=True)
    reopened_count = Column(Integer, nullable=False, default=0)
    # State of the resource as the scans count it, before / after the event (services/resource_state.py); NULL for events older than migration 0019.
    in_scope_before = Column(Boolean, nullable=True)
    in_scope_after = Column(Boolean, nullable=True)
    compliant_before = Column(Boolean, nullable=True)
    compliant_after = Column(Boolean, nullable=True)
    score_before = Column(Integer, nullable=True)
    score_after = Column(Integer, nullable=True)

    @property
    def detail(self) -> dict:
        return _loads(self.detail_json, {})
