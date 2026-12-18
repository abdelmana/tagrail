"""Infrastructure-as-code classification from tags: ordered rules, first match wins (pure except classify_all)."""
from __future__ import annotations

import fnmatch
from collections import Counter

from sqlalchemy.orm import Session

from ..models.inventory import Resource

OPS = ("exists", "equals", "matches")
RESULTS = ("iac", "manual")
MAX_RULES = 50

# Generic conventions only; company-specific tags are configured in Settings.
DEFAULT_RULES: tuple[dict, ...] = (
    {"key": "aws:cloudformation:stack-name", "op": "exists", "value": "", "result": "iac", "tool": "CloudFormation", "source_key": ""},
    {"key": "aws:servicecatalog:provisionedProductArn", "op": "exists", "value": "", "result": "iac", "tool": "Service Catalog", "source_key": ""},
    {"key": "ManagedBy", "op": "matches", "value": "*terraform*", "result": "iac", "tool": "Terraform", "source_key": ""},
    {"key": "ManagedBy", "op": "matches", "value": "*pulumi*", "result": "iac", "tool": "Pulumi", "source_key": ""},
    {"key": "Terraform", "op": "equals", "value": "true", "result": "iac", "tool": "Terraform", "source_key": ""},
)


def validate_rules(rules: list[dict]) -> list[dict]:
    if len(rules) > MAX_RULES:
        raise ValueError(f"At most {MAX_RULES} IaC rules.")
    out = []
    for r in rules:
        key = str(r.get("key") or "").strip()
        op = r.get("op") or "exists"
        result = r.get("result") or "iac"
        if not key or len(key) > 128:
            raise ValueError("Each IaC rule needs a tag key (1-128 chars).")
        if op not in OPS or result not in RESULTS:
            raise ValueError(f"Invalid IaC rule for '{key}'.")
        value = str(r.get("value") or "").strip()[:256]
        if op != "exists" and not value:
            raise ValueError(f"IaC rule '{key}': a value is required for '{op}'.")
        out.append({
            "key": key, "op": op, "value": value, "result": result,
            "tool": str(r.get("tool") or "").strip()[:64] if result == "iac" else "",
            "source_key": str(r.get("source_key") or "").strip()[:128],
        })
    return out


def _values(tags: dict[str, str], key: str) -> list[str]:
    if any(c in key for c in "*?["):
        k = key.lower()
        return [v for t, v in tags.items() if fnmatch.fnmatchcase(t.lower(), k)]
    if key in tags:
        return [tags[key]]
    k = key.lower()
    return [v for t, v in tags.items() if t.lower() == k]


def classify(tags: dict[str, str], rules: list[dict]) -> tuple[str | None, str | None, str | None]:
    """Return (managed_by, tool, source_url); managed_by None = undetermined."""
    for r in rules:
        values = _values(tags, r["key"])
        if not values:
            continue
        op, expected = r.get("op", "exists"), (r.get("value") or "").strip().lower()
        if op == "equals":
            hit = any((v or "").strip().lower() == expected for v in values)
        elif op == "matches":
            hit = any(fnmatch.fnmatchcase((v or "").strip().lower(), expected) for v in values)
        else:
            hit = True
        if not hit:
            continue
        source = None
        if r.get("source_key"):
            raw = next(iter(_values(tags, r["source_key"])), "") or ""
            # Only plain web links are rendered in the UI.
            if raw.lower().startswith(("https://", "http://")):
                source = raw[:512]
        result = r.get("result", "iac")
        return result, (r.get("tool") or None) if result == "iac" else None, source
    return None, None, None


def apply(res: Resource, rules: list[dict], tags: dict[str, str] | None = None) -> None:
    res.managed_by, res.iac_tool, res.iac_source = classify(tags if tags is not None else res.tags, rules)


def classify_all(db: Session, rules: list[dict], dry_run: bool = False) -> dict:
    """(Re)classify the live inventory; dry_run only counts."""
    states: Counter = Counter()
    tools: Counter = Counter()
    for res in db.query(Resource).filter(Resource.deleted_at.is_(None)).yield_per(1000):
        managed_by, tool, source = classify(res.tags, rules)
        states[managed_by or "unknown"] += 1
        if tool:
            tools[tool] += 1
        if not dry_run:
            res.managed_by, res.iac_tool, res.iac_source = managed_by, tool, source
    return {"iac": states["iac"], "manual": states["manual"], "unknown": states["unknown"],
            "tools": [{"tool": t, "count": c} for t, c in tools.most_common()]}
