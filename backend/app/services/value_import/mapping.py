"""Column → role mapping (heuristics) and declarative transforms. Pure: no I/O, no DB."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from .parse import Table, _norm_header

ROLES = ("value", "label", "parent", "description", "aliases")

_SYNONYMS = {
    "value": {"value", "valeur", "code", "key", "cle", "clé", "slug", "tag", "tag_value", "short_name", "acronym",
              "acronyme", "trigramme"},
    "label": {"label", "libelle", "libellé", "name", "nom", "title", "titre", "display", "displayname", "display_name",
              "full_name", "long_name"},
    "parent": {"parent", "parent_code", "parent_value", "parent_id"},
    "description": {"description", "desc", "commentaire", "comment", "comments", "details", "notes", "note"},
    "aliases": {"alias", "aliases", "synonymes", "synonyms", "synonym", "other_names", "variants"},
}

DEFAULT_TRANSFORMS = {"collapse_spaces": True, "case": "keep", "split": "", "strip_prefix": "", "strip_suffix": "",
                      "extract": ""}
_NESTED_QUANTIFIER = re.compile(r"\)\s*[+*?{]")  # proposed extraction regexes may not quantify groups (ReDoS)
_INT = re.compile(r"\d{1,9}")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


@dataclass
class DimContext:
    """What the heuristics know about the target dimension (all values compared with norm_key)."""
    names: set[str] = field(default_factory=set)  # dimension key + key aliases
    value_type: str = "free"
    existing: set[str] = field(default_factory=set)
    observed: set[str] = field(default_factory=set)  # values seen on resources for this tag
    parents: set[str] = field(default_factory=set)


def norm_key(v: str) -> str:
    """Loose identity used to spot variants: case, spaces, '-' vs '_'."""
    return re.sub(r"[\s_\-]+", "_", v.strip().casefold())


def safe_regex(pattern: str) -> re.Pattern | None:
    """Compile a short extraction regex; reject nested quantifiers (ReDoS) and more than one capture group."""
    pattern = (pattern or "").strip()
    if not pattern:
        return None
    if len(pattern) > 120 or _NESTED_QUANTIFIER.search(pattern):
        raise ValueError("Extraction pattern too complex.")
    try:
        rx = re.compile(pattern)
    except re.error as e:
        raise ValueError(f"Invalid extraction pattern: {e}") from None
    if rx.groups > 1:
        raise ValueError("Extraction pattern: at most one capture group.")
    return rx


def default_transforms(case_policy: str) -> dict:
    return DEFAULT_TRANSFORMS | {"case": {"lower": "lower", "upper": "upper"}.get(case_policy, "keep")}


def clean_transforms(raw: dict | None, case_policy: str = "exact") -> dict:
    t = default_transforms(case_policy) | {k: v for k, v in (raw or {}).items() if k in DEFAULT_TRANSFORMS}
    t["collapse_spaces"] = bool(t["collapse_spaces"])
    t["case"] = t["case"] if t["case"] in ("keep", "lower", "upper") else "keep"
    for k in ("split", "strip_prefix", "strip_suffix"):
        t[k] = str(t[k] or "")[:16]
    t["extract"] = str(t["extract"] or "")[:120]
    safe_regex(t["extract"])
    return t


def transform(raw: str, t: dict, split: bool = True) -> list[str]:
    """One source cell → zero, one or several values."""
    rx = safe_regex(t.get("extract", "")) if split else None
    parts = raw.split(t["split"]) if split and t.get("split") else [raw]
    out = []
    for p in parts:
        v = p.strip()
        if t.get("collapse_spaces"):
            v = re.sub(r"\s+", " ", v)
        if rx is not None:
            m = rx.search(v[:512])
            v = (m.group(1) if rx.groups else m.group(0)).strip() if m else ""
        if t.get("strip_prefix") and v.startswith(t["strip_prefix"]):
            v = v[len(t["strip_prefix"]):].strip()
        if t.get("strip_suffix") and v.endswith(t["strip_suffix"]):
            v = v[: -len(t["strip_suffix"])].strip()
        if t.get("case") == "lower":
            v = v.lower()
        elif t.get("case") == "upper":
            v = v.upper()
        if v:
            out.append(v)
    return out


def _column(table: Table, i: int, limit: int = 2000) -> list[str]:
    return [r[i] for r in table.body[:limit] if i < len(r) and r[i]]


def _leaf(name: str) -> str:
    return _norm_header(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name.split(".")[-1]))  # shortName → short_name


def _name_role(name: str) -> str | None:
    n = _leaf(name)
    for role in ROLES:
        if n in _SYNONYMS[role]:
            return role
    return None


def _depends_on(table: Table, value_col: int, col: int) -> float:
    """Share of values whose rows all carry the same non-empty cell in `col` (is `col` a property of the value?)."""
    seen: dict[str, set[str]] = defaultdict(set)
    for r in table.body[:2000]:
        v = r[value_col].strip() if value_col < len(r) else ""
        c = r[col].strip() if col < len(r) else ""
        if v and c:
            seen[v].add(c)
    if not seen:
        return 0.0
    return sum(1 for s in seen.values() if len(s) == 1) / len(seen)


def guess(table: Table, dim: DimContext | None = None) -> tuple[dict, dict]:
    """Return (mapping role → column index | None, confidence role → 0..1)."""
    dim = dim or DimContext()
    names = table.names
    n = len(names)
    mapping: dict = {r: None for r in ROLES}
    conf: dict = {r: 0.0 for r in ROLES}
    if n == 0:
        return mapping, conf
    known = dim.existing | dim.observed
    dim_names = {norm_key(x) for x in dim.names}
    named = table.header or table.meta.get("format") == "json"
    stats = []
    for i in range(n):
        col = _column(table, i)
        total = max(1, len(col))
        sample = col[:500]
        stats.append({
            "filled": len(col) / max(1, len(table.body[:2000])),
            "unique": len(set(col)) / total,
            "overlap": sum(1 for v in col if norm_key(v) in known) / total if known else 0.0,
            "parent_overlap": sum(1 for v in col if v in dim.parents) / total if dim.parents else 0.0,
            "spaces": sum(1 for v in col if " " in v) / total,
            "avg_len": sum(len(v) for v in col) / total,
            "ints": sum(1 for v in sample if _INT.fullmatch(v)) / max(1, len(sample)),
            "uuids": sum(1 for v in sample if _UUID.fullmatch(v)) / max(1, len(sample)),
            "role": _name_role(names[i]) if named else None,
            "is_dim": named and norm_key(_leaf(names[i])) in dim_names,
        })

    def score_value(s: dict) -> float:
        score = ((1.0 if s["is_dim"] else 0) + (0.5 if s["role"] == "value" else 0.15 if s["role"] == "label" else 0)
                 + 0.6 * s["overlap"] + 0.15 * s["unique"] + 0.15 * s["filled"] + (0.1 if s["avg_len"] <= 40 else 0)
                 - 0.15 * s["spaces"] - (0.3 if s["role"] in ("description", "parent", "aliases") else 0))
        if dim.value_type != "number" and s["ints"] > 0.9:
            score -= 0.5  # row ids (1, 2, 3…) are rarely tag values
        if dim.value_type != "uuid" and s["uuids"] > 0.9:
            score -= 0.5
        return score

    if n == 1:
        mapping["value"], conf["value"] = 0, 0.95
        return mapping, conf
    best = max(range(n), key=lambda i: score_value(stats[i]))
    mapping["value"] = best
    conf["value"] = round(min(0.99, max(0.3, score_value(stats[best]))), 2)

    used = {best}
    for role in ("label", "description", "parent", "aliases"):
        cands = [i for i in range(n) if i not in used and stats[i]["role"] == role]
        pick, c = (cands[0], 0.85) if cands else (None, 0.0)
        if pick is None and role == "label":
            cands = [i for i in range(n) if i not in used and stats[i]["role"] is None and stats[i]["filled"] > 0.5
                     and stats[i]["avg_len"] <= 80 and stats[i]["unique"] > 0.6 and not stats[i]["is_dim"]]
            pick, c = (cands[0], 0.45) if cands else (None, 0.0)
        if pick is None and role == "description":
            cands = [i for i in range(n) if i not in used and stats[i]["role"] is None and stats[i]["avg_len"] > 40]
            pick, c = (cands[0], 0.4) if cands else (None, 0.0)
        if pick is None and role == "parent":
            cands = [i for i in range(n) if i not in used and stats[i]["parent_overlap"] > 0.5]
            pick, c = (cands[0], 0.6) if cands else (None, 0.0)
        # A label / description / parent must describe the value, not the row: one value → one cell content.
        if pick is not None and role != "aliases" and _depends_on(table, best, pick) < 0.9:
            pick, c = None, 0.0
        if pick is not None:
            mapping[role], conf[role] = pick, c
            used.add(pick)
    return mapping, conf


def clean_mapping(raw: dict | None, width: int) -> dict:
    out: dict = {}
    for role in ROLES:
        v = (raw or {}).get(role)
        out[role] = v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < width else None
    if out["value"] is None:
        raise ValueError("Choose the column that holds the values.")
    return out
