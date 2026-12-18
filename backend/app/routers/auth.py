"""
routers/auth.py — Authentication endpoints (local, LDAP, OIDC) with refresh-token rotation.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import get_settings
from ..core.auth_deps import get_current_user
from ..core.idp import OIDCClient, check_id_token, ldap_authenticate_with_config, map_groups_to_role
from ..models.idp_config import IDPConfig
from ..core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    decrypt_secret,
    verify_password,
)
from ..database import get_db
from ..services import audit
from ._common import client_ip, rate_limited
from ..models.user import Role, User
from ..schemas.auth import (
    LDAPConfigRead,
    LdapLoginRequest,
    LoginRequest,
    OIDCCallbackRequest,
    OIDCConfigRead,
    RefreshRequest,
    TokenResponse,
    UserRead,
)

router   = APIRouter(prefix="/api/auth", tags=["Authentication"])
settings = get_settings()

# local@domain, no whitespace; the domain may be dotless (LDAP fallback "<uid>@ldap").
_FEDERATED_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}")

def _rate_limit(request: Request, username: str, limit: int | None = None) -> None:
    """Sliding-window limiter per client IP + identifier (brute-force protection)."""
    ip = request.client.host if request.client else "?"
    if rate_limited(f"login|{ip}|{username.lower()}", limit or settings.login_max_attempts_per_minute):
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again in a minute.")


def _maybe_decrypt(value: str | None) -> str | None:
    if not value:
        return value
    try:
        return decrypt_secret(value)
    except Exception:  # noqa: BLE001 — legacy plaintext value
        return value


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ── IDP config helper (DB-first, env fallback) ────────────────────────────

class _EffectiveIDPConfig:
    """Merges DB IDPConfig (priority) with env-var settings (fallback)."""

    def __init__(self, db_cfg: IDPConfig | None):
        s = settings
        # OIDC
        if db_cfg and db_cfg.oidc_issuer:
            # DB has real OIDC config — use it
            self.oidc_enabled       = db_cfg.oidc_enabled
            self.oidc_provider_name = db_cfg.oidc_provider_name or s.oidc_provider_name
            self.oidc_issuer        = db_cfg.oidc_issuer
            self.oidc_client_id     = db_cfg.oidc_client_id
            self.oidc_client_secret = _maybe_decrypt(db_cfg.oidc_client_secret)
            self.oidc_scopes        = db_cfg.oidc_scopes or s.oidc_scopes
            self.oidc_redirect_uri  = db_cfg.oidc_redirect_uri or s.oidc_redirect_uri
        else:
            # Fallback to env vars
            self.oidc_enabled       = s.oidc_enabled
            self.oidc_provider_name = s.oidc_provider_name
            self.oidc_issuer        = s.oidc_issuer
            self.oidc_client_id     = s.oidc_client_id
            self.oidc_client_secret = s.oidc_client_secret
            self.oidc_scopes        = s.oidc_scopes
            self.oidc_redirect_uri  = s.oidc_redirect_uri

        # OIDC role mapping
        if db_cfg:
            self.oidc_role_claim     = db_cfg.oidc_role_claim or "groups"
            self.oidc_admin_group    = db_cfg.oidc_admin_group
            self.oidc_operator_group = db_cfg.oidc_operator_group
            self.oidc_auditor_group  = db_cfg.oidc_auditor_group
            # Values stored before input validation existed must not grant more than operator.
            role = db_cfg.oidc_default_role
            self.oidc_default_role   = role if role in ("viewer", "auditor", "operator") else "viewer"
        else:
            self.oidc_role_claim     = "groups"
            self.oidc_admin_group    = None
            self.oidc_operator_group = None
            self.oidc_auditor_group  = None
            self.oidc_default_role   = "viewer"

        # LDAP
        if db_cfg and db_cfg.ldap_url:
            self.ldap_enabled        = db_cfg.ldap_enabled
            self.ldap_url            = db_cfg.ldap_url
            self.ldap_bind_dn        = db_cfg.ldap_bind_dn
            self.ldap_bind_password  = _maybe_decrypt(db_cfg.ldap_bind_password)
            self.ldap_base_dn        = db_cfg.ldap_base_dn
            self.ldap_user_filter    = db_cfg.ldap_user_filter or s.ldap_user_filter
            self.ldap_group_base_dn  = db_cfg.ldap_group_base_dn
            self.ldap_admin_group    = db_cfg.ldap_admin_group or s.ldap_admin_group
            self.ldap_operator_group = db_cfg.ldap_operator_group or s.ldap_operator_group
            self.ldap_auditor_group  = db_cfg.ldap_auditor_group or s.ldap_auditor_group
        else:
            self.ldap_enabled        = s.ldap_enabled
            self.ldap_url            = s.ldap_url
            self.ldap_bind_dn        = s.ldap_bind_dn
            self.ldap_bind_password  = s.ldap_bind_password
            self.ldap_base_dn        = s.ldap_base_dn
            self.ldap_user_filter    = getattr(s, "ldap_user_filter", "(uid={username})")
            self.ldap_group_base_dn  = getattr(s, "ldap_group_base_dn", None)
            self.ldap_admin_group    = s.ldap_admin_group
            self.ldap_operator_group = s.ldap_operator_group
            self.ldap_auditor_group  = s.ldap_auditor_group


def _load_effective_idp(db: Session) -> _EffectiveIDPConfig:
    db_cfg = db.query(IDPConfig).filter(IDPConfig.id == "default").first()
    return _EffectiveIDPConfig(db_cfg)


MAX_SESSIONS = 5


def _federated_user(db: Session, request: Request, *, provider: str, issuer: str, sub: str, email: str,
                    username: str, full_name: str, role_name: str, idp_label: str) -> User:
    """
    Find or provision the user bound to the federated identity (provider, issuer, sub).
    Never merges with an existing account by e-mail (local accounts included), and recomputes the role
    from the IdP on every login: an IdP never grants super_admin.
    """
    user = (db.query(User)
            .filter(User.auth_provider == provider, User.idp_issuer == issuer, User.idp_sub == sub).first())
    if user is None:
        # Rows linked before (issuer, sub) existed: OIDC by sub, LDAP by e-mail; bound on their next login.
        legacy = db.query(User).filter(User.auth_provider == provider, User.idp_issuer.is_(None))
        if provider == "oidc":
            legacy = legacy.filter(User.idp_sub == sub)
        else:
            legacy = legacy.filter(User.idp_sub.is_(None), func.lower(User.email) == email.lower())
        user = legacy.first()
    is_new = user is None
    if is_new:
        # Bare names such as "tagrail" (the system actor of automatic waivers) must never be minted by an IdP.
        if not (isinstance(email, str) and _FEDERATED_EMAIL.fullmatch(email)):
            audit.record(db, f"{provider}:{sub}"[:255], "auth.federated_rejected", "user", None,
                         {"provider": provider, "issuer": issuer, "sub": sub, "email": str(email)[:255]},
                         client_ip(request))
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="The identity provider returned an invalid e-mail address.")
        if db.query(User).filter(func.lower(User.email) == email.lower()).first():
            audit.record(db, email, "auth.federated_conflict", "user", None,
                         {"provider": provider, "issuer": issuer, "sub": sub}, client_ip(request))
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="An account with this e-mail already exists and is not linked to this "
                                       "identity provider. Ask an administrator.")
        if db.query(User).filter(User.username == username).first():
            username = f"{username}-{uuid.uuid4().hex[:6]}"
        user = User(id=str(uuid.uuid4()), email=email, username=username, full_name=full_name or username,
                    auth_provider=provider, idp_provider=idp_label, is_active=True)
        db.add(user)
    elif not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account disabled.")

    before = sorted(r.name for r in user.roles)
    was_superuser = bool(user.is_superuser)
    user.idp_issuer, user.idp_sub = issuer, sub
    role = db.query(Role).filter(Role.name == role_name).first()
    user.roles = [role] if role and role.name != "super_admin" else []
    user.is_superuser = False
    db.commit()
    db.refresh(user)
    after = sorted(r.name for r in user.roles)
    if is_new:
        audit.record(db, user, "user.provision", "user", user.id, {"provider": provider, "roles": after},
                     client_ip(request))
    elif before != after or was_superuser:
        audit.record(db, user, "user.role_sync", "user", user.id,
                     {"provider": provider, "before": before, "after": after, "was_superuser": was_superuser},
                     client_ip(request))
    return user


def _session_hashes(user: User) -> list[str]:
    raw = user.refresh_token
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return [h for h in data if isinstance(h, str)] if isinstance(data, list) else [raw]
    except ValueError:
        return [raw]  # legacy single-hash value


def _make_token_response(user: User, db: Session, replaces: str | None = None) -> TokenResponse:
    """Issue tokens; keep the refresh-token hashes of the user's most recent sessions (rotation + revocation)."""
    role_names = [r.name for r in user.roles]
    access     = create_access_token(user.id, user.email, role_names)
    refresh    = create_refresh_token(user.id)
    hashes = [h for h in _session_hashes(user) if h != replaces] + [_hash_token(refresh)]
    user.refresh_token = json.dumps(hashes[-MAX_SESSIONS:])
    db.commit()
    db.refresh(user)
    return TokenResponse(
        access_token=access,
        refresh_token=refresh,
        expires_in=settings.access_token_expire_minutes * 60,
        user=UserRead.model_validate(user),
    )


def _update_last_login(user: User, db: Session) -> None:
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()


# ── Local login ───────────────────────────────────────────────────────────

@router.post("/login", response_model=TokenResponse, summary="Local username/password login")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """
    Authenticate with email or username + password.
    Returns an access token (short-lived) and refresh token (long-lived).
    """
    _rate_limit(request, body.username)
    # Support email or username as identifier
    local = db.query(User).filter(User.auth_provider == "local")
    user = (
        local.filter(User.email == body.username).first()
        or local.filter(User.username == body.username).first()
    )
    if not user or user.auth_provider != "local" or not user.hashed_password:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials.",
        )
    if not verify_password(body.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials.",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account disabled.")

    _update_last_login(user, db)
    return _make_token_response(user, db)


# ── LDAP login ────────────────────────────────────────────────────────────────────

@router.post("/login/ldap", response_model=TokenResponse, summary="LDAP / Active Directory login")
def login_ldap(body: LdapLoginRequest, request: Request, db: Session = Depends(get_db)):
    """Authenticate against LDAP/AD. Auto-provisions the user on first login."""
    _rate_limit(request, body.username)
    idp = _load_effective_idp(db)
    if not idp.ldap_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="LDAP is not enabled.")

    ldap_user = ldap_authenticate_with_config(
        username=body.username,
        password=body.password,
        ldap_url=idp.ldap_url or "",
        bind_dn=idp.ldap_bind_dn,
        bind_password=idp.ldap_bind_password,
        base_dn=idp.ldap_base_dn or "",
        user_filter=idp.ldap_user_filter or "(uid={username})",
        admin_group=idp.ldap_admin_group or settings.ldap_admin_group,
        operator_group=idp.ldap_operator_group or settings.ldap_operator_group,
        auditor_group=idp.ldap_auditor_group or settings.ldap_auditor_group,
    )
    if not ldap_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="LDAP authentication failed.")

    user = _federated_user(
        db, request, provider="ldap", issuer=idp.ldap_url or "", sub=ldap_user["dn"], email=ldap_user["email"],
        username=ldap_user["username"], full_name=ldap_user.get("full_name", ""),
        role_name=ldap_user.get("role", "viewer"), idp_label="ldap",
    )
    _update_last_login(user, db)
    return _make_token_response(user, db)


# ── Token refresh ─────────────────────────────────────────────────────────

@router.post("/refresh", response_model=TokenResponse, summary="Refresh access token")
def refresh_token(body: RefreshRequest, db: Session = Depends(get_db)):
    """Exchange a valid refresh token for a new access token."""
    from jose import JWTError

    try:
        payload = decode_token(body.refresh_token)
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token.")

    if payload.get("token_type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong token type.")

    user = db.query(User).filter(User.id == payload["sub"]).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive.")
    presented = _hash_token(body.refresh_token)
    if not any(secrets.compare_digest(h, presented) for h in _session_hashes(user)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token revoked.")

    return _make_token_response(user, db, replaces=presented)


# ── Logout ──────────────────────────────────────────────────────────────────────────────

@router.post("/logout", summary="Logout (revokes this session, or all sessions if no refresh token is given)")
def logout(
    body: Optional[RefreshRequest] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if body and body.refresh_token:
        presented = _hash_token(body.refresh_token)
        current_user.refresh_token = json.dumps([h for h in _session_hashes(current_user) if h != presented])
    else:
        current_user.refresh_token = None
    db.commit()
    return {"message": "Logged out successfully."}


# ── Current user ─────────────────────────────────────────────────────────

@router.get("/me", response_model=UserRead, summary="Get current user profile")
def me(current_user: User = Depends(get_current_user)):
    return current_user


# ── OIDC: config (public) ─────────────────────────────────────────────────

@router.get("/oidc/config", response_model=OIDCConfigRead, summary="OIDC provider configuration")
def oidc_config(db: Session = Depends(get_db)):
    """Return OIDC configuration for the frontend (DB-first, env fallback, no secrets exposed)."""
    idp = _load_effective_idp(db)
    return OIDCConfigRead(
        enabled=idp.oidc_enabled,
        provider_name=idp.oidc_provider_name,
        issuer=idp.oidc_issuer,
        client_id=idp.oidc_client_id,
        scopes=idp.oidc_scopes,
        redirect_uri=idp.oidc_redirect_uri,
    )


# ── OIDC: authorization URL ───────────────────────────────────────────────

_OIDC_STATE_TTL = 600
_OIDC_STATES: dict[str, dict] = {}
_OIDC_STATES_LOCK = threading.Lock()


def _oidc_client(idp: _EffectiveIDPConfig) -> OIDCClient:
    return OIDCClient(
        issuer=idp.oidc_issuer,
        client_id=idp.oidc_client_id,
        client_secret=idp.oidc_client_secret,
        scopes=idp.oidc_scopes,
        redirect_uri=idp.oidc_redirect_uri,
    )


def _store_oidc_state(state: str, data: dict) -> None:
    now = time.monotonic()
    with _OIDC_STATES_LOCK:
        for k in [k for k, v in _OIDC_STATES.items() if v["expires"] < now]:
            del _OIDC_STATES[k]
        if len(_OIDC_STATES) >= 1000:  # bound memory against authorize floods
            del _OIDC_STATES[next(iter(_OIDC_STATES))]
        _OIDC_STATES[state] = data | {"expires": now + _OIDC_STATE_TTL}


def _pop_oidc_state(state: str) -> dict | None:
    with _OIDC_STATES_LOCK:
        data = _OIDC_STATES.pop(state, None)
    return data if data and data["expires"] >= time.monotonic() else None


@router.get("/oidc/authorize", summary="Get OIDC authorization URL")
async def oidc_authorize(request: Request, db: Session = Depends(get_db)):
    """Generate the authorization URL to redirect the user to the IdP (state + nonce + PKCE, kept server-side)."""
    _rate_limit(request, "oidc-authorize", limit=30)  # shared per IP (corporate NAT): looser than logins
    idp = _load_effective_idp(db)
    if not idp.oidc_enabled:
        raise HTTPException(status_code=400, detail="OIDC is not enabled.")
    state, nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    url = await _oidc_client(idp).authorization_url(state, nonce, verifier)
    _store_oidc_state(state, {"nonce": nonce, "verifier": verifier, "issuer": idp.oidc_issuer})
    return {"authorization_url": url, "state": state}


# ── OIDC: callback ────────────────────────────────────────────────────────

def _is_true(value) -> bool:
    return value is True or (isinstance(value, str) and value.lower() == "true")


@router.post("/oidc/callback", response_model=TokenResponse, summary="Handle OIDC callback")
async def oidc_callback(body: OIDCCallbackRequest, request: Request, db: Session = Depends(get_db)):
    """
    Exchange the OIDC authorization code for a local JWT.
    The user is bound to (issuer, sub); the role is recomputed from the groups claim on every login.
    """
    idp = _load_effective_idp(db)
    if not idp.oidc_enabled:
        raise HTTPException(status_code=400, detail="OIDC is not enabled.")
    pending = _pop_oidc_state(body.state)
    if not pending or pending["issuer"] != idp.oidc_issuer:
        raise HTTPException(status_code=400, detail="OIDC: invalid or expired state.")

    client = _oidc_client(idp)
    try:
        tokens = await client.exchange_code(body.code, pending["verifier"])
        claims = check_id_token(tokens.get("id_token"), idp.oidc_issuer or "", idp.oidc_client_id or "",
                                pending["nonce"])
        userinfo = await client.get_userinfo(tokens.get("access_token", ""))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"OIDC exchange failed: {e}")

    sub   = userinfo.get("sub")
    email = userinfo.get("email")
    if not sub or not email or not isinstance(email, str):
        raise HTTPException(status_code=400, detail="OIDC: missing sub or email claim.")
    if sub != claims.get("sub"):
        raise HTTPException(status_code=400, detail="OIDC: userinfo sub does not match the id_token.")
    if not _is_true(userinfo.get("email_verified", claims.get("email_verified"))):
        raise HTTPException(status_code=403, detail="OIDC: the identity provider did not verify this e-mail.")

    # Okta's "groups claim filter" (org authorization server) puts the groups in the id_token only, not in userinfo.
    role_claim = idp.oidc_role_claim or "groups"
    claim_value = userinfo[role_claim] if role_claim in userinfo else claims.get(role_claim, [])
    groups = [claim_value] if isinstance(claim_value, str) else [str(g) for g in claim_value or []]
    role_name = map_groups_to_role(groups, idp.oidc_admin_group, idp.oidc_operator_group,
                                   idp.oidc_auditor_group, idp.oidc_default_role or "viewer")

    user = _federated_user(
        db, request, provider="oidc", issuer=(idp.oidc_issuer or "").rstrip("/"), sub=str(sub), email=email,
        username=email.split("@")[0], full_name=userinfo.get("name", email), role_name=role_name,
        idp_label=idp.oidc_provider_name.lower() if idp.oidc_provider_name else "oidc",
    )
    _update_last_login(user, db)
    return _make_token_response(user, db)


# ── LDAP config (public, no secrets) ─────────────────────────────────────

@router.get("/ldap/config", response_model=LDAPConfigRead, summary="LDAP configuration")
def ldap_config(db: Session = Depends(get_db)):
    idp = _load_effective_idp(db)
    return LDAPConfigRead(
        enabled=idp.ldap_enabled,
        url=idp.ldap_url,
        base_dn=idp.ldap_base_dn,
        admin_group=idp.ldap_admin_group,
        operator_group=idp.ldap_operator_group,
        auditor_group=idp.ldap_auditor_group,
    )


# ── Providers list ────────────────────────────────────────────────────────

@router.get("/providers", summary="List configured authentication providers")
def list_providers(db: Session = Depends(get_db)):
    """Return which auth providers are enabled (DB-first, env fallback)."""
    idp = _load_effective_idp(db)
    providers = [{"id": "local", "name": "Username / Password", "enabled": True}]
    if idp.oidc_enabled:
        providers.append({"id": "oidc", "name": idp.oidc_provider_name, "enabled": True})
    if idp.ldap_enabled:
        providers.append({"id": "ldap", "name": "LDAP / Active Directory", "enabled": True})
    return {"providers": providers}
