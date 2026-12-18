"""Universal import of dimension values: draft → structure → review → apply / revert (human-validated)."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..ai import value_import as ai_import
from ..core.rbac import require_permission
from ..database import get_db
from ..models.taxonomy import TagDimension, ValueImport
from ..models.user import User
from ..services import audit
from ..services.value_import import service as vi
from ..services.value_import.parse import decode
from ._common import client_ip, get_or_404
from .ai import _assist_call

router = APIRouter(prefix="/api/taxonomy", tags=["Value imports"])

Status = Literal["new", "same", "variant", "conflict", "fill", "inactive", "invalid"]
Decision = Literal["create", "alias", "update", "reactivate", "skip"]


class StructureIn(BaseModel):
    table: Optional[int] = Field(default=None, ge=0, le=50)
    as_list: Optional[bool] = None
    header: Optional[bool] = None
    mapping: Optional[dict[str, Optional[int]]] = None
    transforms: Optional[dict[str, object]] = None


class DecisionIn(BaseModel):
    decision: Decision
    keys: Optional[list[str]] = Field(default=None, max_length=20000)
    status: Optional[Status] = None  # apply to every item of this status when `keys` is omitted
    update_fields: Optional[list[Literal["label", "description", "parent", "aliases"]]] = None


class ApplyIn(BaseModel):
    confirm_updates: Optional[int] = Field(default=None, ge=0)


def _get(db: Session, import_id: str) -> ValueImport:
    return get_or_404(db, ValueImport, import_id, "Import")


def _unprocessable(e: Exception) -> HTTPException:
    return HTTPException(status_code=409 if isinstance(e, vi.ImportStateError) else 422, detail=str(e))


@router.post("/dimensions/{dim_id}/imports", status_code=201)
async def create_import(dim_id: str, request: Request, text: Optional[str] = Form(default=None),
                        file: Optional[UploadFile] = File(default=None), db: Session = Depends(get_db),
                        user: User = Depends(require_permission("taxonomy:write"))):
    dim = get_or_404(db, TagDimension, dim_id, "Dimension")
    encoding = None
    if file is not None:
        raw = await file.read(vi.MAX_SOURCE_CHARS + 1)
        if len(raw) > vi.MAX_SOURCE_CHARS:
            raise HTTPException(status_code=413, detail="File too large (5 MB max).")
        if (file.filename or "").lower().endswith((".xlsx", ".xls")):
            raise HTTPException(status_code=422, detail="Excel files are not supported yet: save the sheet as CSV.")
        source, encoding = decode(raw)
        kind, name = "file", (file.filename or "file")
    elif text and text.strip():
        source, kind, name = text, "paste", ""
    else:
        raise HTTPException(status_code=422, detail="Paste values or choose a file.")
    try:
        imp = vi.create(db, dim, source, kind, name, user.email, encoding)
    except ValueError as e:
        db.rollback()
        raise _unprocessable(e)
    audit.record(db, user, "taxonomy.import.draft", "value_import", imp.id,
                 {"dimension": dim.key, "source": kind, "name": name, "items": imp._load(imp.stats_json, {}).get("total")},
                 client_ip(request))
    return vi.to_dict(imp)


@router.get("/imports", dependencies=[Depends(require_permission("taxonomy:read"))])
def list_imports(dimension_id: Optional[str] = None, status: Optional[str] = Query(default=None, max_length=16),
                 limit: int = Query(30, ge=1, le=200), db: Session = Depends(get_db)):
    q = db.query(ValueImport)
    if dimension_id:
        q = q.filter(ValueImport.dimension_id == dimension_id)
    if status:
        q = q.filter(ValueImport.status == status)
    return [vi.to_dict(i, with_structure=False) for i in q.order_by(ValueImport.created_at.desc()).limit(limit)]


@router.get("/imports/{import_id}")
def get_import(import_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("taxonomy:read"))):
    return vi.to_dict(_get(db, import_id), with_raw="taxonomy:write" in user.permission_keys)


@router.get("/imports/{import_id}/items", dependencies=[Depends(require_permission("taxonomy:read"))])
def import_items(import_id: str, status: Optional[Status] = None, decision: Optional[Decision] = None,
                 q: str = Query("", max_length=256), offset: int = Query(0, ge=0),
                 limit: int = Query(100, ge=1, le=1000), db: Session = Depends(get_db)):
    return vi.list_items(_get(db, import_id), status, decision, q, offset, limit)


@router.put("/imports/{import_id}/structure")
def update_structure(import_id: str, body: StructureIn, db: Session = Depends(get_db),
                     user: User = Depends(require_permission("taxonomy:write"))):
    imp = _get(db, import_id)
    try:
        vi.restructure(db, imp, body.model_dump(exclude_none=True))
    except (ValueError, vi.ImportStateError) as e:
        db.rollback()
        raise _unprocessable(e)
    return vi.to_dict(imp)


@router.post("/imports/{import_id}/ai-analyze")
def ai_analyze(import_id: str, request: Request, lang: Literal["fr", "en"] = "fr", db: Session = Depends(get_db),
               user: User = Depends(require_permission("taxonomy:write"))):
    """Let the AI read the source for this dimension and set the mapping + transforms (still a draft to review)."""
    imp = _get(db, import_id)
    _assist_call(ai_import.analyze, imp.id, user.email, lang)
    db.expire_all()
    imp = _get(db, import_id)
    audit.record(db, user, "taxonomy.import.ai_analyze", "value_import", imp.id,
                 {"dimension": imp.dimension.key, "items": imp._load(imp.stats_json, {}).get("total")}, client_ip(request))
    return vi.to_dict(imp)


@router.patch("/imports/{import_id}/items")
def decide(import_id: str, body: DecisionIn, db: Session = Depends(get_db),
           user: User = Depends(require_permission("taxonomy:write"))):
    if body.keys is None and body.status is None:
        raise HTTPException(status_code=422, detail="Give keys or a status.")
    imp = _get(db, import_id)
    try:
        changed = vi.decide(db, imp, body.decision, body.keys, body.status, body.update_fields)
    except vi.ImportStateError as e:
        raise _unprocessable(e)
    return {"changed": changed, "stats": imp._load(imp.stats_json, {})}


@router.post("/imports/{import_id}/apply")
def apply_import(import_id: str, body: ApplyIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("taxonomy:write"))):
    imp = _get(db, import_id)
    try:
        result = vi.apply(db, imp, user.email, body.confirm_updates)
    except (ValueError, vi.ImportStateError) as e:
        db.rollback()
        raise _unprocessable(e)
    audit.record(db, user, "taxonomy.import.apply", "value_import", imp.id,
                 {"dimension": imp.dimension.key, **result}, client_ip(request))
    return vi.to_dict(imp, with_structure=False)


@router.post("/imports/{import_id}/discard")
def discard_import(import_id: str, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_permission("taxonomy:write"))):
    imp = _get(db, import_id)
    try:
        vi.discard(db, imp)
    except vi.ImportStateError as e:
        raise _unprocessable(e)
    audit.record(db, user, "taxonomy.import.discard", "value_import", imp.id, {"dimension": imp.dimension.key},
                 client_ip(request))
    return vi.to_dict(imp, with_structure=False)


@router.post("/imports/{import_id}/revert")
def revert_import(import_id: str, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_permission("taxonomy:write"))):
    imp = _get(db, import_id)
    try:
        result = vi.revert(db, imp, user.email)
    except vi.ImportStateError as e:
        raise _unprocessable(e)
    audit.record(db, user, "taxonomy.import.revert", "value_import", imp.id,
                 {"dimension": imp.dimension.key, **{k: v for k, v in result.items() if k != "kept"},
                  "kept": len(result["kept"])}, client_ip(request))
    return {**vi.to_dict(imp, with_structure=False), "revert": result}
