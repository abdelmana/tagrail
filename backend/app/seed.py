"""Idempotent first-run seed: permissions, roles, first admin, default agent."""
from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from .config import get_settings
from .core.rbac import ALL_PERMISSIONS, ROLE_DEFAULTS, ROLE_LABELS
from .core.security import hash_password
from .models.agent import Agent
from .models.user import Permission, Role, User
from .services.settings_service import get_ai_config, get_platform_settings

log = logging.getLogger(__name__)
settings = get_settings()


def seed_database(db: Session) -> None:
    _seed_permissions(db)
    _seed_roles(db)
    _seed_admin_user(db)
    get_platform_settings(db)
    get_ai_config(db)
    if db.query(Agent).count() == 0:
        db.add(Agent(
            name="Sentinel",
            description="Daily guardian: scans every account, detects regressions and prepares fixes for review.",
            mode="propose", schedule_cron=None, use_ai=True, min_confidence=0.9, max_changes_per_run=50,
        ))
        db.commit()


def _seed_permissions(db: Session) -> None:
    for resource, action, label in ALL_PERMISSIONS:
        perm_id = f"perm-{resource}-{action}"
        perm = db.get(Permission, perm_id)
        if perm is None:
            db.add(Permission(id=perm_id, resource=resource, action=action, label=label))
        elif perm.label != label:
            perm.label = label
    db.commit()


def _seed_roles(db: Session) -> None:
    for role_name, perm_keys in ROLE_DEFAULTS.items():
        role = db.query(Role).filter(Role.name == role_name).first()
        label, description = ROLE_LABELS.get(role_name, (role_name, ""))
        if not role:
            role = Role(id=f"role-{role_name}", name=role_name, label=label, description=description, is_system=True)
            db.add(role)
            db.flush()
        role.label, role.description = label, description
        expected_ids = {f"perm-{k.replace(':', '-')}" for k in perm_keys}
        if expected_ids != {p.id for p in role.permissions}:
            role.permissions = db.query(Permission).filter(Permission.id.in_(expected_ids)).all()
    db.commit()


def _seed_admin_user(db: Session) -> None:
    if db.query(User).count() > 0:
        return
    super_role = db.query(Role).filter(Role.name == "super_admin").first()
    admin = User(
        id=str(uuid.uuid4()), email=settings.first_admin_email, username="admin", full_name="Administrator",
        hashed_password=hash_password(settings.first_admin_password), auth_provider="local",
        is_active=True, is_superuser=True,
    )
    if super_role:
        admin.roles = [super_role]
    db.add(admin)
    db.commit()
    log.warning("First admin created (%s). Change the FIRST_ADMIN_PASSWORD immediately.", settings.first_admin_email)
