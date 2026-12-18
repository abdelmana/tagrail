"""Value import drafts: create, restructure, review, apply (one transaction), revert."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from ...models.taxonomy import ReferentialConnector, TagAllowedValue, TagDimension, ValueImport
from .. import value_stats
from ..rules_engine import DimensionSpec
from ..taxonomy_service import MAX_VALUES_PER_DIMENSION
from . import diff, mapping as mp
from .parse import parse

MAX_SOURCE_CHARS = 5 * 1024 * 1024
PREVIEW_ROWS = 20
REUSED_KEYS = ("table", "as_list", "header", "mapping", "confidence", "transforms", "columns", "ai")


class ImportStateError(Exception):
    """The draft is not in a state that allows this action."""


def _spec(d: TagDimension) -> DimensionSpec:
    try:
        return DimensionSpec(key=d.key, value_type=d.value_type, pattern=d.pattern, case_policy=d.case_policy,
                             parent_key=d.parent_key)
    except Exception:  # noqa: BLE001 — a broken stored regex must not block imports
        return DimensionSpec(key=d.key, value_type=d.value_type, case_policy=d.case_policy, parent_key=d.parent_key)


def _existing(db: Session, d: TagDimension) -> list[dict]:
    rows = db.query(TagAllowedValue).filter(TagAllowedValue.dimension_id == d.id).all()
    return [{"id": v.id, "value": v.value, "label": v.label or "", "description": v.description or "",
             "parent": v.parent_value or "", "aliases": v.aliases, "is_active": bool(v.is_active)} for v in rows]


def _parent_values(db: Session, d: TagDimension) -> set[str] | None:
    if not d.parent_key:
        return None
    parent = db.query(TagDimension).filter(TagDimension.key == d.parent_key).first()
    if parent is None:
        return None
    return {v.value for v in parent.values if v.is_active}


def _structure(imp: ValueImport) -> dict:
    return imp._load(imp.structure_json, {})


def _items(imp: ValueImport) -> list[dict]:
    return imp._load(imp.items_json, [])


def _save_items(imp: ValueImport, items: list[dict]) -> None:
    imp.items_json = json.dumps(items, ensure_ascii=False)
    imp.stats_json = json.dumps(diff.stats(items))


def _compute(db: Session, imp: ValueImport, st: dict, reguess: bool) -> None:
    """(Re)parse the source with the structure `st`, then rebuild the diff (decisions back to defaults)."""
    d = imp.dimension
    tables = parse(imp.raw_text, imp.source_name, as_list=bool(st.get("as_list")))
    idx = st.get("table", 0)
    idx = idx if isinstance(idx, int) and 0 <= idx < len(tables) else 0
    table = tables[idx]
    if isinstance(st.get("header"), bool) and not reguess:
        table.header = st["header"]
    existing = _existing(db, d)
    parents = _parent_values(db, d)
    usage, _seen, _total = value_stats.collect(db, value_stats.dimension_keys(d))
    if reguess or not st.get("mapping"):
        ctx = mp.DimContext(names=value_stats.dimension_keys(d), value_type=d.value_type,
                            existing={mp.norm_key(e["value"]) for e in existing},
                            observed={mp.norm_key(v) for v in usage}, parents=parents or set())
        mapping, conf = mp.guess(table, ctx)
    else:
        mapping, conf = mp.clean_mapping(st["mapping"], len(table.names)), st.get("confidence", {})
    transforms = mp.clean_transforms(st.get("transforms"), d.case_policy)
    cands = diff.candidates(table, mapping, transforms)
    if len(cands) > MAX_VALUES_PER_DIMENSION:
        raise ValueError(f"Too many values (max {MAX_VALUES_PER_DIMENSION}).")
    items = diff.build(_spec(d), cands, existing, parents)
    lower_usage: dict[str, int] = {}
    for v, n in usage.items():
        lower_usage[v.lower()] = lower_usage.get(v.lower(), 0) + n
    for it in items:  # resources already tagged with this value (exact, or any case when the dimension tolerates it)
        it["usage"] = usage.get(it["value"], 0) if d.case_policy == "exact" else lower_usage.get(it["value"].lower(), 0)
    imp.structure_json = json.dumps({
        "table": idx, "as_list": bool(st.get("as_list")), "header": table.header, "mapping": mapping,
        "confidence": conf, "transforms": transforms,
        "tables": [{"name": t.name, "count": len(t.body), "columns": len(t.names)} for t in tables[:20]],
        "format": table.meta.get("format"), "delimiter": table.meta.get("delimiter"),
        "encoding": st.get("encoding"), "columns": table.names,
        "rows": [r for r in table.body[:PREVIEW_ROWS]], "row_count": len(table.body),
        "sample": [{"value": i["value"], "status": i["status"], "usage": i["usage"]} for i in items[:24]],
        **({"ai": st["ai"]} if st.get("ai") else {}),
    }, ensure_ascii=False)
    _save_items(imp, items)


def _columns(text: str, source_name: str, st: dict) -> list[str] | None:
    tables = parse(text, source_name, as_list=bool(st.get("as_list")))
    idx = st.get("table", 0)
    if not isinstance(idx, int) or not 0 <= idx < len(tables):
        return None
    if isinstance(st.get("header"), bool):
        tables[idx].header = st["header"]
    return tables[idx].names


def create(db: Session, d: TagDimension, text: str, source_kind: str, source_name: str, actor: str,
           encoding: str | None = None, connector_id: str | None = None, structure: dict | None = None) -> ValueImport:
    """`structure` (a connector's last applied mapping) is reused as is while the source keeps the same columns."""
    if len(text) > MAX_SOURCE_CHARS:
        raise ValueError("Source too large (5 MB max).")
    imp = ValueImport(id=str(uuid.uuid4()), dimension_id=d.id, dimension=d, status="draft", source_kind=source_kind,
                      source_name=(source_name or "")[:255], raw_text=text, created_by=actor, connector_id=connector_id,
                      sha256=hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest())
    reuse = {k: structure[k] for k in REUSED_KEYS if k in structure} if structure and structure.get("mapping") else None
    if reuse is not None and _columns(text, source_name, reuse) != reuse.get("columns"):
        reuse = None  # the source changed shape since this mapping was validated: guess again, let the AI re-read it
    if reuse and reuse.get("ai"):
        reuse["ai"] = {**reuse["ai"], "previous": True}  # explains the validated reading, not this data
    _compute(db, imp, {"encoding": encoding, **(reuse or {})}, reguess=reuse is None)
    db.add(imp)
    db.commit()
    return imp


def _draft(imp: ValueImport) -> None:
    if imp.status != "draft":
        raise ImportStateError(f"This import is {imp.status}.")


def restructure(db: Session, imp: ValueImport, body: dict) -> ValueImport:
    _draft(imp)
    st = _structure(imp)
    reguess = "mapping" not in body and (body.get("table", st.get("table")) != st.get("table")
                                         or body.get("as_list", st.get("as_list")) != st.get("as_list"))
    st.update({k: body[k] for k in ("table", "as_list", "header", "mapping", "transforms", "ai", "confidence") if k in body})
    _compute(db, imp, st, reguess=reguess)
    db.commit()
    return imp


def decide(db: Session, imp: ValueImport, decision: str, keys: list[str] | None, status: str | None,
           update_fields: list[str] | None) -> int:
    _draft(imp)
    items = _items(imp)
    wanted = set(keys or [])
    changed = 0
    for it in items:
        if (keys is not None and it["key"] in wanted) or (keys is None and status and it["status"] == status):
            changed += diff.set_decision(it, decision, update_fields)
    _save_items(imp, items)
    db.commit()
    return changed


def discard(db: Session, imp: ValueImport) -> ValueImport:
    _draft(imp)
    imp.status = "discarded"
    imp.raw_text = ""
    db.commit()
    return imp


DRAFT_IDLE_DAYS = 30  # a draft untouched this long is abandoned


def purge(db: Session, discarded_before: datetime, drafts_before: datetime) -> dict:
    """Retention (caller commits): discarded imports older than `discarded_before`, drafts untouched since
    `drafts_before`. Applied and reverted imports stay (they revert a batch), and so does the latest discarded import of
    each connector: its sha keeps a refused source from reopening a draft at the next scheduled sync."""
    keep, seen = set(), set()
    for iid, cid in (db.query(ValueImport.id, ValueImport.connector_id)
                     .filter(ValueImport.status == "discarded", ValueImport.connector_id.isnot(None))
                     .order_by(ValueImport.created_at.desc())):
        if cid not in seen:
            seen.add(cid)
            keep.add(iid)
    discarded = (db.query(ValueImport).filter(ValueImport.status == "discarded",
                                              ValueImport.updated_at < discarded_before, ValueImport.id.notin_(keep))
                 .delete(synchronize_session=False))
    drafts = (db.query(ValueImport).filter(ValueImport.status == "draft", ValueImport.updated_at < drafts_before)
              .delete(synchronize_session=False))
    return {"discarded": discarded, "drafts": drafts}


def apply(db: Session, imp: ValueImport, actor: str, confirm_updates: int | None) -> dict:
    """Write the reviewed decisions in one transaction. Never deletes; re-checks every action against the current state."""
    _draft(imp)
    items = _items(imp)
    st = diff.stats(items)
    if st["updates"] and confirm_updates != st["updates"]:
        raise ValueError(f"Confirm the {st['updates']} field update(s) to overwrite existing values.")
    d = imp.dimension
    rows = {v.value: v for v in db.query(TagAllowedValue).filter(TagAllowedValue.dimension_id == d.id)}
    sort = (db.query(func.max(TagAllowedValue.sort_order)).filter(TagAllowedValue.dimension_id == d.id).scalar() or 0)
    out: dict = {"created": [], "aliases": [], "updates": [], "reactivated": [], "stale": []}
    for it in items:
        dec = it["decision"]
        if dec == "skip":
            continue
        if dec == "create":
            if it["value"] in rows:
                out["stale"].append(it["key"])
                continue
            if len(rows) >= MAX_VALUES_PER_DIMENSION:
                raise ValueError(f"Too many values (max {MAX_VALUES_PER_DIMENSION}).")
            sort += 1
            parent = it["parent"] if it["parent"] and "unknown_parent" not in it["warnings"] else None
            row = TagAllowedValue(id=str(uuid.uuid4()), dimension_id=d.id, value=it["value"], label=it["label"],
                                  description=it["description"], parent_value=parent,
                                  aliases_json=json.dumps(it["aliases"], ensure_ascii=False), metadata_json="{}",
                                  sort_order=sort, is_active=True, source="import", import_id=imp.id)
            db.add(row)
            rows[row.value] = row
            out["created"].append(row.id)
            continue
        row = rows.get(it["target"] or "")
        if row is None:
            out["stale"].append(it["key"])
            continue
        if dec == "alias":
            current = row.aliases
            if it["value"] not in current:
                row.aliases_json = json.dumps(current + [it["value"]], ensure_ascii=False)
                out["aliases"].append({"id": row.id, "alias": it["value"]})
        elif dec == "update":
            out["updates"].append({"id": row.id, "before": {
                "label": row.label, "description": row.description, "parent_value": row.parent_value,
                "aliases_json": row.aliases_json}})
            for f in it["update_fields"]:
                if f == "label":
                    row.label = it["label"]
                elif f == "description":
                    row.description = it["description"]
                elif f == "parent":
                    row.parent_value = it["parent"] or None
                elif f == "aliases":
                    row.aliases_json = json.dumps(list(dict.fromkeys(row.aliases + it["aliases"])), ensure_ascii=False)
        elif dec == "reactivate" and not row.is_active:
            row.is_active = True
            out["reactivated"].append(row.id)
    imp.status, imp.applied_by, imp.applied_at = "applied", actor, datetime.now(timezone.utc)
    imp.result_json = json.dumps(out)
    conn = db.get(ReferentialConnector, imp.connector_id) if imp.connector_id else None
    if conn is not None and conn.dimension_id == imp.dimension_id:  # the next sync of this connector reads the source the way this reviewer validated
        st = _structure(imp)
        conn.structure_json = json.dumps({k: st[k] for k in REUSED_KEYS if k in st}, ensure_ascii=False)
        conn.last_status, conn.last_message = "success", json.dumps(summary(out))
    db.commit()
    return summary(out)


def summary(out: dict) -> dict:
    return {k: len(v) for k, v in out.items()}


def _naive(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=None) if dt is not None and dt.tzinfo else dt


def revert(db: Session, imp: ValueImport, actor: str) -> dict:
    """Undo an applied import: created values removed (unless edited since), aliases removed, fields restored."""
    if imp.status != "applied":
        raise ImportStateError(f"This import is {imp.status}.")
    out = imp._load(imp.result_json, {})
    limit = _naive(imp.applied_at) + timedelta(seconds=5)
    res = {"deleted": 0, "kept": [], "aliases_removed": 0, "restored": 0, "deactivated": 0}
    for vid in out.get("created", []):
        row = db.get(TagAllowedValue, vid)
        if row is None or row.import_id != imp.id:
            continue
        if _naive(row.updated_at) and _naive(row.updated_at) > limit:
            res["kept"].append(row.value)  # edited after the import: the reviewer's later work wins
            continue
        db.delete(row)
        res["deleted"] += 1
    for a in out.get("aliases", []):
        row = db.get(TagAllowedValue, a["id"])
        if row is not None and a["alias"] in row.aliases:
            row.aliases_json = json.dumps([x for x in row.aliases if x != a["alias"]], ensure_ascii=False)
            res["aliases_removed"] += 1
    for u in out.get("updates", []):
        row = db.get(TagAllowedValue, u["id"])
        if row is not None:
            for k, v in u["before"].items():
                setattr(row, k, v)
            res["restored"] += 1
    for vid in out.get("reactivated", []):
        row = db.get(TagAllowedValue, vid)
        if row is not None and row.is_active:
            row.is_active = False
            res["deactivated"] += 1
    imp.status, imp.reverted_at = "reverted", datetime.now(timezone.utc)
    db.commit()
    return res


RAW_KEYS = ("rows", "columns")


def to_dict(imp: ValueImport, with_structure: bool = True, with_raw: bool = True) -> dict:
    """`with_raw=False` hides the raw source rows (readers of a connector draft must not see the whole remote record)."""
    d = imp.dimension
    out = {
        "id": imp.id, "status": imp.status, "dimension": {"id": d.id, "key": d.key, "label": d.label,
                                                          "value_type": d.value_type, "case_policy": d.case_policy,
                                                          "pattern": d.pattern, "parent_key": d.parent_key,
                                                          "sensitive": bool(d.sensitive)},
        "source_kind": imp.source_kind, "source_name": imp.source_name, "connector_id": imp.connector_id,
        "stats": imp._load(imp.stats_json, {}),
        "created_by": imp.created_by, "applied_by": imp.applied_by,
        "created_at": imp.created_at.isoformat() if imp.created_at else None,
        "applied_at": imp.applied_at.isoformat() if imp.applied_at else None,
        "reverted_at": imp.reverted_at.isoformat() if imp.reverted_at else None,
        "result": summary(imp._load(imp.result_json, {})) if imp.status in ("applied", "reverted") else None,
    }
    if with_structure:
        st = _structure(imp)
        if not with_raw:
            st = {**st, **{k: [] for k in RAW_KEYS}}
        out["structure"] = st
    return out


def list_items(imp: ValueImport, status: str | None, decision: str | None, q: str, offset: int, limit: int) -> dict:
    items = _items(imp)
    if status:
        items = [i for i in items if i["status"] == status]
    if decision:
        items = [i for i in items if i["decision"] == decision]
    if q:
        ql = q.casefold()
        items = [i for i in items if ql in i["value"].casefold() or ql in (i["label"] or "").casefold()]
    return {"total": len(items), "items": items[offset: offset + limit]}
