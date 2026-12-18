"""schemas/auth.py — Auth & user Pydantic schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr, field_validator


class LoginRequest(BaseModel):
    """Local username/password login."""
    username: str     # email OR username
    password: str


class LdapLoginRequest(BaseModel):
    """LDAP username/password login (separate endpoint)."""
    username: str
    password: str


class TokenResponse(BaseModel):
    """Returned after successful authentication."""
    access_token:  str
    refresh_token: str
    token_type:    str = "bearer"
    expires_in:    int           # seconds
    user:          UserRead


class RefreshRequest(BaseModel):
    refresh_token: str


class PermissionRead(BaseModel):
    id:       str
    resource: str
    action:   str
    label:    str
    key:      str

    model_config = ConfigDict(from_attributes=True)


class RoleRead(BaseModel):
    id:          str
    name:        str
    label:       str
    description: str
    is_system:   bool
    permissions: list[PermissionRead] = []

    model_config = ConfigDict(from_attributes=True)


class UserCreate(BaseModel):
    email:    EmailStr
    username: str
    password: str
    full_name: str = ""
    role:      str = "viewer"     # role name to assign

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters.")
        return v


class UserUpdate(BaseModel):
    email:     Optional[EmailStr] = None
    username:  Optional[str]      = None
    password:  Optional[str]      = None
    full_name: Optional[str]      = None
    is_active: Optional[bool]     = None
    role:      Optional[str]      = None   # replaces all roles


class UserRead(BaseModel):
    id:            str
    email:         str
    username:      str
    full_name:     str
    is_active:     bool
    is_superuser:  bool
    auth_provider: str
    idp_provider:  Optional[str] = None
    roles:         list[RoleRead] = []
    created_at:    datetime
    last_login_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class OIDCCallbackRequest(BaseModel):
    """Payload from the frontend after OIDC redirect."""
    code:  str
    state: str


class OIDCConfigRead(BaseModel):
    """OIDC provider info returned to the frontend (no secrets)."""
    enabled:       bool
    provider_name: str
    issuer:        Optional[str] = None
    client_id:     Optional[str] = None
    scopes:        str
    redirect_uri:  str


class LDAPConfigRead(BaseModel):
    enabled:          bool
    url:              Optional[str] = None
    base_dn:          Optional[str] = None
    admin_group:      str
    operator_group:   str
    auditor_group:    str
