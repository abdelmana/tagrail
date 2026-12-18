"""Bedrock model factory (Strands), token accounting and budgets."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, time, timezone

import boto3
from botocore.config import Config
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models.account import Account
from ..models.ai import AIUsage
from ..services.aws_service import TAGRAIL_UA, get_cached_session
from ..services.settings_service import get_ai_config

log = logging.getLogger(__name__)


class AIUnavailable(Exception):
    """AI disabled, not configured or out of budget."""


def is_enabled(db: Session) -> bool:
    cfg = get_ai_config(db)
    return bool(cfg.enabled and cfg.model_id)


def _session(db: Session, cfg) -> tuple[boto3.Session, bool]:
    account = db.get(Account, cfg.account_id) if cfg.account_id else None
    if account is not None:
        return get_cached_session(account), bool(account.ssl_verify)
    profile = get_settings().bedrock_aws_profile
    return (boto3.Session(profile_name=profile) if profile else boto3.Session()), True


# model_id -> accepts `temperature` (recent Claude models reject it as deprecated); filled by a 1-token probe.
_TEMPERATURE_OK: dict[str, bool] = {}
_TEMPERATURE_LOCK = threading.Lock()


def max_output_tokens(db: Session) -> int:
    """Output token ceiling of every AI call: the value set in Settings → AI."""
    return get_ai_config(db).max_tokens or get_settings().bedrock_max_tokens or 2048


def _accepts_temperature(client, model_id: str) -> bool:
    with _TEMPERATURE_LOCK:
        if model_id in _TEMPERATURE_OK:
            return _TEMPERATURE_OK[model_id]
    try:
        client.converse(modelId=model_id, messages=[{"role": "user", "content": [{"text": "ping"}]}],
                        inferenceConfig={"maxTokens": 1, "temperature": 0.0})
        ok = True
    except Exception as e:  # noqa: BLE001
        if "temperature" not in str(e).lower():
            return True  # unrelated failure (auth, throttling…): the real call reports it; probe again next time
        ok = False
        log.info("Bedrock model %s rejects temperature: sent without it", model_id)
    with _TEMPERATURE_LOCK:
        _TEMPERATURE_OK[model_id] = ok
    return ok


def build_model(db: Session, *, max_tokens: int | None = None, temperature: float = 0.1, streaming: bool = True):
    """A Strands BedrockModel with prompt caching; credentials stay inside the boto session.

    `max_tokens` defaults to Settings → AI (only the connection test overrides it). `temperature` is dropped for
    models that reject it."""
    from strands.models import BedrockModel
    from strands.models.model import CacheConfig

    cfg = get_ai_config(db)
    if not cfg.enabled or not cfg.model_id:
        raise AIUnavailable("AI is disabled. Configure it in Settings → AI.")
    session, ssl_verify = _session(db, cfg)
    region = cfg.region or "us-east-1"
    client_config = Config(user_agent_extra=f"{TAGRAIL_UA} strands-agents", read_timeout=120, connect_timeout=10,
                           retries={"max_attempts": 4, "mode": "adaptive"})
    # The cached account session may target another region: pin the Bedrock region (and TLS policy) explicitly.
    client = session.client("bedrock-runtime", region_name=region, config=client_config,
                            verify=None if ssl_verify else False)
    model = BedrockModel(
        boto_session=session,
        boto_client_config=client_config,
        model_id=cfg.model_id,
        max_tokens=max_tokens or max_output_tokens(db),
        temperature=temperature if _accepts_temperature(client, cfg.model_id) else None,
        streaming=streaming,
        cache_config=CacheConfig(strategy="auto"),
    )
    model.client = client
    return model


# ── Usage ledger ───────────────────────────────────────────────────────────

def usage_from_result(result) -> dict:
    """Token usage of a Strands AgentResult (accumulated over all model calls of the invocation)."""
    return usage_from_metrics(getattr(result, "metrics", None))


def usage_from_metrics(metrics) -> dict:
    u = dict(getattr(metrics, "accumulated_usage", {}) or {})
    return {
        "input": int(u.get("inputTokens", 0)), "output": int(u.get("outputTokens", 0)),
        "cache_read": int(u.get("cacheReadInputTokens", 0)), "cache_write": int(u.get("cacheWriteInputTokens", 0)),
    }


def record(db: Session, feature: str, usage: dict, actor: str | None = None, job_id: str | None = None,
           saved: int = 0) -> None:
    cfg = get_ai_config(db)
    db.add(AIUsage(
        feature=feature, actor=actor, model_id=cfg.model_id, job_id=job_id, saved_tokens=saved,
        input_tokens=usage.get("input", 0), output_tokens=usage.get("output", 0),
        cache_read_tokens=usage.get("cache_read", 0), cache_write_tokens=usage.get("cache_write", 0),
    ))
    db.commit()


def used_today(db: Session) -> int:
    start = datetime.combine(datetime.now(timezone.utc).date(), time.min, tzinfo=timezone.utc)
    total = db.query(func.coalesce(func.sum(AIUsage.input_tokens + AIUsage.output_tokens + AIUsage.cache_write_tokens), 0)) \
        .filter(AIUsage.at >= start).scalar()
    return int(total or 0)


def remaining_today(db: Session) -> int:
    return max(0, get_ai_config(db).daily_token_budget - used_today(db))


def ensure_budget(db: Session, needed: int = 1) -> int:
    """Raise when the daily budget is exhausted; returns what is left."""
    left = remaining_today(db)
    if left < needed:
        raise AIUnavailable("Daily AI token budget reached. Rules and neighbour stages remain available.")
    return left


class TokenMeter:
    """Thread-safe counter shared by the parallel workers of one job."""

    def __init__(self, budget: int):
        self.budget = budget
        self.input = self.output = self.cache_read = self.cache_write = 0
        self._lock = threading.Lock()

    def add(self, usage: dict) -> None:
        with self._lock:
            self.input += usage.get("input", 0)
            self.output += usage.get("output", 0)
            self.cache_read += usage.get("cache_read", 0)
            self.cache_write += usage.get("cache_write", 0)

    @property
    def used(self) -> int:
        return self.input + self.output + self.cache_write

    def exhausted(self, reserve: int = 0) -> bool:
        return self.budget > 0 and self.used + reserve >= self.budget
