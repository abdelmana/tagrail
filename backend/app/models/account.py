"""models/account.py — AWS account / credential profile."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import relationship

from ..database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Account(Base):
    """
    AWS credential profile.
    Secrets (secret_access_key, session_token) are Fernet-encrypted before storage.
    """
    __tablename__ = "accounts"

    id:                    str           = Column(String(36),  primary_key=True)
    name:                  str           = Column(String(128), nullable=False, unique=True)

    # ── Auth type: "local_profile" | "access_key" | "assume_role" ─────────
    type:                  str           = Column(String(32),  nullable=False, default="local_profile")
    region:                str           = Column(String(32),  nullable=False, default="us-east-1")
    is_default:            bool          = Column(Boolean,     nullable=False, default=False)

    # ── Access key auth ───────────────────────────────────────────────────
    access_key_id:         str | None   = Column(String(128), nullable=True)
    secret_access_key_enc: str | None   = Column(Text,        nullable=True)   # encrypted

    # ── Local profile ─────────────────────────────────────────────────────
    profile_name:          str | None   = Column(String(128), nullable=True)

    # ── Assume role ───────────────────────────────────────────────────────
    role_arn:              str | None   = Column(String(255), nullable=True)
    source_type:           str           = Column(String(32),  nullable=False, default="local_profile")
    external_id:           str | None   = Column(String(255), nullable=True)
    session_name:          str           = Column(String(128), nullable=False, default="tagrail-session")

    # ── TLS ───────────────────────────────────────────────────────────────
    ssl_verify:            bool          = Column(Boolean,     nullable=False, default=True)

    # ── Tagrail scan scope ────────────────────────────────────────────────
    aws_account_id:        str | None   = Column(String(12),  nullable=True)
    scan_regions:          str           = Column(Text,        nullable=False, default="")   # CSV; empty = region
    inventory_source:      str           = Column(String(16),  nullable=False, default="tagging_api")  # tagging_api | config
    environment_hint:      str | None   = Column(String(64),  nullable=True)
    enabled:               bool          = Column(Boolean,     nullable=False, default=True)
    write_enabled:         bool          = Column(Boolean,     nullable=False, default=True)   # false = tags never written
    last_scan_at:          datetime | None = Column(DateTime(timezone=True), nullable=True)

    # ── Audit ─────────────────────────────────────────────────────────────
    created_by:            str | None   = Column(String(36),  ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at:            datetime      = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at:            datetime      = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)

    creator = relationship("User", foreign_keys=[created_by])

    @property
    def regions(self) -> list[str]:
        regs = [r.strip() for r in (self.scan_regions or "").split(",") if r.strip()]
        return regs or [self.region or "us-east-1"]
