"""Statistics on tag values actually present in the inventory (observed values, format preview, completeness)."""
from __future__ import annotations

import json
import threading
from collections import Counter, defaultdict

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models.inventory import Resource
from ..models.taxonomy import TagDimension
from .rules_engine import DimensionSpec, ValueSpec, check_value

DESCRIBED_THRESHOLD = 0.8

_LOCK = threading.Lock()
_BUILD_LOCK = threading.Lock()
_INDEX: dict = {"version": None, "values": {}, "resources": 0}


def _version(db: Session) -> tuple:
    return tuple(db.query(func.count(Resource.id), func.max(Resource.last_seen_at), func.max(Resource.status_changed_at))
                 .filter(Resource.deleted_at.is_(None)).one())


def tag_index(db: Session) -> tuple[dict[str, Counter], int]:
    """exact tag key -> Counter(values) over the live inventory; rebuilt only when the inventory changes."""
    version = _version(db)
    with _LOCK:
        if _INDEX["version"] == version:
            return _INDEX["values"], _INDEX["resources"]
    # Concurrent requests wait for a single rebuild instead of each parsing the whole inventory.
    with _BUILD_LOCK:
        with _LOCK:
            if _INDEX["version"] == version:
                return _INDEX["values"], _INDEX["resources"]
        values: dict[str, Counter] = defaultdict(Counter)
        total = 0
        for (raw,) in db.query(Resource.tags_json).filter(Resource.deleted_at.is_(None)).yield_per(2000):
            try:
                tags = json.loads(raw or "{}")
            except ValueError:
                continue
            total += 1
            for k, v in tags.items():
                values[k][v] += 1
        with _LOCK:
            _INDEX.update(version=version, values=dict(values), resources=total)
            return _INDEX["values"], total


def invalidate_index() -> None:
    with _LOCK:
        _INDEX["version"] = None


def collect(db: Session, keys: set[str], account_id: str | None = None) -> tuple[Counter, Counter, int]:
    """Merged value counts for the given keys (case-insensitive), on the whole inventory or one account."""
    wanted = {k.lower() for k in keys}
    if account_id:
        index: dict[str, Counter] = defaultdict(Counter)
        for (raw,) in db.query(Resource.tags_json).filter(Resource.deleted_at.is_(None), Resource.account_id == account_id) \
                .yield_per(2000):
            try:
                tags = json.loads(raw or "{}")
            except ValueError:
                continue
            for k, v in tags.items():
                if k.lower() in wanted:
                    index[k][v] += 1
    else:
        index, _ = tag_index(db)
    values: Counter = Counter()
    seen: Counter = Counter()
    for k, counts in index.items():
        if k.lower() in wanted:
            values.update(counts)
            seen[k] = sum(counts.values())
    return values, seen, sum(seen.values())


def dimension_keys(dim: TagDimension) -> set[str]:
    return {dim.key, *dim.aliases}


def classify(dim: TagDimension | None, values: Counter, limit: int) -> list[dict]:
    allowed = {v.value: v for v in dim.values if v.is_active} if dim else {}
    allowed_lower = {k.lower(): k for k in allowed}
    alias_of = {a.lower(): v.value for v in allowed.values() for a in v.aliases}
    ignored = set(dim.ignored_values) if dim else set()
    items = []
    for value, n in values.most_common(limit):
        if value in allowed:
            status, target = "allowed", value
        elif value.lower() in allowed_lower:
            status, target = "case", allowed_lower[value.lower()]
        elif value.lower() in alias_of:
            status, target = "alias", alias_of[value.lower()]
        elif value in ignored:
            status, target = "ignored", None
        else:
            status, target = "unknown", None
        items.append({"value": value, "count": n, "status": status, "maps_to": target})
    return items


def format_preview(values: Counter, value_type: str, pattern: str | None, case_policy: str,
                   allowed: list[str] | None = None, limit: int = 100) -> dict:
    spec = DimensionSpec(key="preview", value_type=value_type, pattern=pattern or None, case_policy=case_policy,
                         values=[ValueSpec(v) for v in (allowed or [])])
    passed = failed = 0
    fails: Counter = Counter()
    for value, n in values.items():
        ok, _code, fix, _kind = check_value(spec, value)
        if ok:
            passed += n
        else:
            failed += n
            fails[value] += n
    return {
        "resources_pass": passed, "resources_fail": failed, "distinct_fail": len(fails),
        "samples_fail": [{"value": v, "count": c} for v, c in fails.most_common(limit)],
    }


def completeness(db: Session) -> list[dict]:
    """Per-dimension completeness indicators, computed with a single pass on the inventory."""
    dims = db.query(TagDimension).all()
    out = []
    for d in dims:
        counts, _seen, total = collect(db, dimension_keys(d))
        active = [v for v in d.values if v.is_active]
        described = sum(1 for v in active if (v.description or "").strip())
        if d.value_type == "enum":
            items = classify(d, counts, len(counts))
            conform = sum(i["count"] for i in items if i["status"] in ("allowed", "case", "alias"))
            unknown = sum(1 for i in items if i["status"] == "unknown")
        else:
            prev = format_preview(counts, d.value_type, d.pattern, d.case_policy)
            conform, unknown = prev["resources_pass"], prev["distinct_fail"]
        has_description = len((d.description or "").strip()) >= 10
        format_defined = d.value_type != "free" or bool(d.pattern)
        values_ok = (described / len(active) >= DESCRIBED_THRESHOLD) if active else d.value_type != "enum"
        coverage = round(100 * conform / total, 1) if total else None
        out.append({
            "dimension_id": d.id, "has_description": has_description, "format_defined": format_defined,
            "values_total": len(active), "values_described": described, "values_ok": values_ok,
            "resources_with_key": total, "resources_conform": conform, "coverage_pct": coverage,
            "unknown_distinct": unknown,
            "score": int(has_description) + int(format_defined) + int(values_ok) + int(coverage is not None and coverage >= 95),
        })
    return out
