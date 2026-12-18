"""AWS accounts in scan scope (credentials encrypted at rest)."""
from __future__ import annotations

import uuid

from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.rbac import require_permission
from ..core.security import encrypt_secret
from ..database import get_db
from ..models.account import Account
from ..models.user import User
from ..schemas.account import AccountCreate, AccountRead, AccountUpdate
from ..services import audit
from ..services.aws_service import invalidate_session_cache, test_connection
from ._common import client_ip, get_or_404

router = APIRouter(prefix="/api/accounts", tags=["AWS Accounts"])

_UPDATABLE = ("name", "type", "region", "is_default", "access_key_id", "profile_name", "role_arn", "source_type",
              "external_id", "session_name", "ssl_verify", "scan_regions", "inventory_source", "environment_hint",
              "enabled")


def _to_read(acc: Account) -> AccountRead:
    return AccountRead.model_validate(acc)


@router.get("", dependencies=[Depends(require_permission("accounts:read"))])
def list_accounts(db: Session = Depends(get_db)):
    accounts = db.query(Account).order_by(Account.name).all()
    return {"accounts": [_to_read(a) for a in accounts], "total": len(accounts)}


@router.post("", status_code=201)
def create_account(
    body: AccountCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("accounts:write")),
):
    if db.query(Account).filter(Account.name == body.name).first():
        raise HTTPException(status_code=409, detail="An account with this name already exists.")
    if body.is_default:
        db.query(Account).update({"is_default": False})

    acc = Account(
        id=str(uuid.uuid4()),
        name=body.name,
        type=body.type,
        region=body.region,
        is_default=body.is_default or (db.query(Account).count() == 0),
        access_key_id=body.access_key_id,
        secret_access_key_enc=encrypt_secret(body.secret_access_key) if body.secret_access_key else None,
        profile_name=body.profile_name,
        role_arn=body.role_arn,
        source_type=body.source_type,
        external_id=body.external_id,
        session_name=body.session_name,
        ssl_verify=body.ssl_verify,
        scan_regions=body.scan_regions,
        inventory_source=body.inventory_source,
        environment_hint=body.environment_hint,
        enabled=body.enabled,
        write_enabled=body.write_enabled,
        created_by=user.id,
    )
    db.add(acc)
    db.commit()
    db.refresh(acc)
    audit.record(db, user, "account.create", "account", acc.id,
                 {"name": acc.name, "type": acc.type, "write_enabled": acc.write_enabled}, client_ip(request))
    return {"account": _to_read(acc)}


@router.put("/{account_id}")
def update_account(
    account_id: str,
    body: AccountUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("accounts:write")),
):
    acc = get_or_404(db, Account, account_id, "Account")
    if body.is_default:
        db.query(Account).update({"is_default": False})

    changed = []
    for field in _UPDATABLE:
        val = getattr(body, field)
        if val is not None and getattr(acc, field) != val:
            setattr(acc, field, val)
            changed.append(field)

    # Masked placeholders ("****abcd") mean "unchanged".
    if body.secret_access_key and not body.secret_access_key.startswith("*"):
        acc.secret_access_key_enc = encrypt_secret(body.secret_access_key)
        changed.append("secret_access_key")

    db.commit()
    db.refresh(acc)
    invalidate_session_cache(account_id)
    audit.record(db, user, "account.update", "account", acc.id, {"fields": changed}, client_ip(request))
    return {"account": _to_read(acc)}


@router.delete("/{account_id}")
def delete_account(
    account_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("accounts:delete")),
):
    acc = get_or_404(db, Account, account_id, "Account")
    name = acc.name
    db.delete(acc)
    db.commit()
    invalidate_session_cache(account_id)
    audit.record(db, user, "account.delete", "account", account_id, {"name": name}, client_ip(request))
    return {"message": "Account deleted."}


@router.post("/{account_id}/test", dependencies=[Depends(require_permission("accounts:read"))])
def test_account(account_id: str, db: Session = Depends(get_db)):
    acc = get_or_404(db, Account, account_id, "Account")
    try:
        identity = test_connection(acc)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except NoCredentialsError:
        msg = "Invalid or missing credentials."
        if acc.type == "assume_role" and acc.source_type != "access_key":
            msg = ("No source credentials found for AssumeRole. Attach an instance profile / IRSA role "
                   "allowed to sts:AssumeRole on " + (acc.role_arn or "<role_arn>"))
        raise HTTPException(status_code=401, detail=msg)
    except ClientError as e:
        raise HTTPException(status_code=401, detail=f"AWS error: {e.response['Error']['Message']}")
    except BotoCoreError as e:
        raise HTTPException(status_code=502, detail=f"AWS connection error: {e}")
    if not acc.aws_account_id:
        acc.aws_account_id = identity["account_id"]
        db.commit()
    return {"success": True, **identity}


class WriteAccess(BaseModel):
    write_enabled: bool


@router.post("/{account_id}/write-access")
def set_write_access(
    account_id: str,
    body: WriteAccess,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("accounts:write")),
):
    """Read-only accounts are scanned but Tagrail never writes tags on them (tagger, apply_many, rollback)."""
    acc = get_or_404(db, Account, account_id, "Account")
    if acc.write_enabled != body.write_enabled:
        acc.write_enabled = body.write_enabled
        db.commit()
        db.refresh(acc)
        audit.record(db, user, "account.write_access", "account", acc.id,
                     {"name": acc.name, "write_enabled": acc.write_enabled}, client_ip(request))
    return {"account": _to_read(acc)}


@router.post("/{account_id}/default", dependencies=[Depends(require_permission("accounts:write"))])
def set_default(account_id: str, db: Session = Depends(get_db)):
    get_or_404(db, Account, account_id, "Account")
    db.query(Account).update({"is_default": False})
    db.query(Account).filter(Account.id == account_id).update({"is_default": True})
    db.commit()
    return {"message": "Default account updated."}
