"""
routers/users.py — User management (admin-only).

GET    /api/users              → List users
POST   /api/users              → Create user
GET    /api/users/{id}         → Get user
PUT    /api/users/{id}         → Update user
DELETE /api/users/{id}         → Delete user
GET    /api/roles              → List roles with permissions
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..core.rbac import ensure_can_grant, ensure_can_manage, require_permission
from ..core.security import hash_password
from ..database import get_db
from ..models.user import Role, User
from ..schemas.auth import RoleRead, UserCreate, UserRead, UserUpdate
from ..services import audit
from ._common import client_ip

router = APIRouter(prefix="/api/users", tags=["Users"])


def _get_role(db: Session, name: str) -> Role:
    role = db.query(Role).filter(Role.name == name).first()
    if not role:
        raise HTTPException(status_code=422, detail=f"Unknown role '{name}'.")
    return role


# ── List ──────────────────────────────────────────────────────────────────

@router.get("", response_model=dict, dependencies=[Depends(require_permission("users:read"))])
def list_users(
    search: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    q = db.query(User)
    if search:
        like = f"%{search}%"
        q = q.filter((User.email.ilike(like)) | (User.username.ilike(like)) | (User.full_name.ilike(like)))
    users = q.order_by(User.created_at.desc()).all()
    return {"users": [UserRead.model_validate(u) for u in users], "total": len(users)}


# ── Create ────────────────────────────────────────────────────────────────

@router.post("", response_model=dict, status_code=201)
def create_user(
    body: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("users:write")),
):
    if db.query(User).filter(User.email == body.email).first():
        raise HTTPException(status_code=409, detail="Email already registered.")
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(status_code=409, detail="Username already taken.")

    role = _get_role(db, body.role)
    ensure_can_grant(actor, role)
    user = User(
        id=str(uuid.uuid4()),
        email=body.email,
        username=body.username,
        full_name=body.full_name,
        hashed_password=hash_password(body.password),
        auth_provider="local",
        is_active=True,
        is_superuser=role.name == "super_admin",
    )
    user.roles = [role]
    db.add(user)
    db.commit()
    db.refresh(user)
    audit.record(db, actor, "user.create", "user", user.id, {"email": user.email, "role": body.role}, client_ip(request))
    return {"user": UserRead.model_validate(user)}


# ── Get ───────────────────────────────────────────────────────────────────

@router.get("/{user_id}", response_model=dict, dependencies=[Depends(require_permission("users:read"))])
def get_user(user_id: str, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"user": UserRead.model_validate(user)}


# ── Update ────────────────────────────────────────────────────────────────

@router.put("/{user_id}", response_model=dict)
def update_user(
    user_id: str,
    body: UserUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("users:write")),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    ensure_can_manage(actor, user)
    role = None
    if body.role is not None:
        if user.id == actor.id:
            raise HTTPException(status_code=400, detail="You cannot change your own role.")
        role = _get_role(db, body.role)
        ensure_can_grant(actor, role)
    if body.email is not None and body.email != user.email and db.query(User).filter(User.email == body.email).first():
        raise HTTPException(status_code=409, detail="Email already registered.")
    if body.username is not None and body.username != user.username and             db.query(User).filter(User.username == body.username).first():
        raise HTTPException(status_code=409, detail="Username already taken.")

    if body.email     is not None: user.email     = body.email
    if body.username  is not None: user.username  = body.username
    if body.full_name is not None: user.full_name = body.full_name
    if body.is_active is not None: user.is_active = body.is_active
    if body.password  is not None:
        if len(body.password) < 8:
            raise HTTPException(status_code=422, detail="Password must be at least 8 characters.")
        user.hashed_password = hash_password(body.password)
    if role is not None:
        user.roles = [role]
        user.is_superuser = role.name == "super_admin"
    if body.password is not None or role is not None or body.is_active is False:
        user.refresh_token = None  # revoke open sessions after a credential / privilege change

    db.commit()
    db.refresh(user)
    audit.record(db, actor, "user.update", "user", user.id,
                 {"fields": [k for k, v in body.model_dump().items() if v is not None and k != "password"]},
                 client_ip(request))
    return {"user": UserRead.model_validate(user)}


# ── Delete ────────────────────────────────────────────────────────────────

@router.delete("/{user_id}")
def delete_user(
    user_id: str,
    request: Request,
    current_user: User = Depends(require_permission("users:delete")),
    db: Session = Depends(get_db),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account.")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    ensure_can_manage(current_user, user)
    email = user.email
    db.delete(user)
    db.commit()
    audit.record(db, current_user, "user.delete", "user", user_id, {"email": email}, client_ip(request))
    return {"message": "User deleted."}


# ── Roles ─────────────────────────────────────────────────────────────────

roles_router = APIRouter(prefix="/api/roles", tags=["Roles & Permissions"])


@roles_router.get("", response_model=dict, dependencies=[Depends(require_permission("users:read"))])
def list_roles(db: Session = Depends(get_db)):
    roles = db.query(Role).order_by(Role.name).all()
    return {"roles": [RoleRead.model_validate(r) for r in roles], "total": len(roles)}
