"""Immutable audit trail of every mutating action."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, String, Text

from ..database import Base


class AuditEvent(Base):
    __tablename__ = "tw_audit"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
    actor_id = Column(String(36), nullable=True)
    actor = Column(String(255), nullable=False, default="system", index=True)
    action = Column(String(64), nullable=False, index=True)
    target_type = Column(String(64), nullable=True)
    target_id = Column(String(255), nullable=True)
    detail_json = Column(Text, nullable=False, default="{}")
    ip = Column(String(64), nullable=True)
