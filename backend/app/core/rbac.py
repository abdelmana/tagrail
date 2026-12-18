"""Role-based access control: permission registry, default roles, FastAPI dependency."""
from __future__ import annotations

from fastapi import Depends, HTTPException, status

from ..models.user import User
from .auth_deps import get_current_user

# (resource, action, label)
ALL_PERMISSIONS: list[tuple[str, str, str]] = [
    ("inventory", "read", "View resources, scans and compliance"),
    ("inventory", "scan", "Launch scans and CloudTrail attribution"),
    ("inventory", "waive", "Waive (exempt) resources"),
    ("taxonomy", "read", "View the tag taxonomy"),
    ("taxonomy", "write", "Edit taxonomy, rules and connectors"),
    ("remediation", "read", "View remediation proposals"),
    ("remediation", "propose", "Generate or edit proposals"),
    ("remediation", "approve", "Approve or reject proposals"),
    ("remediation", "apply", "Apply / roll back tags on AWS"),
    ("agents", "read", "View agents and runs"),
    ("agents", "write", "Configure agents"),
    ("agents", "run", "Run agents on demand"),
    ("reports", "read", "View reports"),
    ("reports", "export", "Export reports"),
    ("accounts", "read", "View AWS accounts"),
    ("accounts", "write", "Create / edit AWS accounts"),
    ("accounts", "delete", "Delete AWS accounts"),
    ("users", "read", "View users"),
    ("users", "write", "Create / edit users"),
    ("users", "delete", "Delete users"),
    ("settings", "read", "View platform settings"),
    ("settings", "write", "Edit platform, AI, identity and notification settings"),
    ("audit", "read", "View the audit trail"),
    ("assistant", "use", "Use the AI copilot"),
]

_ALL = [f"{r}:{a}" for r, a, _ in ALL_PERMISSIONS]
_READ = ["inventory:read", "taxonomy:read", "remediation:read", "agents:read", "reports:read", "accounts:read"]

ROLE_DEFAULTS: dict[str, list[str]] = {
    "super_admin": _ALL,
    "admin": [p for p in _ALL if p not in ("users:delete",)],
    "operator": _READ + [
        "inventory:scan", "inventory:waive", "taxonomy:write", "remediation:propose", "remediation:approve",
        "remediation:apply", "agents:write", "agents:run", "reports:export", "assistant:use", "settings:read",
    ],
    "auditor": _READ + ["reports:export", "audit:read", "settings:read", "assistant:use"],
    "viewer": _READ + ["assistant:use"],
}

ROLE_LABELS: dict[str, tuple[str, str]] = {
    "super_admin": ("Super admin", "Full unrestricted access"),
    "admin": ("Admin", "Manage the platform, accounts, users and settings"),
    "operator": ("Operator", "Scan, govern the taxonomy, review and apply remediations"),
    "auditor": ("Auditor", "Read-only access including audit trail and exports"),
    "viewer": ("Viewer", "Read-only access to compliance data"),
}


def require_permission(permission_key: str):
    def _check(current_user: User = Depends(get_current_user)) -> User:
        if not current_user.has_permission(permission_key):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Permission '{permission_key}' required.")
        return current_user

    return _check


def is_super_admin(user: User) -> bool:
    return bool(user.is_superuser) or any(r.name == "super_admin" for r in user.roles)


def ensure_can_grant(actor: User, role) -> None:
    """Refuse to hand out a role that is more powerful than the actor (no privilege escalation)."""
    if is_super_admin(actor):
        return
    if role.name == "super_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only a super admin can grant the super_admin role.")
    extra = {p.key for p in role.permissions} - actor.permission_keys
    if extra:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"You cannot grant permissions you do not hold: {', '.join(sorted(extra))}.")


def ensure_can_manage(actor: User, target: User) -> None:
    """Only manage (edit, reset password, delete) accounts that are not more powerful than the actor."""
    if is_super_admin(actor) or actor.id == target.id:
        return
    if is_super_admin(target):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only a super admin can manage a super admin account.")
    if target.permission_keys - actor.permission_keys:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You cannot manage an account that holds permissions you do not have.")
