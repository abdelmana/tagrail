"""Tag taxonomy (référentiel) — fully data-driven, no customer-specific code."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from ..database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class JsonMixin:
    @staticmethod
    def _load(raw: str | None, default):
        if not raw:
            return default
        try:
            return json.loads(raw)
        except ValueError:
            return default


class TagDimension(Base, JsonMixin):
    __tablename__ = "tw_dimensions"

    id = Column(String(36), primary_key=True, default=_uuid)
    key = Column(String(128), nullable=False, unique=True, index=True)
    label = Column(String(255), nullable=False, default="")
    description = Column(Text, nullable=False, default="")
    required = Column(Boolean, nullable=False, default=True)
    severity = Column(String(16), nullable=False, default="medium")
    value_type = Column(String(16), nullable=False, default="free")
    pattern = Column(String(512), nullable=True)
    case_policy = Column(String(16), nullable=False, default="exact")
    aliases_json = Column(Text, nullable=False, default="[]")
    applies_to_json = Column(Text, nullable=False, default="[]")
    ignored_values_json = Column(Text, nullable=False, default="[]")  # observed values deliberately left out of triage
    default_value = Column(String(256), nullable=True)
    derive_from = Column(String(128), nullable=True)
    parent_key = Column(String(128), nullable=True)
    ai_hint = Column(Text, nullable=False, default="")
    sensitive = Column(Boolean, nullable=False, default=False)  # values masked before any LLM call
    enforcement = Column(String(16), nullable=False, default="strict")  # strict | presence | info
    sort_order = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)

    values = relationship(
        "TagAllowedValue", back_populates="dimension", cascade="all, delete-orphan",
        order_by="TagAllowedValue.sort_order, TagAllowedValue.value",
    )

    @property
    def aliases(self) -> list[str]:
        return self._load(self.aliases_json, [])

    @property
    def applies_to(self) -> list[str]:
        return self._load(self.applies_to_json, [])

    @property
    def ignored_values(self) -> list[str]:
        return self._load(self.ignored_values_json, [])


class TagAllowedValue(Base, JsonMixin):
    __tablename__ = "tw_dimension_values"
    __table_args__ = (UniqueConstraint("dimension_id", "value", name="uq_dim_value"),)

    id = Column(String(36), primary_key=True, default=_uuid)
    dimension_id = Column(String(36), ForeignKey("tw_dimensions.id", ondelete="CASCADE"), nullable=False, index=True)
    value = Column(String(256), nullable=False)
    label = Column(String(255), nullable=False, default="")
    description = Column(Text, nullable=False, default="")
    parent_value = Column(String(256), nullable=True)
    aliases_json = Column(Text, nullable=False, default="[]")
    metadata_json = Column(Text, nullable=False, default="{}")
    sort_order = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)
    source = Column(String(32), nullable=False, default="manual")  # manual | import | connector:<id>
    import_id = Column(String(36), nullable=True, index=True)  # value import batch that created it (revert)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)

    dimension = relationship("TagDimension", back_populates="values")

    @property
    def aliases(self) -> list[str]:
        return self._load(self.aliases_json, [])

    @property
    def meta(self) -> dict:
        return self._load(self.metadata_json, {})


class TagRule(Base, JsonMixin):
    __tablename__ = "tw_rules"

    id = Column(String(36), primary_key=True, default=_uuid)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=False, default="")
    kind = Column(String(32), nullable=False)  # requires | equals | forbidden_value | conditional_values
    severity = Column(String(16), nullable=False, default="medium")
    config_json = Column(Text, nullable=False, default="{}")
    applies_to_json = Column(Text, nullable=False, default="[]")
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)

    @property
    def config(self) -> dict:
        return self._load(self.config_json, {})

    @property
    def applies_to(self) -> list[str]:
        return self._load(self.applies_to_json, [])


class ReferentialConnector(Base):
    """Generic HTTP(S) JSON source that feeds the allowed values of one dimension."""
    __tablename__ = "tw_connectors"

    id = Column(String(36), primary_key=True, default=_uuid)
    name = Column(String(255), nullable=False)
    dimension_id = Column(String(36), ForeignKey("tw_dimensions.id", ondelete="CASCADE"), nullable=False)
    url = Column(String(1024), nullable=False)
    headers_enc = Column(Text, nullable=True)  # Fernet-encrypted JSON object
    items_path = Column(String(255), nullable=False, default="")
    value_field = Column(String(128), nullable=False, default="value")
    label_field = Column(String(128), nullable=True)
    parent_field = Column(String(128), nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    verify_tls = Column(Boolean, nullable=False, default=True)  # off: self-signed chain / TLS-inspecting proxy
    method = Column(String(8), nullable=False, default="GET")  # GET | POST
    body_json = Column(Text, nullable=True)  # JSON request body sent with POST (e.g. a GraphQL query); not a secret
    auth_kind = Column(String(24), nullable=False, default="none")  # none | oauth_client_credentials
    oauth_token_url = Column(String(1024), nullable=True)
    oauth_client_id = Column(String(255), nullable=True)
    oauth_secret_enc = Column(Text, nullable=True)  # Fernet-encrypted client secret
    oauth_scope = Column(String(512), nullable=True)
    oauth_client_auth = Column(String(8), nullable=False, default="basic")  # basic (HTTP Basic) | body (form fields)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    last_status = Column(String(16), nullable=True)
    last_message = Column(Text, nullable=True)
    structure_json = Column(Text, nullable=True)  # mapping + transforms of the last applied draft, reused by the next sync
    schedule_cron = Column(String(64), nullable=True)  # scheduled sync: opens a draft to review, never applies it
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)

    dimension = relationship("TagDimension")


class ValueImport(Base, JsonMixin):
    """A draft import of dimension values: source → mapping → reviewed diff → applied (revertable)."""
    __tablename__ = "tw_value_imports"

    id = Column(String(36), primary_key=True, default=_uuid)
    dimension_id = Column(String(36), ForeignKey("tw_dimensions.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(16), nullable=False, default="draft")  # draft | applied | discarded | reverted
    source_kind = Column(String(16), nullable=False, default="paste")  # paste | file | connector
    connector_id = Column(String(36), nullable=True, index=True)  # set when a connector sync produced the draft
    source_name = Column(String(255), nullable=False, default="")
    sha256 = Column(String(64), nullable=False, default="")
    raw_text = Column(Text, nullable=False, default="")  # decoded source, re-parsed when the structure changes
    structure_json = Column(Text, nullable=False, default="{}")  # table index, header, as_list, mapping, transforms
    items_json = Column(Text, nullable=False, default="[]")  # reviewed diff (one entry per value)
    stats_json = Column(Text, nullable=False, default="{}")
    result_json = Column(Text, nullable=False, default="{}")  # what apply wrote (for revert)
    created_by = Column(String(255), nullable=False, default="")
    applied_by = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)
    applied_at = Column(DateTime(timezone=True), nullable=True)
    reverted_at = Column(DateTime(timezone=True), nullable=True)

    dimension = relationship("TagDimension")
