"""Platform, AI, identity provider and notification settings."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import scheduler
from ..config import get_settings
from ..core.rbac import is_super_admin, require_permission
from ..core.security import encrypt_secret
from ..database import get_db
from ..models.account import Account
from ..models.idp_config import IDPConfig
from ..models.settings import NotificationChannel
from ..models.user import User
from ..services import audit, evaluation, iac, notify
from ..services.net_guard import OutboundBlocked, validate_url
from ..services.campaigns import rollback_limits
from ..services.remediation_service import apply_guards
from ..services.scanner import hide_excluded
from ..services.settings_service import get_ai_config, get_platform_settings
from ._common import client_ip, get_or_404

router = APIRouter(prefix="/api/settings", tags=["Settings"])


# ── Platform ───────────────────────────────────────────────────────────────

class PlatformIn(BaseModel):
    organization_name: str = Field(default="", max_length=255)
    excluded_types: list[str] = Field(default_factory=list, max_length=200)
    excluded_arn_patterns: list[str] = Field(default_factory=list, max_length=200)
    exclusion_reasons: Optional[dict[str, str]] = Field(default=None, max_length=400)
    ignored_tag_prefixes: list[str] = Field(default_factory=lambda: ["aws:"], max_length=50)
    retention_days: int = Field(default=180, ge=7, le=3650)
    max_parallel_accounts: int = Field(default=4, ge=1, le=16)
    attribution_enabled: bool = True
    attribution_max_per_scan: int = Field(default=25, ge=0, le=500)
    four_eyes: bool = False
    config_relationships: bool = True
    scan_cron: Optional[str] = Field(default=None, max_length=64)
    empty_values: Optional[list[str]] = Field(default=None, max_length=100)
    copilot_protected_keys: Optional[list[str]] = Field(default=None, max_length=100)
    # Write guards (None = unchanged): AccessDenied breaker and consecutive connection errors, per account.
    apply_denied_min_attempts: Optional[int] = Field(default=None, ge=3, le=1000)
    apply_denied_max_rate_pct: Optional[int] = Field(default=None, ge=10, le=100)
    apply_max_connection_errors: Optional[int] = Field(default=None, ge=1, le=20)
    rollback_sqlite_workers: Optional[int] = Field(default=None, ge=1, le=4)
    rollback_preview_per_minute: Optional[int] = Field(default=None, ge=1, le=120)
    iac_rules: Optional[list["IacRuleIn"]] = Field(default=None, max_length=iac.MAX_RULES)


class IacRuleIn(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    op: Literal["exists", "equals", "matches"] = "exists"
    value: str = Field(default="", max_length=256)
    result: Literal["iac", "manual"] = "iac"
    tool: str = Field(default="", max_length=64)
    source_key: str = Field(default="", max_length=128)


class IacPreviewIn(BaseModel):
    rules: list[IacRuleIn] = Field(max_length=iac.MAX_RULES)


PlatformIn.model_rebuild()


def _platform_dict(s) -> dict:
    return {
        "organization_name": s.organization_name, "excluded_types": s.excluded_types,
        "excluded_arn_patterns": s.excluded_arn_patterns, "exclusion_reasons": s.exclusion_reasons,
        "ignored_tag_prefixes": s.ignored_tag_prefixes,
        "retention_days": s.retention_days, "max_parallel_accounts": s.max_parallel_accounts,
        "attribution_enabled": s.attribution_enabled, "attribution_max_per_scan": s.attribution_max_per_scan,
        "four_eyes": s.four_eyes, "config_relationships": bool(s.config_relationships),
        "scan_cron": s.scan_cron, "scheduler_timezone": get_settings().scheduler_timezone,
        "empty_values": s.empty_values, "copilot_protected_keys": s.copilot_protected_keys, "iac_rules": s.iac_rules, "iac_default_rules": list(iac.DEFAULT_RULES),
        **apply_guards(s), **rollback_limits(s),
        "autopilot_paused": bool(s.autopilot_paused), "autopilot_paused_by": s.autopilot_paused_by,
        "autopilot_paused_at": s.autopilot_paused_at.isoformat() if s.autopilot_paused_at else None,
    }


@router.get("/platform", dependencies=[Depends(require_permission("settings:read"))])
def get_platform(db: Session = Depends(get_db)):
    return _platform_dict(get_platform_settings(db))


@router.put("/platform")
def put_platform(body: PlatformIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("settings:write"))):
    if body.scan_cron:
        try:
            scheduler.validate_cron(body.scan_cron)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"Invalid cron expression: {e}")
    s = get_platform_settings(db)
    s.organization_name = body.organization_name
    s.excluded_types_json = json.dumps([t.lower() for t in body.excluded_types if t])
    s.excluded_arn_patterns_json = json.dumps([p for p in body.excluded_arn_patterns if p])
    reasons = s.exclusion_reasons if body.exclusion_reasons is None else body.exclusion_reasons
    # Only reasons of patterns still configured are kept (types are stored lower-cased).
    patterns = set(s.excluded_types) | set(s.excluded_arn_patterns)
    keyed = {(k if k in patterns else k.lower()): v for k, v in reasons.items()}
    s.exclusion_reasons_json = json.dumps({k: v.strip()[:300] for k, v in keyed.items() if k in patterns and v and v.strip()})
    s.ignored_tag_prefixes_json = json.dumps([p for p in body.ignored_tag_prefixes if p])
    s.retention_days, s.max_parallel_accounts = body.retention_days, body.max_parallel_accounts
    s.attribution_enabled, s.attribution_max_per_scan = body.attribution_enabled, body.attribution_max_per_scan
    s.four_eyes, s.scan_cron = body.four_eyes, body.scan_cron or None
    s.config_relationships = body.config_relationships
    for k in ("apply_denied_min_attempts", "apply_denied_max_rate_pct", "apply_max_connection_errors",
              "rollback_sqlite_workers", "rollback_preview_per_minute"):
        if (v := getattr(body, k)) is not None:
            setattr(s, k, v)
    hidden = hide_excluded(db, s)
    if hidden:
        db.flush()
        evaluation.prune_stale_proposals(db)
    extra: dict = {"hidden_resources": hidden}
    if body.iac_rules is not None:
        try:
            rules = iac.validate_rules([r.model_dump() for r in body.iac_rules])
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        if rules != s.iac_rules:
            s.iac_rules_json = json.dumps(rules)
            extra["iac"] = iac.classify_all(db, rules)
    empty_changed = False
    if body.empty_values is not None:
        values = [v for v in dict.fromkeys(v.strip()[:64] for v in body.empty_values) if v]
        empty_changed = values != s.empty_values
        s.empty_values_json = json.dumps(values)
    if body.copilot_protected_keys is not None:
        keys = [k for k in dict.fromkeys(k.strip()[:128] for k in body.copilot_protected_keys) if k]
        s.copilot_protected_keys_json = json.dumps(keys)
    db.commit()
    if empty_changed:
        extra["reevaluated"] = evaluation.reevaluate_inventory(db, dry_run=False)
    scheduler.reload_jobs(db)
    audit.record(db, user, "settings.platform.update", "settings", "platform",
                 body.model_dump() | {"hidden_resources": hidden}, client_ip(request))
    return _platform_dict(s) | extra


class AutopilotPauseIn(BaseModel):
    paused: bool


@router.post("/autopilot-pause")
def set_autopilot_pause(body: AutopilotPauseIn, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(require_permission("settings:write"))):
    """Kill switch for every autopilot agent: kept out of PUT /platform so a stale form never flips it."""
    s = get_platform_settings(db)
    previous = bool(s.autopilot_paused)
    s.autopilot_paused = body.paused
    if body.paused and not previous:
        s.autopilot_paused_by, s.autopilot_paused_at = user.email, datetime.now(timezone.utc)
    elif not body.paused:
        s.autopilot_paused_by = s.autopilot_paused_at = None
    db.commit()
    audit.record(db, user, "settings.autopilot_pause", "settings", "platform",
                 {"paused": body.paused, "previous": previous}, client_ip(request))
    return _platform_dict(s)


@router.post("/iac/preview", dependencies=[Depends(require_permission("settings:read"))])
def iac_preview(body: IacPreviewIn, db: Session = Depends(get_db)):
    try:
        rules = iac.validate_rules([r.model_dump() for r in body.rules])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return iac.classify_all(db, rules, dry_run=True)


@router.get("/public")
def public_info(db: Session = Depends(get_db)):
    """Non-sensitive branding info (shown on login)."""
    s = get_platform_settings(db)
    return {"organization_name": s.organization_name, "app_version": get_settings().app_version}


# ── AI ─────────────────────────────────────────────────────────────────────

class AIIn(BaseModel):
    enabled: bool = False
    account_id: Optional[str] = None
    region: str = Field(default="us-east-1", max_length=32)
    model_id: str = Field(default="", max_length=512)
    max_tokens: int = Field(default=2048, ge=256, le=8192)
    job_token_budget: int = Field(default=200_000, ge=1000, le=50_000_000)
    daily_token_budget: int = Field(default=2_000_000, ge=1000, le=500_000_000)


def _ai_dict(c) -> dict:
    return {"enabled": c.enabled, "account_id": c.account_id, "region": c.region, "model_id": c.model_id,
            "max_tokens": c.max_tokens, "job_token_budget": c.job_token_budget,
            "daily_token_budget": c.daily_token_budget}


@router.get("/ai", dependencies=[Depends(require_permission("settings:read"))])
def get_ai(db: Session = Depends(get_db)):
    return _ai_dict(get_ai_config(db))


@router.put("/ai")
def put_ai(body: AIIn, request: Request, db: Session = Depends(get_db),
           user: User = Depends(require_permission("settings:write"))):
    if body.account_id:
        get_or_404(db, Account, body.account_id, "Account")
    c = get_ai_config(db)
    c.enabled, c.account_id, c.region = body.enabled, body.account_id or None, body.region
    c.model_id, c.max_tokens = body.model_id or None, body.max_tokens
    c.job_token_budget, c.daily_token_budget = body.job_token_budget, body.daily_token_budget
    db.commit()
    audit.record(db, user, "settings.ai.update", "settings", "ai", body.model_dump(), client_ip(request))
    return _ai_dict(c)


@router.post("/ai/test")
def test_ai(db: Session = Depends(get_db), user: User = Depends(require_permission("settings:write"))):
    from strands import Agent

    from ..ai import llm

    started = time.perf_counter()
    try:
        model = llm.build_model(db, max_tokens=16, temperature=0.0, streaming=False)
        result = Agent(model=model, system_prompt="Reply with the single word OK.", callback_handler=None)("ping")
    except llm.AIUnavailable as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"AI test failed: {str(e)[:500]}")
    usage = llm.usage_from_result(result)
    llm.record(db, "test", usage, user.email)
    text = "".join(b.get("text", "") for b in result.message.get("content", []))
    return {"ok": True, "reply": text.strip()[:50], "latency_ms": round((time.perf_counter() - started) * 1000),
            "model_id": get_ai_config(db).model_id, "usage": usage}


@router.get("/ai/models", dependencies=[Depends(require_permission("settings:read"))])
def list_models(db: Session = Depends(get_db)):
    """Text models and inference profiles available in the configured region (read-only Bedrock control plane)."""
    from ..ai import llm

    cfg = get_ai_config(db)
    try:
        session, ssl_verify = llm._session(db, cfg)
        client = session.client("bedrock", region_name=cfg.region or "us-east-1", verify=None if ssl_verify else False)
        models = client.list_foundation_models(byOutputModality="TEXT", byInferenceType="ON_DEMAND").get("modelSummaries", [])
        profiles = client.list_inference_profiles(maxResults=100).get("inferenceProfileSummaries", [])
    except Exception as e:  # noqa: BLE001
        return {"items": [], "error": str(e)[:300]}
    items = [{"id": p["inferenceProfileId"], "name": p.get("inferenceProfileName", ""), "kind": "profile"} for p in profiles]
    items += [{"id": m["modelId"], "name": f"{m.get('providerName', '')} {m.get('modelName', '')}".strip(), "kind": "model"}
              for m in models]
    return {"items": items}


# ── Notifications ──────────────────────────────────────────────────────────

class ChannelIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    kind: Literal["slack", "teams", "webhook"] = "webhook"
    url: Optional[str] = Field(default=None, max_length=2048)
    events: list[Literal["regression", "agent_run", "apply_failed", "scan_completed", "connector_sync"]] = Field(
        default_factory=lambda: ["regression", "agent_run", "apply_failed"])
    enabled: bool = True


def _channel_dict(c: NotificationChannel) -> dict:
    return {"id": c.id, "name": c.name, "kind": c.kind, "events": c.events, "enabled": c.enabled,
            "created_at": c.created_at.isoformat() if c.created_at else None}


def _check_url(url: str) -> None:
    try:
        validate_url(url)
    except OutboundBlocked as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/notifications", dependencies=[Depends(require_permission("settings:read"))])
def list_channels(db: Session = Depends(get_db)):
    return [_channel_dict(c) for c in db.query(NotificationChannel).order_by(NotificationChannel.name)]


@router.post("/notifications", status_code=201)
def create_channel(body: ChannelIn, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_permission("settings:write"))):
    if not body.url:
        raise HTTPException(status_code=422, detail="url is required.")
    _check_url(body.url)
    c = NotificationChannel(name=body.name, kind=body.kind, url_enc=encrypt_secret(body.url),
                            events_json=json.dumps(body.events), enabled=body.enabled)
    db.add(c)
    db.commit()
    audit.record(db, user, "settings.notification.create", "channel", c.id, {"name": c.name, "kind": c.kind},
                 client_ip(request))
    return _channel_dict(c)


@router.put("/notifications/{channel_id}")
def update_channel(channel_id: str, body: ChannelIn, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_permission("settings:write"))):
    c = get_or_404(db, NotificationChannel, channel_id, "Channel")
    if body.url:
        _check_url(body.url)
        c.url_enc = encrypt_secret(body.url)
    c.name, c.kind, c.events_json, c.enabled = body.name, body.kind, json.dumps(body.events), body.enabled
    db.commit()
    audit.record(db, user, "settings.notification.update", "channel", c.id, {"name": c.name}, client_ip(request))
    return _channel_dict(c)


@router.delete("/notifications/{channel_id}")
def delete_channel(channel_id: str, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_permission("settings:write"))):
    c = get_or_404(db, NotificationChannel, channel_id, "Channel")
    db.delete(c)
    db.commit()
    audit.record(db, user, "settings.notification.delete", "channel", channel_id, {}, client_ip(request))
    return {"message": "Channel deleted."}


@router.post("/notifications/{channel_id}/test", dependencies=[Depends(require_permission("settings:write"))])
def test_channel(channel_id: str, db: Session = Depends(get_db)):
    c = get_or_404(db, NotificationChannel, channel_id, "Channel")
    try:
        notify.send_to_channel(c, "test", "Tagrail test notification", "If you can read this, the channel works.")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Delivery failed: {e}")
    return {"ok": True}


# ── Identity providers ─────────────────────────────────────────────────────

class IdentityIn(BaseModel):
    oidc_enabled: bool = False
    oidc_provider_name: Optional[str] = Field(default=None, max_length=64)
    oidc_issuer: Optional[str] = Field(default=None, max_length=512)
    oidc_client_id: Optional[str] = Field(default=None, max_length=255)
    oidc_client_secret: Optional[str] = Field(default=None, max_length=1024)
    oidc_scopes: Optional[str] = Field(default="openid email profile", max_length=255)
    oidc_redirect_uri: Optional[str] = Field(default=None, max_length=512)
    oidc_role_claim: Optional[str] = Field(default="groups", max_length=128)
    oidc_admin_group: Optional[str] = Field(default=None, max_length=255)
    oidc_operator_group: Optional[str] = Field(default=None, max_length=255)
    oidc_auditor_group: Optional[str] = Field(default=None, max_length=255)
    oidc_default_role: Optional[Literal["viewer", "auditor", "operator"]] = "viewer"
    ldap_enabled: bool = False
    ldap_url: Optional[str] = Field(default=None, max_length=512)
    ldap_bind_dn: Optional[str] = Field(default=None, max_length=512)
    ldap_bind_password: Optional[str] = Field(default=None, max_length=1024)
    ldap_base_dn: Optional[str] = Field(default=None, max_length=512)
    ldap_user_filter: Optional[str] = Field(default="(uid={username})", max_length=255)
    ldap_group_base_dn: Optional[str] = Field(default=None, max_length=512)
    ldap_admin_group: Optional[str] = Field(default=None, max_length=255)
    ldap_operator_group: Optional[str] = Field(default=None, max_length=255)
    ldap_auditor_group: Optional[str] = Field(default=None, max_length=255)


_SECRET_FIELDS = ("oidc_client_secret", "ldap_bind_password")


def _identity_dict(c: IDPConfig) -> dict:
    out = {f: getattr(c, f) for f in IdentityIn.model_fields if f not in _SECRET_FIELDS}
    out.update({f"{f}_set": bool(getattr(c, f)) for f in _SECRET_FIELDS})
    return out


def _idp(db: Session) -> IDPConfig:
    c = db.get(IDPConfig, "default")
    if c is None:
        c = IDPConfig(id="default")
        db.add(c)
        db.commit()
    return c


@router.get("/identity", dependencies=[Depends(require_permission("settings:read"))])
def get_identity(db: Session = Depends(get_db)):
    return _identity_dict(_idp(db))


@router.put("/identity")
def put_identity(body: IdentityIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("settings:write"))):
    # The IdP decides who logs in with which role: only a super admin may change it (no account takeover).
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can change the identity providers.")
    c = _idp(db)
    for f, v in body.model_dump().items():
        if f in _SECRET_FIELDS:
            if v:  # empty = keep the stored secret
                setattr(c, f, encrypt_secret(v))
        else:
            setattr(c, f, v)
    db.commit()
    audit.record(db, user, "settings.identity.update", "settings", "identity",
                 {"oidc_enabled": body.oidc_enabled, "ldap_enabled": body.ldap_enabled}, client_ip(request))
    return _identity_dict(c)
