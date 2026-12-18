"""schemas/account.py — AWS account Pydantic schemas."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ProfileType = Literal["access_key", "local_profile", "assume_role"]
SourceType  = Literal["local_profile", "access_key"]
InventorySource = Literal["tagging_api", "config"]

_REGION_RE = re.compile(r"^[a-z]{2}(-gov)?-[a-z]+-\d$")


def _check_regions(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    regions = [r.strip() for r in v.split(",") if r.strip()]
    bad = [r for r in regions if not _REGION_RE.match(r)]
    if bad:
        raise ValueError(f"Invalid region(s): {', '.join(bad)}")
    return ",".join(regions)


class AccountCreate(BaseModel):
    name:              str = Field(min_length=1, max_length=128)
    type:              ProfileType = "assume_role"
    region:            str = "us-east-1"
    is_default:        bool = False
    access_key_id:     Optional[str] = None
    secret_access_key: Optional[str] = None   # plain text from client; encrypted before storage
    profile_name:      Optional[str] = None
    role_arn:          Optional[str] = None
    source_type:       SourceType    = "local_profile"
    external_id:       Optional[str] = None
    session_name:      str           = "tagrail"
    ssl_verify:        bool          = True
    scan_regions:      str           = ""
    inventory_source:  InventorySource = "tagging_api"
    environment_hint:  Optional[str] = Field(default=None, max_length=64)
    enabled:           bool          = True
    write_enabled:     bool          = True   # false = read-only from creation (no second call)

    @field_validator("scan_regions")
    @classmethod
    def _regions(cls, v: str) -> str:
        return _check_regions(v) or ""

    @model_validator(mode="after")
    def _validate_fields(self) -> "AccountCreate":
        if self.type == "local_profile" and not self.profile_name:
            raise ValueError("profile_name is required for type 'local_profile'.")
        if self.type == "access_key" and (not self.access_key_id or not self.secret_access_key):
            raise ValueError("access_key_id and secret_access_key are required for type 'access_key'.")
        if self.type == "assume_role" and not self.role_arn:
            raise ValueError("role_arn is required for type 'assume_role'.")
        return self


class AccountUpdate(BaseModel):
    """All fields optional for PATCH-style updates."""
    name:              Optional[str]         = None
    type:              Optional[ProfileType] = None
    region:            Optional[str]         = None
    is_default:        Optional[bool]        = None
    access_key_id:     Optional[str]         = None
    secret_access_key: Optional[str]         = None
    profile_name:      Optional[str]         = None
    role_arn:          Optional[str]         = None
    source_type:       Optional[SourceType]  = None
    external_id:       Optional[str]         = None
    session_name:      Optional[str]         = None
    ssl_verify:        Optional[bool]        = None
    scan_regions:      Optional[str]         = None
    inventory_source:  Optional[InventorySource] = None
    environment_hint:  Optional[str]         = Field(default=None, max_length=64)
    enabled:           Optional[bool]        = None

    @field_validator("scan_regions")
    @classmethod
    def _regions(cls, v: Optional[str]) -> Optional[str]:
        return _check_regions(v)


def _mask(s: str | None) -> str | None:
    if not s:
        return s
    visible = min(4, len(s))
    return "*" * (len(s) - visible) + s[-visible:]


class AccountRead(BaseModel):
    id:            str
    name:          str
    type:          str
    region:        str
    is_default:    bool
    access_key_id: Optional[str] = None
    profile_name:  Optional[str] = None
    role_arn:      Optional[str] = None
    source_type:   str
    external_id:   Optional[str] = None
    session_name:  str
    ssl_verify:    bool
    aws_account_id:   Optional[str] = None
    scan_regions:     str = ""
    inventory_source: str = "tagging_api"
    environment_hint: Optional[str] = None
    enabled:          bool = True
    write_enabled:    bool = True
    last_scan_at:     Optional[datetime] = None
    created_at:    datetime
    updated_at:    datetime

    # secret_access_key intentionally excluded from read schema

    model_config = ConfigDict(from_attributes=True)
