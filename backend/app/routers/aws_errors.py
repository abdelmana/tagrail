"""AWS errors page: failed tag writes grouped by cause, fix snippets, retry after a fix, CSV export."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field
from sqlalchemy.orm import Session

from ..core.rbac import require_permission
from ..database import get_db
from ..models.remediation import Job
from ..models.user import User
from ..services import audit, aws_errors, campaigns, jobs
from ..services.aws_errors import ErrorFilter
from ._common import client_ip
from .remediation import _needs_approval, _start_apply

router = APIRouter(prefix="/api/remediation/errors", tags=["AWS errors"])


def _filter(cause: str = Query("", max_length=32), action: str = Query("", max_length=128),
            account_id: str = Query("", max_length=36), resource_type: str = Query("", max_length=128),
            status: str = Query("open", pattern="^(open|resolved|all)$"), days: int = Query(0, ge=0, le=3650)) -> ErrorFilter:
    return ErrorFilter(cause=cause, action=action, account_id=account_id, resource_type=resource_type, status=status,
                       days=days)


@router.get("/groups", dependencies=[Depends(require_permission("remediation:read"))])
def list_groups(group_by: str = Query("cause", pattern="^(cause|account|type)$"), f: ErrorFilter = Depends(_filter),
                db: Session = Depends(get_db)):
    return aws_errors.groups(db, f, group_by)


@router.get("", dependencies=[Depends(require_permission("remediation:read"))])
def list_errors(f: ErrorFilter = Depends(_filter), offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                db: Session = Depends(get_db)):
    return aws_errors.rows(db, f, offset, limit)


@router.get("/history/{resource_id}", dependencies=[Depends(require_permission("remediation:read"))])
def resource_history(resource_id: str, db: Session = Depends(get_db)):
    return {"items": aws_errors.history(db, resource_id)}


@router.get("/fix", dependencies=[Depends(require_permission("remediation:read"))])
def fix_snippet(f: ErrorFilter = Depends(_filter), db: Session = Depends(get_db)):
    return aws_errors.fix(db, f)


@router.get("/export.csv", dependencies=[Depends(require_permission("remediation:read"))])
def export_csv(request: Request, f: ErrorFilter = Depends(_filter), db: Session = Depends(get_db),
               user: User = Depends(require_permission("reports:export"))):
    body, count = aws_errors.to_csv(db, f)
    audit.record(db, user, "remediation.errors_export", "report", None,
                 {"rows": count, "filters": f.model_dump(exclude_defaults=True)}, client_ip(request))
    return Response(content="\ufeff" + body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="tagrail-aws-errors.csv"'})


def _selection(db: Session, f: ErrorFilter) -> dict:
    if f.cause and f.cause not in aws_errors.RETRYABLE_CAUSES:
        raise HTTPException(status_code=422, detail=f"Errors of cause {f.cause} cannot be retried.")
    return aws_errors.retry_selection(db, f)


@router.post("/retry/preview")
def retry_preview(f: ErrorFilter, db: Session = Depends(get_db), user: User = Depends(require_permission("remediation:read"))):
    sel = _selection(db, f)
    return {"will_retry": len(sel["ids"]), "total": sel["total"], "limit": aws_errors.MAX_RETRY,
            "waived": sel["waived"], "excluded": sel["excluded"], "by_account": sel["by_account"],
            "token": campaigns.selection_token(sel["ids"]), "needs_approval": _needs_approval(db, user),
            "can_apply": user.has_permission("remediation:apply")}


class RetryIn(ErrorFilter):
    expected: int = Field(ge=1, le=aws_errors.MAX_RETRY)  # will_retry shown by the preview
    token: str = Field(min_length=64, max_length=64)  # selection fingerprint of the preview


@router.post("/retry", status_code=202)
def retry(body: RetryIn, request: Request, db: Session = Depends(get_db),
          user: User = Depends(require_permission("remediation:apply"))):
    """Failed proposals reopened, then applied again — or left pending under four-eyes."""
    if db.query(Job).filter(Job.kind == "apply", Job.status == "running").count():
        raise HTTPException(status_code=409, detail="An apply is already running: wait for it to finish.")
    f = ErrorFilter(**body.model_dump(exclude={"expected", "token"}))
    sel = _selection(db, f)
    detail = {"filters": f.model_dump(exclude_defaults=True), "expected": body.expected, "count": len(sel["ids"])}
    if len(sel["ids"]) != body.expected or campaigns.selection_token(sel["ids"]) != body.token:
        audit.record(db, user, "remediation.error_retry_refused", "proposal", None, detail, client_ip(request))
        raise HTTPException(status_code=409, detail="The selection changed since the preview: preview again.")
    pending = _needs_approval(db, user)
    aws_errors.reopen(db, sel["ids"], user.email)
    audit.record(db, user, "remediation.error_retry", "proposal", None,
                 detail | {"proposal_ids": sel["ids"], "needs_approval": pending},
                 client_ip(request))  # before the job starts: no write without its audit trail
    job = None if pending else _start_apply(db, sel["ids"], user.email, auto_approve=True)
    return {"reopened": len(sel["ids"]), "needs_approval": pending,
            "job": jobs.job_to_dict(job) if job else None}
