"""Diff of a source table against a dimension's values. Pure: no I/O, no DB.

Never overwrite by default: only new values are created unless the reviewer decides otherwise.
"""
from __future__ import annotations

from collections import Counter

from ..rules_engine import AWS_MAX_VALUE_LEN, DimensionSpec, _type_ok
from .mapping import norm_key, transform
from .parse import Table

FIELDS = ("label", "description", "parent")

CHOICES = {
    "new": ["create", "skip"],
    "same": ["skip"],
    "variant": ["alias", "create", "skip"],
    "conflict": ["skip", "update"],
    "fill": ["skip", "update"],
    "inactive": ["skip", "reactivate"],
    "invalid": ["skip"],
}
DEFAULT = {"new": "create", "variant": "alias"}


def invalid_reason(dim: DimensionSpec, value: str) -> str | None:
    if len(value) > AWS_MAX_VALUE_LEN:
        return "too_long"
    if dim.case_policy == "lower" and value != value.lower():
        return "case"
    if dim.case_policy == "upper" and value != value.upper():
        return "case"
    if dim.value_type not in ("enum", "free", "regex") and not _type_ok(dim, value):
        return "type"
    if dim._regex and not dim._regex.fullmatch(value):
        return "pattern"
    return None


def _cell(row: list[str], i: int | None) -> str:
    return row[i].strip() if i is not None and i < len(row) else ""


def candidates(table: Table, mapping: dict, transforms: dict) -> list[dict]:
    """Rows → candidate values (transformed), source duplicates merged (first occurrence wins)."""
    first_line = 2 if table.header else 1
    by_value: dict[str, dict] = {}
    for n, row in enumerate(table.body):
        values = transform(_cell(row, mapping["value"]), transforms)
        single = len(values) == 1
        label = _cell(row, mapping.get("label")) if single else ""
        desc = _cell(row, mapping.get("description")) if single else ""
        parents = transform(_cell(row, mapping.get("parent")), transforms, split=False)
        alias_raw = _cell(row, mapping.get("aliases"))
        aliases = [a.strip() for a in alias_raw.replace(";", "|").replace(",", "|").split("|") if a.strip()]
        for v in values:
            item = by_value.get(v)
            src = {"label": label[:255], "description": desc[:2000], "parent": parents[0] if parents else ""}
            if item is None:
                by_value[v] = {"value": v, **src, "aliases": [a for a in aliases if a != v][:50],
                               "rows": [n + first_line], "warnings": []}
                continue
            item["rows"].append(n + first_line)
            if any(src[f] and item[f] and src[f] != item[f] for f in FIELDS) and "duplicate_diverges" not in item["warnings"]:
                item["warnings"].append("duplicate_diverges")
            for f in FIELDS:
                item[f] = item[f] or src[f]
            item["aliases"] = list(dict.fromkeys(item["aliases"] + [a for a in aliases if a != v]))[:50]
    return list(by_value.values())


def build(dim: DimensionSpec, cands: list[dict], existing: list[dict], parent_values: set[str] | None) -> list[dict]:
    """
    `existing`: [{id, value, label, description, parent, aliases, is_active}].
    `parent_values`: allowed parents (None = no hierarchy check).
    """
    exact = {e["value"]: e for e in existing}
    lower = {e["value"].casefold(): e for e in existing}
    loose: dict[str, dict] = {}
    alias_of: dict[str, dict] = {}
    for e in existing:
        loose.setdefault(norm_key(e["value"]), e)
        for a in e["aliases"]:
            alias_of.setdefault(a, e)
            loose.setdefault(norm_key(a), e)
    batch = {c["value"] for c in cands}
    items = []
    for c in cands:
        item = {**c, "key": c["value"], "target": None, "existing": None, "fields": {}, "reason": None}
        if c["parent"] and parent_values is not None and c["parent"] not in parent_values \
                and not (dim.parent_key is None and c["parent"] in batch):
            item["warnings"] = item["warnings"] + ["unknown_parent"]
        match = exact.get(c["value"])
        if match is None and dim.case_policy == "insensitive":
            match = lower.get(c["value"].casefold())
        if match is not None:
            item["target"] = match["value"]
            item["existing"] = {k: match[k] for k in ("label", "description", "parent", "aliases", "is_active")}
            if not match["is_active"]:
                status = "inactive"
            else:
                for f in FIELDS:
                    src, cur = c[f], match[f] or ""
                    if not src or src == cur or (f == "parent" and "unknown_parent" in item["warnings"]):
                        continue
                    item["fields"][f] = "fill" if not cur else "conflict"
                new_aliases = [a for a in c["aliases"] if a not in match["aliases"] and a != match["value"]]
                if new_aliases:
                    item["fields"]["aliases"] = "fill"
                    item["aliases"] = new_aliases
                kinds = set(item["fields"].values())
                status = "conflict" if "conflict" in kinds else "fill" if kinds else "same"
        elif c["value"] in alias_of:
            item["target"] = alias_of[c["value"]]["value"]
            status = "same"
        elif norm_key(c["value"]) in loose:
            item["target"] = loose[norm_key(c["value"])]["value"]
            status = "variant"
        else:
            item["reason"] = invalid_reason(dim, c["value"])
            status = "invalid" if item["reason"] else "new"
        item["status"] = status
        choices = list(CHOICES[status])
        if status == "variant" and invalid_reason(dim, c["value"]):
            choices.remove("create")
        item["choices"] = choices
        item["decision"] = DEFAULT.get(status, "skip")
        item["update_fields"] = []
        items.append(item)
    return items


def set_decision(item: dict, decision: str, update_fields: list[str] | None = None) -> bool:
    if decision not in item["choices"]:
        return False
    item["decision"] = decision
    if decision == "update":
        wanted = list(item["fields"]) if update_fields is None else [f for f in update_fields if f in item["fields"]]
        if not wanted:
            item["decision"] = "skip"
            return False
        item["update_fields"] = wanted
    else:
        item["update_fields"] = []
    return True


def stats(items: list[dict]) -> dict:
    status = Counter(i["status"] for i in items)
    decision = Counter(i["decision"] for i in items)
    return {"total": len(items), "status": dict(status), "decision": dict(decision),
            "updates": sum(len(i["update_fields"]) for i in items if i["decision"] == "update"),
            "warnings": sum(1 for i in items if i["warnings"])}
