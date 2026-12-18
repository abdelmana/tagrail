"""Reports: command-center overview, trends, regressions (who/when/how), attribution, audit trail."""
from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import threading

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..core.rbac import require_permission
from ..database import get_db
from ..models.audit import AuditEvent
from ..models.user import User
from ..services import (audit, out_of_scope, regression_lifecycle, regression_report, regression_revert, report_service,
                        xlsx_report)
from ..services.report_service import iso
from ._common import client_ip, rate_limited
from .inventory import filter_resources

XLSX_PER_MINUTE = 2
_XLSX_SLOTS = threading.BoundedSemaphore(2)  # concurrent exports, all users together
XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter(prefix="/api/reports", tags=["Reports"])
audit_router = APIRouter(prefix="/api/audit", tags=["Audit"])


@router.get("/overview", dependencies=[Depends(require_permission("reports:read"))])
def overview(account_id: str = Query("", max_length=64), resource_type: str = Query("", max_length=256),
             db: Session = Depends(get_db)):
    return report_service.overview(db, account_id or None, resource_type or None)


@router.get("/out-of-scope", dependencies=[Depends(require_permission("reports:read"))])
def out_of_scope_report(account_id: str = Query("", max_length=64), db: Session = Depends(get_db)):
    """Resource types excluded by configuration (with why and how many the last scans skipped) and exemptions."""
    return out_of_scope.out_of_scope(db, account_id)


@router.get("/trends", dependencies=[Depends(require_permission("reports:read"))])
def trends(days: int = Query(30, ge=1, le=365), account_id: str = Query("", max_length=64),
           resource_type: str = Query("", max_length=256), db: Session = Depends(get_db)):
    return report_service.trends(db, days, account_id or None, resource_type or None)


@router.get("/trends/accounts", dependencies=[Depends(require_permission("reports:read"))])
def account_trends(days: int = Query(30, ge=1, le=365), resource_type: str = Query("", max_length=256),
                   db: Session = Depends(get_db)):
    """One series per account (rate, score, IaC share) and its Δ over 7 days, in a single call."""
    return report_service.account_trends(db, days, resource_type or None)


@router.get("/breakdown", dependencies=[Depends(require_permission("reports:read"))])
def breakdown(by: str = Query("type", pattern="^(type|service|account|tag|iac)$"),
              date: str = Query("", max_length=10), account_id: str = Query("", max_length=64),
              resource_type: str = Query("", max_length=256), violated_key: str = Query("", max_length=128),
              db: Session = Depends(get_db)):
    """Drill-down: live inventory, or the last scan of `date` (YYYY-MM-DD) when given."""
    return report_service.breakdown(db, by, account_id or None, resource_type or None, violated_key or None, date or None)


def _csv_list(raw: str, allowed: tuple[str, ...]) -> list[str]:
    return [x for x in raw.split(",") if x in allowed]


@router.get("/regressions", dependencies=[Depends(require_permission("reports:read"))])
def regressions(days: int = Query(30, ge=1, le=365), actor: str = Query("", max_length=512),
                account_id: str = Query("", max_length=64), resource_type: str = Query("", max_length=256),
                status: str = Query("", pattern="^(|open|closed|all)$"), cause: str = Query("", max_length=100),
                closer: str = Query("", max_length=200), scan_id: str = Query("", max_length=36),
                limit: int = Query(200, ge=1, le=1000), db: Session = Depends(get_db)):
    """Without `status`: the regressions opened in the window (activity feed). With it: the lifecycle view, where open
    regressions are always listed and closed ones when closed in the window."""
    if status:
        rows = regression_report.rows(db, days=days, status=status, causes=_csv_list(cause, regression_lifecycle.CAUSES),
                                      closers=_csv_list(closer, regression_report.CLOSERS), scan_id=scan_id or None,
                                      actor=actor or None, account_id=account_id or None,
                                      resource_type=resource_type or None, limit=limit)
    else:
        rows = report_service.regressions(db, days=days, limit=limit, actor=actor or None,
                                          account_id=account_id or None, resource_type=resource_type or None)
    status_by_id = regression_revert.list_status(db, [r["id"] for r in rows])
    for r in rows:  # restorable or not (and why), outcome of the latest restore
        r.update(status_by_id.get(r["id"]) or {"revertable": False, "revert_status": "deleted", "restore": None})
    return rows


@router.get("/regressions/summary", dependencies=[Depends(require_permission("reports:read"))])
def regressions_summary(days: int = Query(30, ge=1, le=365), account_id: str = Query("", max_length=64),
                        resource_type: str = Query("", max_length=256), db: Session = Depends(get_db)):
    return regression_report.summary(db, days, account_id or None, resource_type or None)


@router.get("/attribution", dependencies=[Depends(require_permission("reports:read"))])
def attribution(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db)):
    return report_service.attribution_board(db, days)


REGRESSION_CSV_HEADER = ["opened_at", "status", "days", "account", "arn", "type", "region", "actor", "actor_source", "tool",
                         "reason", "removed_keys", "changed_keys", "new_violations", "closed_at", "cause", "closer",
                         "closed_by", "closed_tool", "partial", "waived", "reopened", "recurrent"]


@router.get("/regressions.csv")
def regressions_csv(request: Request, days: int = Query(30, ge=1, le=365), status: str = Query("all", pattern="^(open|closed|all)$"),
                    cause: str = Query("", max_length=100), closer: str = Query("", max_length=200),
                    actor: str = Query("", max_length=512), account_id: str = Query("", max_length=64),
                    resource_type: str = Query("", max_length=256), scan_id: str = Query("", max_length=36),
                    db: Session = Depends(get_db), user: User = Depends(require_permission("reports:export"))):
    rows = regression_report.rows(db, days=days, status=status, causes=_csv_list(cause, regression_lifecycle.CAUSES),
                                  closers=_csv_list(closer, regression_report.CLOSERS), scan_id=scan_id or None,
                                  actor=actor or None, account_id=account_id or None, resource_type=resource_type or None,
                                  limit=regression_report.MAX_ROWS)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(REGRESSION_CSV_HEADER)
    for r in rows:
        d, res, c, b = r.get("detail") or {}, r.get("resource") or {}, r.get("closure") or {}, r["badges"]
        w.writerow([report_service.csv_cell(x) for x in (
            r["at"], r["status"], r["days"], r.get("account_name") or "", res.get("arn"), res.get("resource_type"),
            res.get("region"), r.get("actor") or "", r.get("actor_source") or "", r.get("tool") or "", d.get("reason", ""),
            ";".join(d.get("removed_keys", [])), ";".join(d.get("changed_keys", [])),
            ";".join(d.get("new_violations", d.get("violations", []))), c.get("at") or "", c.get("cause") or "",
            c.get("closer") or "", c.get("actor") or "", c.get("tool") or "", int(b["partial"]), int(b["waived"]),
            b["reopened"], b["recurrent"],
        )])
    audit.record(db, user, "reports.export_regressions", "report", None,
                 {"rows": len(rows), "status": status, "days": days}, client_ip(request))
    return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="tagrail-regressions.csv"'})


@router.get("/compliance.xlsx")
def compliance_xlsx(request: Request, account_id: list[str] = Query([]), resource_type: list[str] = Query([]),
                    days: int = Query(30, ge=1, le=365), lang: str = Query("fr", pattern="^(fr|en)$"),
                    sheets: str = Query("", max_length=200), db: Session = Depends(get_db),
                    user: User = Depends(require_permission("reports:export"))):
    """Excel compliance report; the detail sheet holds the same rows as the inventory CSV for the same filters."""
    if rate_limited(f"reports-xlsx|{user.id}", XLSX_PER_MINUTE):
        raise HTTPException(status_code=429, detail=f"At most {XLSX_PER_MINUTE} Excel reports per minute: try again shortly.")
    accounts = [a for a in account_id if a and len(a) <= 64][:100]
    types = [t for t in resource_type if t and len(t) <= 256][:100]
    # Empty = every sheet; otherwise the optional sheets named ("none" keeps only the read-me and the summary).
    wanted = [s for s in sheets.split(",") if s in xlsx_report.OPTIONAL_SHEETS] if sheets else None
    if not _XLSX_SLOTS.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Other Excel reports are being generated: try again shortly.")
    try:
        # One directory per export, removed whatever happens: it also holds XlsxWriter's per-sheet temp files.
        with tempfile.TemporaryDirectory(prefix="tagrail-report-") as tmp:
            path = os.path.join(tmp, "report.xlsx")
            q = filter_resources(db, "", accounts, [], [], types, None, [], None, False)
            out = xlsx_report.build(db, path, q, account_ids=accounts, resource_types=types, days=days, lang=lang,
                                    sheets=wanted, author=user.email, tmpdir=tmp)
            with open(path, "rb") as f:
                content = f.read()
    finally:
        _XLSX_SLOTS.release()
    audit.record(db, user, "reports.export_xlsx", "report", None,
                 {"rows": out["rows"], "truncated": out["truncated"], "sheets": out["sheets"], "account_ids": accounts,
                  "resource_types": types, "days": days, "lang": lang}, client_ip(request))
    return Response(content=content, media_type=XLSX_MEDIA,
                    headers={"Content-Disposition": 'attachment; filename="tagrail-compliance.xlsx"'})


@audit_router.get("", dependencies=[Depends(require_permission("audit:read"))])
def list_audit(
    actor: str = Query("", max_length=255), action: str = Query("", max_length=64),
    offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    q = db.query(AuditEvent)
    if actor:
        q = q.filter(AuditEvent.actor.ilike(f"%{actor}%"))
    if action:
        q = q.filter(AuditEvent.action.ilike(f"{action}%"))
    total = q.count()
    rows = q.order_by(AuditEvent.at.desc()).offset(offset).limit(limit).all()
    return {"total": total, "items": [
        {"id": e.id, "at": iso(e.at), "actor": e.actor, "action": e.action, "target_type": e.target_type,
         "target_id": e.target_id, "detail": json.loads(e.detail_json or "{}"), "ip": e.ip}
        for e in rows
    ]}
