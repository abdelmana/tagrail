"""Platform-wide settings (singleton) and notification channels."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from ..database import Base


def _loads(raw: str | None, default):
    try:
        return json.loads(raw) if raw else default
    except ValueError:
        return default


class PlatformSettings(Base):
    __tablename__ = "tw_settings"

    id = Column(String(16), primary_key=True, default="default")
    organization_name = Column(String(255), nullable=False, default="")
    excluded_types_json = Column(Text, nullable=False, default='["cloudformation:stack", "ec2:dhcp-options", "ssm:session"]')
    excluded_arn_patterns_json = Column(Text, nullable=False, default="[]")
    exclusion_reasons_json = Column(Text, nullable=False, default="{}")  # pattern → why it is out of scope
    ignored_tag_prefixes_json = Column(Text, nullable=False, default='["aws:"]')
    retention_days = Column(Integer, nullable=False, default=180)
    max_parallel_accounts = Column(Integer, nullable=False, default=4)
    attribution_enabled = Column(Boolean, nullable=False, default=True)
    attribution_max_per_scan = Column(Integer, nullable=False, default=25)
    four_eyes = Column(Boolean, nullable=False, default=False)
    scan_cron = Column(String(64), nullable=True, default="0 6 * * *")
    empty_values_json = Column(Text, nullable=False, default='["NA", "N/A", "none", "null", "-", "TBD", "todo"]')
    iac_rules_json = Column(Text, nullable=True)  # NULL = generic defaults (services/iac.py)
    config_relationships = Column(Boolean, nullable=False, default=True)  # read AWS Config relationships during scans
    copilot_protected_keys_json = Column(Text, nullable=False, default="[]")  # keys the copilot may never write
    # Guards of the writes on AWS (services/remediation_service.py::apply_guards): per-account circuit breakers.
    apply_denied_min_attempts = Column(Integer, nullable=False, default=10)
    apply_denied_max_rate_pct = Column(Integer, nullable=False, default=50)
    apply_max_connection_errors = Column(Integer, nullable=False, default=3)
    # Mass rollback (services/campaigns.py::rollback_limits): parallel accounts under SQLite, previews per user and minute.
    rollback_sqlite_workers = Column(Integer, nullable=False, default=2)
    rollback_preview_per_minute = Column(Integer, nullable=False, default=10)
    # Kill switch: every autopilot agent run (scheduled or manual) falls back to propose while it is on.
    autopilot_paused = Column(Boolean, nullable=False, default=False)
    autopilot_paused_by = Column(String(255), nullable=True)
    autopilot_paused_at = Column(DateTime(timezone=True), nullable=True)

    @property
    def empty_values(self) -> list[str]:
        return _loads(self.empty_values_json, [])

    @property
    def copilot_protected_keys(self) -> list[str]:
        return _loads(self.copilot_protected_keys_json, [])

    @property
    def iac_rules(self) -> list[dict]:
        from ..services.iac import DEFAULT_RULES
        return _loads(self.iac_rules_json, []) if self.iac_rules_json else [dict(r) for r in DEFAULT_RULES]

    @property
    def excluded_types(self) -> list[str]:
        return _loads(self.excluded_types_json, [])

    @property
    def excluded_arn_patterns(self) -> list[str]:
        return _loads(self.excluded_arn_patterns_json, [])

    @property
    def exclusion_reasons(self) -> dict[str, str]:
        return _loads(self.exclusion_reasons_json, {})

    @property
    def ignored_tag_prefixes(self) -> list[str]:
        return _loads(self.ignored_tag_prefixes_json, ["aws:"])


class NotificationChannel(Base):
    __tablename__ = "tw_notification_channels"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(255), nullable=False)
    kind = Column(String(16), nullable=False, default="webhook")  # slack | teams | webhook
    url_enc = Column(Text, nullable=False)
    events_json = Column(Text, nullable=False, default='["regression", "agent_run", "apply_failed"]')
    enabled = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))

    @property
    def events(self) -> list[str]:
        return _loads(self.events_json, [])
