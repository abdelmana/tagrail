"""models/idp_config.py — IDP (OIDC / LDAP) configuration stored in DB."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, String, Text

from ..database import Base


class IDPConfig(Base):
    """Single-row table holding OIDC + LDAP configuration overrides."""
    __tablename__ = "idp_config"

    id: str = Column(String(36), primary_key=True, default="default")

    # ── OIDC ──────────────────────────────────────────────────────────────
    oidc_enabled:       bool        = Column(Boolean, nullable=False, default=False)
    oidc_provider_name: str | None  = Column(String(64),  nullable=True)   # display name, e.g. "Okta"
    oidc_issuer:        str | None  = Column(String(512), nullable=True)
    oidc_client_id:     str | None  = Column(String(255), nullable=True)
    oidc_client_secret: str | None  = Column(Text,        nullable=True)   # plain or Fernet-encrypted
    oidc_scopes:        str | None  = Column(String(255), nullable=True, default="openid email profile")
    oidc_redirect_uri:  str | None  = Column(String(512), nullable=True)

    # ── OIDC Role Mapping (from Okta groups/roles claim) ──────────────────
    # Okta must add a "groups" (or custom) claim to the ID token / userinfo.
    # oidc_role_claim   : the claim name to read from userinfo  (e.g. "groups")
    # oidc_*_group      : the Okta group value that maps to each app role
    # oidc_default_role : fallback role when no group matches   (default: viewer)
    oidc_role_claim:     str | None  = Column(String(128), nullable=True, default="groups")
    oidc_admin_group:    str | None  = Column(String(255), nullable=True)
    oidc_operator_group: str | None  = Column(String(255), nullable=True)
    oidc_auditor_group:  str | None  = Column(String(255), nullable=True)
    oidc_default_role:   str | None  = Column(String(64),  nullable=True, default="viewer")

    # ── LDAP ──────────────────────────────────────────────────────────────
    ldap_enabled:        bool        = Column(Boolean, nullable=False, default=False)
    ldap_url:            str | None  = Column(String(512), nullable=True)
    ldap_bind_dn:        str | None  = Column(String(512), nullable=True)
    ldap_bind_password:  str | None  = Column(Text,        nullable=True)  # encrypted
    ldap_base_dn:        str | None  = Column(String(512), nullable=True)
    ldap_user_filter:    str | None  = Column(String(255), nullable=True, default="(uid={username})")
    ldap_group_base_dn:  str | None  = Column(String(512), nullable=True)
    ldap_admin_group:    str | None  = Column(String(255), nullable=True, default="tagrail-admins")
    ldap_operator_group: str | None  = Column(String(255), nullable=True, default="tagrail-operators")
    ldap_auditor_group:  str | None  = Column(String(255), nullable=True, default="tagrail-auditors")
