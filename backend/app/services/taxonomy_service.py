"""Taxonomy persistence: ORM ⇄ engine specs, import/export, starter templates."""
from __future__ import annotations

import csv
import io
import json

from sqlalchemy.orm import Session

from ..models.taxonomy import TagAllowedValue, TagDimension, TagRule
from .rules_engine import (
    CASE_POLICIES, ENFORCEMENTS, RULE_KINDS, SEVERITY_WEIGHT, VALUE_TYPES,
    DimensionSpec, RuleSpec, Taxonomy, ValueSpec, compile_pattern, validate_tag_key,
)
from .settings_service import get_platform_settings

MAX_VALUES_PER_DIMENSION = 20000


def rule_keys(kind: str, cfg: dict) -> set[str]:
    """Tag keys a cross-tag rule reads or writes."""
    keys = {(cfg.get("if") or {}).get("key"), cfg.get("key"), cfg.get("left"), cfg.get("right")}
    keys |= set(cfg.get("then_required") or [])
    return {k for k in keys if k}


def load_taxonomy(db: Session) -> Taxonomy:
    all_dims = db.query(TagDimension).order_by(TagDimension.sort_order, TagDimension.key).all()
    dims = [d for d in all_dims if d.is_active]
    inactive = {d.key for d in all_dims if not d.is_active}
    specs = []
    for d in dims:
        values = [
            ValueSpec(v.value, v.label, v.parent_value, tuple(v.aliases))
            for v in d.values if v.is_active
        ]
        enforcement = d.enforcement if d.enforcement in ENFORCEMENTS else "strict"
        try:
            specs.append(DimensionSpec(
                key=d.key, label=d.label, required=d.required, severity=d.severity,
                value_type=d.value_type, pattern=d.pattern, case_policy=d.case_policy,
                aliases=d.aliases, applies_to=d.applies_to, default_value=d.default_value,
                derive_from=d.derive_from, parent_key=d.parent_key if d.parent_key not in inactive else None,
                ai_hint=d.ai_hint, enforcement=enforcement, values=values,
            ))
        except Exception:  # noqa: BLE001 — a broken regex must not take the whole engine down
            specs.append(DimensionSpec(key=d.key, label=d.label, required=d.required, severity=d.severity,
                                       enforcement=enforcement, values=values))
    # A deactivated dimension is out of scope everywhere, including the cross-tag rules that use it.
    rules = [
        RuleSpec(r.id, r.name, r.kind, r.severity, r.config, r.applies_to)
        for r in db.query(TagRule).filter(TagRule.is_active.is_(True)).all()
        if not (rule_keys(r.kind, r.config) & inactive)
    ]
    empty = tuple(get_platform_settings(db).empty_values)
    return Taxonomy(specs, rules, empty)


# ── Validation of user input ───────────────────────────────────────────────

def validate_dimension_payload(p: dict) -> None:
    if not validate_tag_key(p.get("key", "")):
        raise ValueError("Invalid tag key (1-128 chars, must not start with 'aws:').")
    if p.get("severity", "medium") not in SEVERITY_WEIGHT:
        raise ValueError("Invalid severity.")
    if p.get("value_type", "free") not in VALUE_TYPES:
        raise ValueError("Invalid value_type.")
    if p.get("case_policy", "exact") not in CASE_POLICIES:
        raise ValueError("Invalid case_policy.")
    if (p.get("enforcement") or "strict") not in ENFORCEMENTS:
        raise ValueError("Invalid enforcement.")
    try:
        compile_pattern(p.get("pattern"))
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Invalid pattern: {e}") from e


def validate_rule_payload(p: dict) -> None:
    if p.get("kind") not in RULE_KINDS:
        raise ValueError(f"kind must be one of {sorted(RULE_KINDS)}.")
    if p.get("severity", "medium") not in SEVERITY_WEIGHT:
        raise ValueError("Invalid severity.")
    cfg = p.get("config") or {}
    if not isinstance(cfg, dict):
        raise ValueError("config must be an object.")
    kind = p["kind"]
    if kind == "requires" and not cfg.get("then_required"):
        raise ValueError("requires: 'then_required' is mandatory.")
    if kind == "equals" and not (cfg.get("left") and cfg.get("right")):
        raise ValueError("equals: 'left' and 'right' are mandatory.")
    if kind in ("forbidden_value", "conditional_values") and not cfg.get("key"):
        raise ValueError(f"{kind}: 'key' is mandatory.")


# ── Serialization ──────────────────────────────────────────────────────────

def dimension_to_dict(d: TagDimension, with_values: bool = True) -> dict:
    out = {
        "id": d.id, "key": d.key, "label": d.label, "description": d.description,
        "required": d.required, "severity": d.severity, "value_type": d.value_type,
        "pattern": d.pattern, "case_policy": d.case_policy, "aliases": d.aliases,
        "applies_to": d.applies_to, "default_value": d.default_value, "derive_from": d.derive_from,
        "parent_key": d.parent_key, "ai_hint": d.ai_hint, "sort_order": d.sort_order, "sensitive": bool(d.sensitive),
        "enforcement": d.enforcement or "strict",
        "is_active": d.is_active, "value_count": len(d.values), "ignored_values": d.ignored_values,
    }
    if with_values:
        out["values"] = [value_to_dict(v) for v in d.values]
    return out


def value_to_dict(v: TagAllowedValue) -> dict:
    return {
        "id": v.id, "value": v.value, "label": v.label, "description": v.description,
        "parent": v.parent_value, "aliases": v.aliases, "metadata": v.meta,
        "is_active": v.is_active, "source": v.source,
    }


def rule_to_dict(r: TagRule) -> dict:
    return {
        "id": r.id, "name": r.name, "description": r.description, "kind": r.kind,
        "severity": r.severity, "config": r.config, "applies_to": r.applies_to, "is_active": r.is_active,
    }


def export_taxonomy(db: Session) -> dict:
    dims = db.query(TagDimension).order_by(TagDimension.sort_order, TagDimension.key).all()
    rules = db.query(TagRule).order_by(TagRule.name).all()
    return {
        "version": 1,
        "dimensions": [
            {k: v for k, v in dimension_to_dict(d).items() if k not in ("id", "value_count")}
            | {"values": [
                {"value": v.value, "label": v.label, "description": v.description, "aliases": v.aliases, "parent": v.parent_value}
                for v in d.values if v.is_active
            ]}
            for d in dims
        ],
        "rules": [{k: v for k, v in rule_to_dict(r).items() if k != "id"} for r in rules],
    }


# ── Import ─────────────────────────────────────────────────────────────────

_DIM_FIELDS = ("label", "description", "required", "severity", "value_type", "case_policy", "ai_hint", "sort_order", "is_active",
               "sensitive", "enforcement")
_DIM_NULLABLE = ("pattern", "default_value", "derive_from", "parent_key")
MAX_IGNORED_VALUES = 500


def upsert_dimension(db: Session, p: dict) -> TagDimension:
    validate_dimension_payload(p)
    dim = db.query(TagDimension).filter(TagDimension.key == p["key"]).first()
    if dim is None:
        dim = TagDimension(key=p["key"])
        db.add(dim)
    for f in _DIM_FIELDS:
        if f in p and p[f] is not None:
            setattr(dim, f, p[f])
    for f in _DIM_NULLABLE:
        if f in p:
            setattr(dim, f, (str(p[f]).strip() or None) if p[f] is not None else None)
    if "aliases" in p:
        dim.aliases_json = json.dumps([str(a) for a in p.get("aliases") or []])
    if "applies_to" in p:
        dim.applies_to_json = json.dumps([str(a) for a in p.get("applies_to") or []])
    if "ignored_values" in p and p["ignored_values"] is not None:
        dim.ignored_values_json = json.dumps(list(dict.fromkeys(str(v) for v in p["ignored_values"]))[:MAX_IGNORED_VALUES])
    db.flush()
    return dim


def upsert_values(db: Session, dim: TagDimension, items: list[dict], source: str, mode: str = "merge") -> dict:
    if len(items) > MAX_VALUES_PER_DIMENSION:
        raise ValueError(f"Too many values (max {MAX_VALUES_PER_DIMENSION}).")
    existing = {v.value: v for v in db.query(TagAllowedValue).filter(TagAllowedValue.dimension_id == dim.id)}
    seen: set[str] = set()
    created = updated = 0
    for i, item in enumerate(items):
        value = str(item.get("value", "")).strip()
        if not value or len(value) > 256 or value in seen:
            continue
        seen.add(value)
        row = existing.get(value)
        if row is None:
            row = TagAllowedValue(dimension_id=dim.id, value=value, source=source)
            db.add(row)
            created += 1
        else:
            updated += 1
        row.label = str(item.get("label") or row.label or "")[:255]
        if item.get("description") is not None:
            row.description = str(item["description"])
        if "parent" in item:
            row.parent_value = (str(item["parent"]).strip() or None) if item["parent"] is not None else None
        if "aliases" in item:
            row.aliases_json = json.dumps([str(a) for a in item.get("aliases") or []])
        if "metadata" in item and isinstance(item["metadata"], dict):
            row.metadata_json = json.dumps(item["metadata"])
        row.is_active = True
        row.sort_order = int(item.get("sort_order", i))
    deactivated = 0
    if mode == "replace":
        for value, row in existing.items():
            if value not in seen and row.is_active:
                row.is_active = False
                deactivated += 1
    db.flush()
    return {"created": created, "updated": updated, "deactivated": deactivated}


def import_taxonomy(db: Session, payload: dict, mode: str = "merge") -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("dimensions", []), list):
        raise ValueError("Expected an object with a 'dimensions' array.")
    stats = {"dimensions": 0, "values_created": 0, "values_updated": 0, "values_deactivated": 0, "rules": 0}
    for p in payload.get("dimensions", []):
        dim = upsert_dimension(db, p)
        stats["dimensions"] += 1
        if p.get("values") is not None:
            s = upsert_values(db, dim, p["values"], source="import", mode=mode)
            stats["values_created"] += s["created"]
            stats["values_updated"] += s["updated"]
            stats["values_deactivated"] += s["deactivated"]
    for r in payload.get("rules", []) or []:
        validate_rule_payload(r)
        row = db.query(TagRule).filter(TagRule.name == r.get("name")).first() or TagRule(name=r.get("name") or r["kind"])
        row.kind = r["kind"]
        row.severity = r.get("severity", "medium")
        row.description = r.get("description", "")
        row.config_json = json.dumps(r.get("config") or {})
        row.applies_to_json = json.dumps(r.get("applies_to") or [])
        row.is_active = r.get("is_active", True)
        db.add(row)
        stats["rules"] += 1
    db.commit()
    return stats


def import_values_csv(db: Session, text: str, mode: str = "merge") -> dict:
    """CSV columns: dimension,value,label,parent."""
    reader = csv.DictReader(io.StringIO(text))
    by_dim: dict[str, list[dict]] = {}
    for row in reader:
        key = (row.get("dimension") or "").strip()
        if key:
            by_dim.setdefault(key, []).append({
                "value": row.get("value"), "label": row.get("label") or "", "parent": row.get("parent") or None,
            })
    stats: dict[str, dict] = {}
    for key, items in by_dim.items():
        dim = db.query(TagDimension).filter(TagDimension.key == key).first()
        if dim is None:
            stats[key] = {"error": "unknown dimension"}
            continue
        stats[key] = upsert_values(db, dim, items, source="import", mode=mode)
    db.commit()
    return stats


# ── Starter templates (generic, industry-agnostic) ─────────────────────────

TEMPLATES: dict[str, dict] = {
    "aws-baseline": {
        "name": "AWS baseline",
        "description": "Environment, Owner, Application, CostCenter — recommended minimum from AWS tagging best practices.",
        "dimensions": [
            {"key": "Environment", "label": "Environment", "required": True, "severity": "high", "value_type": "enum",
             "case_policy": "lower", "aliases": ["env", "environment", "Env", "ENV", "stage"],
             "ai_hint": "Infer from resource name, account name or VPC (prod/prd, staging/stg, dev, test).",
             "values": [
                 {"value": "prod", "label": "Production", "aliases": ["prd", "production", "live"]},
                 {"value": "staging", "label": "Staging", "aliases": ["stg", "preprod", "uat"]},
                 {"value": "dev", "label": "Development", "aliases": ["development", "develop"]},
                 {"value": "test", "label": "Test", "aliases": ["qa", "tst"]},
                 {"value": "sandbox", "label": "Sandbox", "aliases": ["sbx", "poc", "lab"]},
             ]},
            {"key": "Owner", "label": "Owner", "required": True, "severity": "high", "value_type": "email",
             "case_policy": "lower", "aliases": ["owner", "OWNER", "contact", "Contact"],
             "ai_hint": "Team or person email accountable for the resource."},
            {"key": "Application", "label": "Application", "required": True, "severity": "high", "value_type": "free",
             "aliases": ["application", "app", "App", "Service"],
             "ai_hint": "Business application name; reuse the value of sibling resources in the same stack."},
            {"key": "CostCenter", "label": "Cost center", "required": True, "severity": "critical", "value_type": "free",
             "aliases": ["costcenter", "cost-center", "cost_center", "CostCentre"]},
        ],
        "rules": [
            {"name": "No placeholder owner", "kind": "forbidden_value", "severity": "medium",
             "config": {"key": "Owner", "values": ["tbd", "todo", "unknown", "none", "n/a", "test@test.com"]}},
        ],
    },
    "finops": {
        "name": "FinOps",
        "description": "Cost allocation: BusinessUnit, Project, CostCenter, BillingContact.",
        "dimensions": [
            {"key": "BusinessUnit", "label": "Business unit", "required": True, "severity": "high", "value_type": "free",
             "aliases": ["bu", "BU", "business-unit"]},
            {"key": "Project", "label": "Project", "required": True, "severity": "medium", "value_type": "free",
             "aliases": ["project", "PROJECT"]},
            {"key": "CostCenter", "label": "Cost center", "required": True, "severity": "critical", "value_type": "free",
             "aliases": ["costcenter", "cost-center", "cost_center"]},
            {"key": "BillingContact", "label": "Billing contact", "required": False, "severity": "low",
             "value_type": "email", "case_policy": "lower"},
        ],
        "rules": [],
    },
    "security": {
        "name": "Security & data",
        "description": "DataClassification and Compliance scope for data stores; backups for production.",
        "dimensions": [
            {"key": "DataClassification", "label": "Data classification", "required": True, "severity": "critical",
             "value_type": "enum", "case_policy": "lower",
             "applies_to": ["s3:*", "rds:*", "dynamodb:*", "elasticfilesystem:*", "redshift:*", "es:*"],
             "values": [{"value": "public"}, {"value": "internal"}, {"value": "confidential"}, {"value": "restricted"}]},
            {"key": "Compliance", "label": "Compliance scope", "required": False, "severity": "medium",
             "value_type": "enum", "values": [{"value": "none"}, {"value": "pci"}, {"value": "hipaa"}, {"value": "gdpr"}]},
            {"key": "Backup", "label": "Backup policy", "required": False, "severity": "medium", "value_type": "enum",
             "case_policy": "lower", "values": [{"value": "none"}, {"value": "daily"}, {"value": "weekly"}]},
        ],
        "rules": [
            {"name": "Restricted data must declare compliance scope", "kind": "requires", "severity": "high",
             "config": {"if": {"key": "DataClassification", "in": ["restricted", "confidential"]}, "then_required": ["Compliance"]}},
        ],
    },
}
