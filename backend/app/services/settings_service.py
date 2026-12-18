"""Singleton accessors for platform and AI settings."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models.ai_config import AIConfig
from ..models.settings import PlatformSettings


def get_platform_settings(db: Session) -> PlatformSettings:
    row = db.get(PlatformSettings, "default")
    if row is None:
        row = PlatformSettings(id="default")
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def get_ai_config(db: Session) -> AIConfig:
    cfg = db.get(AIConfig, "default")
    if cfg is None:
        s = get_settings()
        cfg = AIConfig(id="default", region=s.bedrock_region, model_id=s.bedrock_model_id,
                       max_tokens=s.bedrock_max_tokens, enabled=False)
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
    return cfg
