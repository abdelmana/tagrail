"""
models/user.py — User, Role, Permission tables.

Role hierarchy (highest → lowest privilege):
  super_admin → admin → operator → auditor → viewer
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Enum, ForeignKey,
    String, Table, Text, UniqueConstraint,
)
from sqlalchemy.orm import relationship

from ..database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── Role enum ─────────────────────────────────────────────────────────────

class RoleEnum(str, enum.Enum):
    super_admin = "super_admin"
    admin       = "admin"
    operator    = "operator"
    auditor     = "auditor"
    viewer      = "viewer"


# ── Association table: role ↔ permission ──────────────────────────────────

RolePermission = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id",       String(36), ForeignKey("roles.id",       ondelete="CASCADE"), primary_key=True),
    Column("permission_id", String(36), ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)

# ── Association table: user ↔ role ────────────────────────────────────────

UserRole = Table(
    "user_roles",
    Base.metadata,
    Column("user_id", String(36), ForeignKey("users.id",  ondelete="CASCADE"), primary_key=True),
    Column("role_id", String(36), ForeignKey("roles.id",  ondelete="CASCADE"), primary_key=True),
)


# ── Permission ────────────────────────────────────────────────────────────

class Permission(Base):
    """
    Fine-grained permission: resource:action.

    Examples:
      policies:read   policies:write   policies:run   policies:delete
      accounts:read   accounts:write   accounts:delete
      users:read      users:write      users:delete
      gitops:read     gitops:write
      schedules:read  schedules:write
      history:read    settings:write
    """
    __tablename__ = "permissions"

    id:       str = Column(String(36),  primary_key=True)
    resource: str = Column(String(64),  nullable=False)   # e.g. "policies"
    action:   str = Column(String(32),  nullable=False)   # e.g. "run"
    label:    str = Column(String(128), nullable=False, default="")

    roles = relationship("Role", secondary=RolePermission, back_populates="permissions", uselist=True)

    __table_args__ = (UniqueConstraint("resource", "action", name="uq_perm_resource_action"),)

    @property
    def key(self) -> str:
        return f"{self.resource}:{self.action}"


# ── Role ──────────────────────────────────────────────────────────────────

class Role(Base):
    """Named role that bundles permissions."""
    __tablename__ = "roles"

    id:          str      = Column(String(36),  primary_key=True)
    name:        str      = Column(String(64),  nullable=False, unique=True)
    label:       str      = Column(String(128), nullable=False, default="")
    description: str      = Column(Text,        nullable=False, default="")
    is_system:   bool     = Column(Boolean,     nullable=False, default=False)  # cannot be deleted
    created_at:  datetime = Column(DateTime(timezone=True), nullable=False, default=_now)

    permissions = relationship("Permission", secondary=RolePermission, back_populates="roles", uselist=True)
    users       = relationship("User", secondary=UserRole, back_populates="roles", uselist=True)


# ── User ──────────────────────────────────────────────────────────────────

class User(Base):
    """Application user. Supports local auth AND external IdP (OIDC/LDAP)."""
    __tablename__ = "users"

    id:              str           = Column(String(36),   primary_key=True)
    email:           str           = Column(String(255),  nullable=False, unique=True, index=True)
    username:        str           = Column(String(128),  nullable=False, unique=True, index=True)
    full_name:       str           = Column(String(255),  nullable=False, default="")
    hashed_password: str | None   = Column(String(255),  nullable=True)   # None for IdP-only users
    is_active:       bool          = Column(Boolean,      nullable=False, default=True)
    is_superuser:    bool          = Column(Boolean,      nullable=False, default=False)

    # ── IdP metadata ──────────────────────────────────────────────────────
    # "local" | "oidc" | "ldap"
    auth_provider:   str           = Column(String(32),   nullable=False, default="local")
    idp_sub:         str | None   = Column(String(255),  nullable=True, index=True)  # OIDC subject claim / LDAP DN
    idp_provider:    str | None   = Column(String(64),   nullable=True)  # "okta", "azure", "google"…
    # Federated identity = (idp_issuer, idp_sub): OIDC issuer + sub, or LDAP URL + user DN.
    idp_issuer:      str | None   = Column(String(512),  nullable=True)

    # ── Tokens ────────────────────────────────────────────────────────────
    refresh_token:   str | None   = Column(Text,          nullable=True)

    # ── Audit ─────────────────────────────────────────────────────────────
    created_at:      datetime      = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at:      datetime      = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)
    last_login_at:   datetime | None = Column(DateTime(timezone=True), nullable=True)

    roles = relationship("Role", secondary=UserRole, back_populates="users", uselist=True)

    @property
    def permission_keys(self) -> set[str]:
        """All permission keys this user has via their roles."""
        keys: set[str] = set()
        for role in self.roles:
            for perm in role.permissions:
                keys.add(perm.key)
        return keys

    def has_permission(self, key: str) -> bool:
        if self.is_superuser:
            return True
        return key in self.permission_keys
