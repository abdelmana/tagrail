"""Tag taxonomy (référentiel): dimensions, allowed values, cross-tag rules, connectors, import/export."""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, Literal, Optional
from urllib.parse import parse_qsl, urlparse

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.rbac import require_permission
from ..core.security import encrypt_secret
from .. import scheduler
from ..database import get_db
from ..models.taxonomy import ReferentialConnector, TagAllowedValue, TagDimension, TagRule, ValueImport
from ..models.user import User
from ..services import audit, connector_service, evaluation, taxonomy_service as ts, value_stats
from ..services.net_guard import OutboundBlocked, validate_url
from ..services.rules_engine import compile_pattern, deterministic_changes, evaluate
from ..services.settings_service import get_platform_settings
from ._common import client_ip, get_or_404

router = APIRouter(prefix="/api/taxonomy", tags=["Taxonomy"])

MAX_IMPORT_BYTES = 10 * 1024 * 1024

Severity = Literal["low", "medium", "high", "critical"]


class DimensionIn(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    label: str = Field(default="", max_length=255)
    description: str = Field(default="", max_length=4000)
    required: bool = True
    severity: Severity = "medium"
    value_type: Literal["enum", "free", "regex", "email", "url", "number", "date", "uuid"] = "free"
    pattern: Optional[str] = Field(default=None, max_length=512)
    case_policy: Literal["exact", "lower", "upper", "insensitive"] = "exact"
    aliases: list[str] = Field(default_factory=list, max_length=50)
    applies_to: list[str] = Field(default_factory=list, max_length=100)
    default_value: Optional[str] = Field(default=None, max_length=256)
    derive_from: Optional[str] = Field(default=None, max_length=128)
    parent_key: Optional[str] = Field(default=None, max_length=128)
    ai_hint: str = Field(default="", max_length=2000)
    sensitive: bool = False
    enforcement: Literal["strict", "presence", "info"] = "strict"
    sort_order: int = 0
    is_active: bool = True
    ignored_values: Optional[list[str]] = Field(default=None, max_length=ts.MAX_IGNORED_VALUES)


class ValueIn(BaseModel):
    value: str = Field(min_length=1, max_length=256)
    label: str = Field(default="", max_length=255)
    description: Optional[str] = Field(default=None, max_length=2000)
    parent: Optional[str] = Field(default=None, max_length=256)
    aliases: list[str] = Field(default_factory=list, max_length=50)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ValuesBulkIn(BaseModel):
    items: list[ValueIn] = Field(max_length=ts.MAX_VALUES_PER_DIMENSION)
    mode: Literal["merge", "replace"] = "merge"


class ValueUpdate(BaseModel):
    value: Optional[str] = Field(default=None, min_length=1, max_length=256)
    label: Optional[str] = Field(default=None, max_length=255)
    description: Optional[str] = Field(default=None, max_length=2000)
    parent: Optional[str] = Field(default=None, max_length=256)
    aliases: Optional[list[str]] = None
    is_active: Optional[bool] = None


class ValuesActionIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=5000)
    action: Literal["activate", "deactivate", "delete", "set_parent"]
    parent: Optional[str] = Field(default=None, max_length=256)


class FormatPreviewIn(BaseModel):
    value_type: Literal["enum", "free", "regex", "email", "url", "number", "date", "uuid"]
    pattern: Optional[str] = Field(default=None, max_length=512)
    case_policy: Literal["exact", "lower", "upper", "insensitive"] = "exact"
    keys: list[str] = Field(min_length=1, max_length=50)
    dimension_id: Optional[str] = None
    account_id: Optional[str] = Field(default=None, max_length=64)


class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=4000)
    kind: Literal["requires", "equals", "forbidden_value", "conditional_values"]
    severity: Severity = "medium"
    config: dict[str, Any] = Field(default_factory=dict)
    applies_to: list[str] = Field(default_factory=list, max_length=100)
    is_active: bool = True


class ImportIn(BaseModel):
    payload: dict[str, Any]
    mode: Literal["merge", "replace"] = "merge"


class EvaluateIn(BaseModel):
    resource_type: str = Field(default="ec2:instance", max_length=128)
    tags: dict[str, str] = Field(default_factory=dict)


class ConnectorAuthIn(BaseModel):
    kind: Literal["none", "oauth_client_credentials"] = "none"
    token_url: Optional[str] = Field(default=None, max_length=1024)
    client_id: Optional[str] = Field(default=None, max_length=255)
    client_secret: Optional[str] = Field(default=None, max_length=4096)  # None: keep the stored one
    scope: Optional[str] = Field(default=None, max_length=512)
    client_auth: Literal["basic", "body"] = "basic"


class ConnectorIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    dimension_id: str
    url: str = Field(min_length=8, max_length=1024)
    headers: Optional[dict[str, str]] = None
    items_path: str = Field(default="", max_length=255)
    value_field: str = Field(default="value", max_length=128)
    label_field: Optional[str] = Field(default=None, max_length=128)
    parent_field: Optional[str] = Field(default=None, max_length=128)
    enabled: bool = True
    verify_tls: bool = True
    method: Literal["GET", "POST"] = "GET"
    body: Optional[str] = Field(default=None, max_length=50000)  # JSON text sent with POST
    auth: Optional[ConnectorAuthIn] = None  # omitted: unchanged
    schedule_cron: Optional[str] = Field(default=None, max_length=64)  # scheduled sync (opens a draft to review)


CONNECTOR_MIN_INTERVAL = 15  # minutes between two scheduled syncs (outbound calls, OAuth tokens, drafts)


def _bad_request(e: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(e))


# ── Overview ───────────────────────────────────────────────────────────────

@router.get("", dependencies=[Depends(require_permission("taxonomy:read"))])
def get_taxonomy(db: Session = Depends(get_db)):
    dims = db.query(TagDimension).order_by(TagDimension.sort_order, TagDimension.key).all()
    rules = db.query(TagRule).order_by(TagRule.name).all()
    return {
        "version": ts.load_taxonomy(db).version,
        "dimensions": [ts.dimension_to_dict(d, with_values=False) for d in dims],
        "rules": [ts.rule_to_dict(r) for r in rules],
    }


@router.get("/dimensions/{dim_id}", dependencies=[Depends(require_permission("taxonomy:read"))])
def get_dimension(dim_id: str, db: Session = Depends(get_db)):
    return ts.dimension_to_dict(get_or_404(db, TagDimension, dim_id, "Dimension"), with_values=False)


@router.get("/dimensions/{dim_id}/values", dependencies=[Depends(require_permission("taxonomy:read"))])
def list_values(
    dim_id: str,
    search: str = Query("", max_length=256),
    include_inactive: bool = False,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    get_or_404(db, TagDimension, dim_id, "Dimension")
    q = db.query(TagAllowedValue).filter(TagAllowedValue.dimension_id == dim_id)
    if not include_inactive:
        q = q.filter(TagAllowedValue.is_active.is_(True))
    if search:
        like = f"%{search}%"
        q = q.filter(TagAllowedValue.value.ilike(like) | TagAllowedValue.label.ilike(like))
    total = q.count()
    rows = q.order_by(TagAllowedValue.sort_order, TagAllowedValue.value).offset(offset).limit(limit).all()
    return {"total": total, "items": [ts.value_to_dict(v) for v in rows]}


# ── Dimensions ─────────────────────────────────────────────────────────────

@router.post("/dimensions", status_code=201)
def create_dimension(body: DimensionIn, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_permission("taxonomy:write"))):
    if db.query(TagDimension).filter(TagDimension.key == body.key).first():
        raise HTTPException(status_code=409, detail=f"Dimension '{body.key}' already exists.")
    try:
        dim = ts.upsert_dimension(db, body.model_dump())
    except ValueError as e:
        raise _bad_request(e)
    db.commit()
    audit.record(db, user, "taxonomy.dimension.create", "dimension", dim.id, {"key": dim.key}, client_ip(request))
    return ts.dimension_to_dict(dim, with_values=False)


_COMPLIANCE_FIELDS = ("is_active", "enforcement", "required", "applies_to_json", "value_type", "pattern", "case_policy",
                      "aliases_json", "ignored_values_json")


def _compliance_fields(dim: TagDimension) -> tuple:
    return tuple(getattr(dim, f) for f in _COMPLIANCE_FIELDS)


@router.put("/dimensions/{dim_id}")
def update_dimension(dim_id: str, body: DimensionIn, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_permission("taxonomy:write"))):
    dim = get_or_404(db, TagDimension, dim_id, "Dimension")
    scope_before = _compliance_fields(dim)
    if body.key != dim.key:
        if db.query(TagDimension).filter(TagDimension.key == body.key).first():
            raise HTTPException(status_code=409, detail=f"Dimension '{body.key}' already exists.")
        dim.key = body.key
        db.flush()
    # Only the fields sent are changed: a client holding a stale copy cannot revert another edit.
    patch = body.model_dump(exclude_unset=True) | {"key": body.key}
    try:
        ts.upsert_dimension(db, patch)
    except ValueError as e:
        db.rollback()
        raise _bad_request(e)
    db.commit()
    changed = [f for f, (a, b) in zip(_COMPLIANCE_FIELDS, zip(scope_before, _compliance_fields(dim))) if a != b]
    audit.record(db, user, "taxonomy.dimension.update", "dimension", dim.id,
                 {"key": dim.key, "fields": sorted(set(patch) - {"key"}), "changed": changed}, client_ip(request))
    out = ts.dimension_to_dict(dim, with_values=False)
    # These fields change what "compliant" means: apply them to the inventory right away.
    if changed:
        out["reevaluated"] = evaluation.reevaluate_inventory(db, dry_run=False)
        value_stats.invalidate_index()
    return out


@router.delete("/dimensions/{dim_id}")
def delete_dimension(dim_id: str, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_permission("taxonomy:write"))):
    dim = get_or_404(db, TagDimension, dim_id, "Dimension")
    key = dim.key
    db.delete(dim)
    db.commit()
    audit.record(db, user, "taxonomy.dimension.delete", "dimension", dim_id, {"key": key}, client_ip(request))
    evaluation.reevaluate_inventory(db, dry_run=False)
    value_stats.invalidate_index()
    return {"message": "Dimension deleted."}


# ── Values ─────────────────────────────────────────────────────────────────

@router.post("/dimensions/{dim_id}/values")
def upsert_values(dim_id: str, body: ValuesBulkIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_permission("taxonomy:write"))):
    dim = get_or_404(db, TagDimension, dim_id, "Dimension")
    try:
        stats = ts.upsert_values(db, dim, [i.model_dump(exclude_none=True) for i in body.items], "manual", body.mode)
    except ValueError as e:
        db.rollback()
        raise _bad_request(e)
    db.commit()
    audit.record(db, user, "taxonomy.values.upsert", "dimension", dim.id, {"key": dim.key, **stats}, client_ip(request))
    return stats


@router.put("/values/{value_id}")
def update_value(value_id: str, body: ValueUpdate, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("taxonomy:write"))):
    row = get_or_404(db, TagAllowedValue, value_id, "Value")
    before = row.value
    if body.value is not None and body.value.strip() != row.value:
        new_value = body.value.strip()
        exists = db.query(TagAllowedValue).filter(TagAllowedValue.dimension_id == row.dimension_id,
                                                  TagAllowedValue.value == new_value).first()
        if exists:
            raise HTTPException(status_code=409, detail=f"Value '{new_value}' already exists.")
        row.value = new_value
    if body.label is not None:
        row.label = body.label
    if body.description is not None:
        row.description = body.description
    if body.parent is not None:
        row.parent_value = body.parent.strip() or None
    if body.aliases is not None:
        row.aliases_json = json.dumps([a for a in body.aliases if a][:50])
    if body.is_active is not None:
        row.is_active = body.is_active
    db.commit()
    audit.record(db, user, "taxonomy.value.update", "value", row.id, {"value": row.value, "before": before}, client_ip(request))
    return ts.value_to_dict(row)


@router.delete("/values/{value_id}")
def delete_value(value_id: str, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_permission("taxonomy:write"))):
    row = get_or_404(db, TagAllowedValue, value_id, "Value")
    value = row.value
    db.delete(row)
    db.commit()
    audit.record(db, user, "taxonomy.value.delete", "value", value_id, {"value": value}, client_ip(request))
    return {"message": "Value deleted."}


# ── Rules ──────────────────────────────────────────────────────────────────

def _save_rule(db: Session, row: TagRule, body: RuleIn) -> TagRule:
    payload = body.model_dump()
    try:
        ts.validate_rule_payload(payload)
    except ValueError as e:
        raise _bad_request(e)
    row.name, row.description, row.kind, row.severity = body.name, body.description, body.kind, body.severity
    row.config_json = json.dumps(body.config)
    row.applies_to_json = json.dumps(body.applies_to)
    row.is_active = body.is_active
    db.add(row)
    db.commit()
    return row


@router.post("/rules", status_code=201)
def create_rule(body: RuleIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_permission("taxonomy:write"))):
    row = _save_rule(db, TagRule(), body)
    audit.record(db, user, "taxonomy.rule.create", "rule", row.id, {"name": row.name}, client_ip(request))
    return ts.rule_to_dict(row)


@router.put("/rules/{rule_id}")
def update_rule(rule_id: str, body: RuleIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_permission("taxonomy:write"))):
    row = _save_rule(db, get_or_404(db, TagRule, rule_id, "Rule"), body)
    audit.record(db, user, "taxonomy.rule.update", "rule", row.id, {"name": row.name}, client_ip(request))
    return ts.rule_to_dict(row)


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: str, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_permission("taxonomy:write"))):
    row = get_or_404(db, TagRule, rule_id, "Rule")
    name = row.name
    db.delete(row)
    db.commit()
    audit.record(db, user, "taxonomy.rule.delete", "rule", rule_id, {"name": name}, client_ip(request))
    return {"message": "Rule deleted."}


# ── Import / export / templates ────────────────────────────────────────────

@router.get("/export", dependencies=[Depends(require_permission("taxonomy:read"))])
def export(db: Session = Depends(get_db)):
    return ts.export_taxonomy(db)


@router.post("/import")
def import_json(body: ImportIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_permission("taxonomy:write"))):
    try:
        stats = ts.import_taxonomy(db, body.payload, body.mode)
    except (ValueError, KeyError, TypeError) as e:
        db.rollback()
        raise _bad_request(e)
    audit.record(db, user, "taxonomy.import", "taxonomy", None, {"mode": body.mode, **stats}, client_ip(request))
    return stats


@router.post("/import/csv")
async def import_csv(request: Request, file: UploadFile = File(...), mode: Literal["merge", "replace"] = "merge",
                     db: Session = Depends(get_db), user: User = Depends(require_permission("taxonomy:write"))):
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="File too large (10 MB max).")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail="CSV must be UTF-8 encoded.")
    try:
        stats = ts.import_values_csv(db, text, mode)
    except ValueError as e:
        db.rollback()
        raise _bad_request(e)
    audit.record(db, user, "taxonomy.import_csv", "taxonomy", None, {"mode": mode, "dimensions": list(stats)},
                 client_ip(request))
    return stats


@router.get("/templates", dependencies=[Depends(require_permission("taxonomy:read"))])
def templates():
    return [
        {"id": k, "name": t["name"], "description": t["description"],
         "dimensions": [d["key"] for d in t["dimensions"]], "rules": len(t.get("rules", []))}
        for k, t in ts.TEMPLATES.items()
    ]


@router.post("/templates/{template_id}/apply")
def apply_template(template_id: str, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_permission("taxonomy:write"))):
    tpl = ts.TEMPLATES.get(template_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template not found.")
    stats = ts.import_taxonomy(db, {"dimensions": tpl["dimensions"], "rules": tpl.get("rules", [])}, "merge")
    audit.record(db, user, "taxonomy.template.apply", "taxonomy", template_id, stats, client_ip(request))
    return stats


# ── Playground, discovery, impact ──────────────────────────────────────────

@router.post("/evaluate", dependencies=[Depends(require_permission("taxonomy:read"))])
def evaluate_tags(body: EvaluateIn, db: Session = Depends(get_db)):
    tax = ts.load_taxonomy(db)
    ev = evaluate(tax, body.resource_type.lower(), body.tags, get_platform_settings(db).ignored_tag_prefixes)
    return {**ev.to_dict(), "fixes": deterministic_changes(body.tags, ev)}


@router.get("/discover", dependencies=[Depends(require_permission("taxonomy:read"))])
def discover(db: Session = Depends(get_db), limit_values: int = Query(10, ge=1, le=50)):
    """Tag keys actually used in the inventory, with coverage and top values — to bootstrap the taxonomy from reality."""
    known = {d.key.lower(): d.key for d in db.query(TagDimension).all()}
    for d in db.query(TagDimension).all():
        for a in d.aliases:
            known.setdefault(a.lower(), d.key)
    ignored = tuple(get_platform_settings(db).ignored_tag_prefixes)
    values, total = value_stats.tag_index(db)
    counts = Counter({k: sum(c.values()) for k, c in values.items() if not (ignored and k.startswith(ignored))})
    return {
        "resources": total,
        "keys": [
            {"key": k, "count": c, "coverage": round(100 * c / total, 1) if total else 0,
             "distinct_values": len(values[k]), "mapped_to": known.get(k.lower()),
             "top_values": [{"value": v, "count": n} for v, n in values[k].most_common(limit_values)]}
            for k, c in counts.most_common(200)
        ],
    }


def _observed_payload(key: str, values: Counter, seen: Counter, total: int, items: list[dict]) -> dict:
    return {
        "key": key, "resources_with_key": total, "distinct": len(values),
        "keys_seen": [{"key": k, "count": n} for k, n in seen.most_common()], "items": items,
    }


@router.get("/dimensions/{dim_id}/observed", dependencies=[Depends(require_permission("taxonomy:read"))])
def observed_values(dim_id: str, limit: int = Query(500, ge=1, le=5000), db: Session = Depends(get_db)):
    """Values actually used in the inventory for this dimension's key (and aliases), with their governance status."""
    dim = get_or_404(db, TagDimension, dim_id, "Dimension")
    values, seen, total = value_stats.collect(db, value_stats.dimension_keys(dim))
    return _observed_payload(dim.key, values, seen, total, value_stats.classify(dim, values, limit))


@router.get("/observed", dependencies=[Depends(require_permission("taxonomy:read"))])
def observed_by_keys(keys: str = Query(..., min_length=1, max_length=2000), limit: int = Query(500, ge=1, le=5000),
                     db: Session = Depends(get_db)):
    """Same as above for keys not yet governed (dimension creation wizard)."""
    wanted = {k.strip() for k in keys.split(",") if k.strip()}
    values, seen, total = value_stats.collect(db, wanted)
    return _observed_payload(next(iter(wanted), ""), values, seen, total, value_stats.classify(None, values, limit))


@router.post("/format/preview", dependencies=[Depends(require_permission("taxonomy:read"))])
def format_preview(body: FormatPreviewIn, db: Session = Depends(get_db)):
    """How many inventoried resources would pass a given format (same engine as the scanner)."""
    try:
        compile_pattern(body.pattern)
    except Exception as e:  # noqa: BLE001
        return {"error": f"Invalid pattern: {e}", "resources_pass": 0, "resources_fail": 0, "distinct_fail": 0, "samples_fail": []}
    allowed: list[str] = []
    if body.dimension_id:
        dim = get_or_404(db, TagDimension, body.dimension_id, "Dimension")
        allowed = [v.value for v in dim.values if v.is_active] + [a for v in dim.values if v.is_active for a in v.aliases]
    values, _seen, _total = value_stats.collect(db, set(body.keys), body.account_id or None)
    return {"error": None, **value_stats.format_preview(values, body.value_type, body.pattern, body.case_policy, allowed)}


@router.get("/completeness", dependencies=[Depends(require_permission("taxonomy:read"))])
def completeness(db: Session = Depends(get_db)):
    return value_stats.completeness(db)


@router.post("/dimensions/{dim_id}/values/actions")
def values_action(dim_id: str, body: ValuesActionIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_permission("taxonomy:write"))):
    dim = get_or_404(db, TagDimension, dim_id, "Dimension")
    q = db.query(TagAllowedValue).filter(TagAllowedValue.dimension_id == dim.id, TagAllowedValue.id.in_(body.ids))
    rows = q.all()
    if body.action == "delete":
        for r in rows:
            db.delete(r)
    else:
        for r in rows:
            if body.action == "activate":
                r.is_active = True
            elif body.action == "deactivate":
                r.is_active = False
            else:
                r.parent_value = (body.parent or "").strip() or None
    db.commit()
    audit.record(db, user, f"taxonomy.values.{body.action}", "dimension", dim.id,
                 {"key": dim.key, "count": len(rows), "parent": body.parent}, client_ip(request))
    return {"updated": len(rows)}


@router.post("/reevaluate")
def reevaluate(request: Request, dry_run: bool = True, db: Session = Depends(get_db),
               user: User = Depends(require_permission("taxonomy:write"))):
    """Re-score the stored inventory with the current taxonomy (no AWS call). dry_run=true → impact preview."""
    out = evaluation.reevaluate_inventory(db, dry_run)
    if not dry_run:
        value_stats.invalidate_index()
        audit.record(db, user, "taxonomy.reevaluate", "taxonomy", out["taxonomy_version"], {"total": out["total"]},
                     client_ip(request))
    return out


# ── Connectors ─────────────────────────────────────────────────────────────

def _connector_to_dict(c: ReferentialConnector, draft_id: str | None = None) -> dict:
    return {
        "id": c.id, "name": c.name, "dimension_id": c.dimension_id,
        "dimension_key": c.dimension.key if c.dimension else None, "url": c.url,
        "has_headers": bool(c.headers_enc), "items_path": c.items_path, "value_field": c.value_field,
        "label_field": c.label_field, "parent_field": c.parent_field, "enabled": c.enabled,
        "verify_tls": c.verify_tls, "method": c.method or "GET", "body": c.body_json or "",
        "auth": {"kind": c.auth_kind or "none", "token_url": c.oauth_token_url, "client_id": c.oauth_client_id,
                 "scope": c.oauth_scope, "client_auth": c.oauth_client_auth or "basic",
                 "has_secret": bool(c.oauth_secret_enc)},
        "last_sync_at": c.last_sync_at.isoformat() if c.last_sync_at else None,
        "last_status": c.last_status, "last_message": c.last_message, "mapping_saved": bool(c.structure_json),
        "draft_id": draft_id,  # the latest draft this connector opened that is still waiting for review
        "schedule_cron": c.schedule_cron,
        "next_run_at": _iso(scheduler.next_run_at(f"connector-{c.id}")) if c.enabled and c.schedule_cron else None,
    }


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _origin(url: str) -> tuple:
    u = urlparse(url)
    return u.scheme, (u.hostname or "").lower(), u.port


def _endpoint(url: str) -> tuple:
    """Origin + path: a token endpoint on a shared IdP host (one path per tenant) is a different endpoint."""
    return (*_origin(url), urlparse(url).path.rstrip("/"))


_SECRET_KEY = re.compile(r"(pass(word)?|secret|api[-_]?key|token|credential|private[-_]?key)", re.I)


def _secret_keys(doc, depth: int = 0) -> list[str]:
    if depth > 20:
        return []
    if isinstance(doc, dict):
        return [k for k in doc if _SECRET_KEY.search(str(k))] + [x for v in doc.values() for x in _secret_keys(v, depth + 1)]
    if isinstance(doc, list):
        return [x for v in doc for x in _secret_keys(v, depth + 1)]
    return []


def _reject_url_secrets(url: str, what: str) -> None:
    """URLs are stored and returned in clear: credentials belong in the encrypted headers or the OAuth settings."""
    u = urlparse(url)
    keys = [k for k, _ in parse_qsl(u.query, keep_blank_values=True) if _SECRET_KEY.search(k)]
    if u.username or u.password or keys:
        found = ", ".join(sorted(set(keys))[:5]) or "user:password@"
        raise HTTPException(status_code=422, detail=f"The {what} is stored in clear and must not hold secrets "
                                                    f"({found}): use the encrypted headers or the OAuth settings.")


def _apply_connector(db: Session, row: ReferentialConnector, body: ConnectorIn) -> dict:
    """Apply the settings. Stored secrets never follow a change of destination or a TLS downgrade unless typed again.
    Returns what changed, for the audit (origins only, never secrets)."""
    get_or_404(db, TagDimension, body.dimension_id, "Dimension")
    cron = (body.schedule_cron or "").strip() or None
    if cron:
        try:
            scheduler.validate_cron(cron, min_interval_minutes=CONNECTOR_MIN_INTERVAL)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"Invalid cron expression: {e}") from None
    try:
        validate_url(body.url)
    except OutboundBlocked as e:
        raise _bad_request(e)
    _reject_url_secrets(body.url, "URL")
    existing = bool(row.url)
    before = {"url": _origin(row.url)[:2] if existing else None,
              "token_url": _origin(row.oauth_token_url)[:2] if row.oauth_token_url else None}
    moved = existing and _origin(row.url) != _origin(body.url)
    downgrade = existing and row.verify_tls and not body.verify_tls
    new_secret = bool(body.auth and body.auth.client_secret)
    if (moved or downgrade) and body.headers is None and row.headers_enc:
        if downgrade:
            raise HTTPException(status_code=422, detail="Type the HTTP headers again to turn off TLS verification.")
        row.headers_enc = None  # never send stored secrets to a new host: they must be typed again
    if (moved or downgrade) and row.oauth_secret_enc and not new_secret:
        raise HTTPException(status_code=422, detail="Type the OAuth client secret again: the destination or the TLS "
                                                    "verification changed.")
    if row.dimension_id and (row.dimension_id != body.dimension_id or row.url != body.url):
        row.structure_json = None  # a validated mapping only makes sense for the source and dimension it was made for
    row.name, row.dimension_id, row.url = body.name, body.dimension_id, body.url
    row.items_path, row.value_field = body.items_path, body.value_field
    row.label_field, row.parent_field = body.label_field or None, body.parent_field or None
    row.enabled, row.verify_tls = body.enabled, body.verify_tls
    row.method, row.schedule_cron = body.method, cron
    body_changed = False
    if body.body is not None:
        text = body.body.strip()
        if text:
            try:
                keys = _secret_keys(json.loads(text))
            except ValueError as e:
                raise HTTPException(status_code=422, detail=f"Request body is not valid JSON: {e}") from None
            if keys:
                raise HTTPException(status_code=422, detail=f"The request body is stored in clear and must not hold "
                                                            f"secrets ({', '.join(sorted(set(keys))[:5])}): use the "
                                                            f"OAuth settings or the encrypted headers.")
        body_changed = (text or None) != row.body_json
        row.body_json = text or None
    secret_reset = _set_auth(row, body.auth) if body.auth is not None else False
    if body.headers is not None:
        row.headers_enc = encrypt_secret(json.dumps(body.headers)) if body.headers else None
    return {"headers_reset": bool(moved and body.headers is None), "oauth_secret_reset": secret_reset,
            "url_origin": {"before": before["url"], "after": _origin(row.url)[:2]},
            "token_origin": {"before": before["token_url"],
                             "after": _origin(row.oauth_token_url)[:2] if row.oauth_token_url else None},
            "client_auth": row.oauth_client_auth if row.auth_kind != "none" else None, "body_changed": body_changed,
            "schedule_cron": row.schedule_cron}


def _set_auth(row: ReferentialConnector, a: ConnectorAuthIn) -> bool:
    """Returns True when the stored client secret was dropped because the token endpoint changed."""
    if a.kind == "none":
        row.auth_kind, row.oauth_secret_enc = "none", None
        return False
    if not a.token_url or not a.client_id:
        raise HTTPException(status_code=422, detail="OAuth: give the token URL and the client id.")
    if urlparse(a.token_url).scheme != "https":
        raise HTTPException(status_code=422, detail="OAuth: the token URL must use https.")
    try:
        validate_url(a.token_url)
    except OutboundBlocked as e:
        raise _bad_request(e)
    _reject_url_secrets(a.token_url, "OAuth token URL")
    dropped = (bool(row.oauth_token_url) and _endpoint(row.oauth_token_url) != _endpoint(a.token_url)
               and not a.client_secret)
    if dropped:
        row.oauth_secret_enc = None  # never send a stored secret to another endpoint: it must be typed again
    if a.client_secret:
        row.oauth_secret_enc = encrypt_secret(a.client_secret)
    if not row.oauth_secret_enc:
        raise HTTPException(status_code=422, detail="OAuth: give the client secret.")
    row.auth_kind, row.oauth_token_url, row.oauth_client_id = a.kind, a.token_url, a.client_id
    row.oauth_scope, row.oauth_client_auth = a.scope or None, a.client_auth
    return dropped


@router.get("/connectors", dependencies=[Depends(require_permission("taxonomy:read"))])
def list_connectors(db: Session = Depends(get_db)):
    drafts: dict[str, str] = {}
    for imp_id, conn_id in (db.query(ValueImport.id, ValueImport.connector_id)
                            .filter(ValueImport.connector_id.isnot(None), ValueImport.status == "draft")
                            .order_by(ValueImport.created_at)):
        drafts[conn_id] = imp_id
    return [_connector_to_dict(c, drafts.get(c.id))
            for c in db.query(ReferentialConnector).order_by(ReferentialConnector.name)]


@router.post("/connectors", status_code=201)
def create_connector(body: ConnectorIn, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_permission("taxonomy:write"))):
    row = ReferentialConnector()
    _apply_connector(db, row, body)
    db.add(row)
    db.commit()
    scheduler.reload_jobs(db)
    audit.record(db, user, "taxonomy.connector.create", "connector", row.id,
                 {"name": row.name, "verify_tls": row.verify_tls, "method": row.method, "auth": row.auth_kind,
                  "schedule_cron": row.schedule_cron},
                 client_ip(request))
    return _connector_to_dict(row)


@router.put("/connectors/{conn_id}")
def update_connector(conn_id: str, body: ConnectorIn, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_permission("taxonomy:write"))):
    row = get_or_404(db, ReferentialConnector, conn_id, "Connector")
    changes = _apply_connector(db, row, body)
    db.commit()
    scheduler.reload_jobs(db)
    audit.record(db, user, "taxonomy.connector.update", "connector", row.id,
                 {"name": row.name, **changes, "verify_tls": row.verify_tls,
                  "method": row.method, "auth": row.auth_kind}, client_ip(request))
    return _connector_to_dict(row)


@router.delete("/connectors/{conn_id}")
def delete_connector(conn_id: str, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_permission("taxonomy:write"))):
    row = get_or_404(db, ReferentialConnector, conn_id, "Connector")
    connector_service.close_drafts(db, conn_id)
    db.delete(row)
    db.commit()
    scheduler.reload_jobs(db)
    audit.record(db, user, "taxonomy.connector.delete", "connector", conn_id, {}, client_ip(request))
    return {"message": "Connector deleted."}


@router.post("/connectors/{conn_id}/sync")
def sync_connector(conn_id: str, request: Request, dry_run: bool = False, db: Session = Depends(get_db),
                   user: User = Depends(require_permission("taxonomy:write"))):
    """Fetch the source into a draft import to review (`dry_run`: only show what the source holds). Never writes values."""
    row = get_or_404(db, ReferentialConnector, conn_id, "Connector")
    if dry_run:
        result = connector_service.preview(row)
        audit.record(db, user, "taxonomy.connector.test", "connector", row.id,
                     {"ok": result["ok"], "error": result.get("error")}, client_ip(request))
        return result
    result = connector_service.draft(db, row, user.email)
    audit.record(db, user, "taxonomy.connector.sync", "connector", row.id,
                 {"ok": result["ok"], "import_id": result.get("import_id"), "reused": result.get("reused"),
                  "items": (result.get("stats") or {}).get("total"), "error": result.get("error")}, client_ip(request))
    return result
