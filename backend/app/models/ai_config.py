"""models/ai_config.py — AI / Bedrock configuration stored in DB."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, Integer, String

from ..database import Base


class AIConfig(Base):
    """Single-row table holding Bedrock / AI configuration."""
    __tablename__ = "ai_config"

    id: str = Column(String(36), primary_key=True, default="default")

    # ── AWS account to use for Bedrock calls ──────────────────────────────
    account_id: str | None = Column(String(36), nullable=True)   # FK to accounts.id (logical)

    # ── Bedrock parameters ────────────────────────────────────────────────
    region:     str | None = Column(String(32),  nullable=True, default="us-east-1")
    model_id:   str | None = Column(String(512), nullable=True)
    max_tokens: int | None = Column(Integer,     nullable=True, default=2048)
    enabled:    bool       = Column(Boolean,     nullable=False, default=True)
    job_token_budget:   int = Column(Integer, nullable=False, default=200_000)
    daily_token_budget: int = Column(Integer, nullable=False, default=2_000_000)
