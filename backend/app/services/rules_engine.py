"""
Pure tag-compliance engine (no I/O).

Input : a compiled Taxonomy + resource type ("service:type") + tags dict.
Output: Evaluation (compliant, score 0-100, violations) and deterministic fixes.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import uuid as _uuid
from dataclasses import asdict, dataclass, field
from datetime import date

SEVERITY_WEIGHT = {"low": 1, "medium": 2, "high": 3, "critical": 5}
VALUE_TYPES = {"enum", "free", "regex", "email", "url", "number", "date", "uuid"}
CASE_POLICIES = {"exact", "lower", "upper", "insensitive"}
RULE_KINDS = {"requires", "equals", "forbidden_value", "conditional_values"}
# strict: any deviation is non-compliant | presence: a non-empty value is enough, deviations become warnings
# | info: never blocks compliance, everything is a warning.
ENFORCEMENTS = {"strict", "presence", "info"}
DEFAULT_EMPTY_VALUES = ("na", "n/a", "none", "null", "-", "tbd", "todo")

AWS_MAX_KEY_LEN = 128
AWS_MAX_VALUE_LEN = 256
AWS_MAX_TAGS = 50
MAX_PATTERN_LEN = 512

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)

# Confidence of deterministic fixes, by violation code.
FIX_CONFIDENCE = {
    "case_mismatch": 0.99,
    "key_alias": 0.97,
    "value_alias": 0.95,
    "rule_equals": 0.95,
    "derived": 0.92,
    "hierarchy_parent": 0.9,
    "default": 0.8,
}


@dataclass(frozen=True)
class ValueSpec:
    value: str
    label: str = ""
    parent: str | None = None
    aliases: tuple[str, ...] = ()


@dataclass
class DimensionSpec:
    key: str
    label: str = ""
    required: bool = True
    severity: str = "medium"
    value_type: str = "free"
    pattern: str | None = None
    case_policy: str = "exact"
    aliases: list[str] = field(default_factory=list)
    applies_to: list[str] = field(default_factory=list)
    default_value: str | None = None
    derive_from: str | None = None
    parent_key: str | None = None
    ai_hint: str = ""
    enforcement: str = "strict"
    values: list[ValueSpec] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._exact = {v.value: v for v in self.values}
        self._lower = {v.value.lower(): v for v in self.values}
        self._alias = {a.lower(): v for v in self.values for a in v.aliases}
        self._key_aliases = {a.lower() for a in self.aliases} | {self.key.lower()}
        self._regex = compile_pattern(self.pattern)

    def value_spec(self, value: str) -> ValueSpec | None:
        return self._exact.get(value) or self._lower.get(value.lower())

    def matches_key(self, candidate: str) -> bool:
        return candidate.lower() in self._key_aliases


@dataclass
class RuleSpec:
    id: str
    name: str
    kind: str
    severity: str = "medium"
    config: dict = field(default_factory=dict)
    applies_to: list[str] = field(default_factory=list)


@dataclass
class Taxonomy:
    dimensions: list[DimensionSpec]
    rules: list[RuleSpec] = field(default_factory=list)
    empty_values: tuple[str, ...] = DEFAULT_EMPTY_VALUES

    def __post_init__(self) -> None:
        self._by_key = {d.key: d for d in self.dimensions}
        self._empty = frozenset(v.strip().lower() for v in self.empty_values)

    def dimension(self, key: str) -> DimensionSpec | None:
        return self._by_key.get(key)

    @property
    def version(self) -> str:
        payload = json.dumps(
            {"d": [asdict(d) for d in self.dimensions], "r": [asdict(r) for r in self.rules], "e": sorted(self._empty)},
            sort_keys=True, default=str,
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:16]


@dataclass
class Violation:
    code: str
    key: str
    severity: str
    message: str
    current: str | None = None
    expected: list[str] | None = None
    fix: str | None = None
    fix_kind: str | None = None
    rule: str | None = None

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass
class Evaluation:
    compliant: bool
    score: int
    violations: list[Violation]
    warnings: list[Violation] = field(default_factory=list)  # deviations tolerated by the dimension's enforcement

    def to_dict(self) -> dict:
        return {"compliant": self.compliant, "score": self.score, "violations": [v.to_dict() for v in self.violations],
                "warnings": [v.to_dict() for v in self.warnings]}


# ── Helpers ────────────────────────────────────────────────────────────────

def compile_pattern(pattern: str | None) -> re.Pattern | None:
    if not pattern:
        return None
    if len(pattern) > MAX_PATTERN_LEN:
        raise ValueError(f"Pattern longer than {MAX_PATTERN_LEN} characters.")
    return re.compile(pattern)


def matches_type(patterns: list[str], resource_type: str) -> bool:
    if not patterns:
        return True
    rt = resource_type.lower()
    return any(fnmatch.fnmatchcase(rt, p.lower()) for p in patterns)


def _apply_case(dim: DimensionSpec, value: str) -> str:
    if dim.case_policy == "lower":
        return value.lower()
    if dim.case_policy == "upper":
        return value.upper()
    return value


def _type_ok(dim: DimensionSpec, value: str) -> bool:
    t = dim.value_type
    if t == "email":
        return bool(_EMAIL_RE.match(value))
    if t == "url":
        return bool(_URL_RE.match(value))
    if t == "number":
        try:
            float(value)
            return True
        except ValueError:
            return False
    if t == "date":
        try:
            date.fromisoformat(value)
            return True
        except ValueError:
            return False
    if t == "uuid":
        try:
            _uuid.UUID(value)
            return True
        except ValueError:
            return False
    return True


def check_value(dim: DimensionSpec, raw: str, empty: frozenset[str] = frozenset()) -> tuple[bool, str | None, str | None, str | None]:
    """Return (ok, violation_code, fix_value, fix_kind). `empty`: lower-cased placeholders that count as no value."""
    value = (raw or "").strip()
    if not value or (value.lower() in empty and value not in dim._exact):
        return False, "empty_value", None, None
    if len(value) > AWS_MAX_VALUE_LEN:
        return False, "invalid_value", None, None

    if dim.value_type == "enum":
        if value in dim._exact:
            return True, None, None, None
        spec = dim._lower.get(value.lower())
        if spec:
            if dim.case_policy == "insensitive":
                return True, None, None, None
            return False, "case_mismatch", spec.value, "case_mismatch"
        spec = dim._alias.get(value.lower())
        if spec:
            return False, "invalid_value", spec.value, "value_alias"
        return False, "invalid_value", None, None

    if value not in dim._exact:
        spec = dim._alias.get(value.lower())
        if spec:
            return False, "invalid_value", spec.value, "value_alias"

    normalized = _apply_case(dim, value)
    if dim.case_policy in ("lower", "upper") and normalized != value:
        if _type_ok(dim, normalized) and (not dim._regex or dim._regex.fullmatch(normalized)):
            return False, "case_mismatch", normalized, "case_mismatch"
        return False, "case_mismatch", None, None

    target = value.lower() if dim.case_policy == "insensitive" else value
    if not _type_ok(dim, target):
        return False, "invalid_value", None, None
    if dim._regex and not dim._regex.fullmatch(value):
        return False, "pattern_mismatch", None, None
    return True, None, None, None


def validate_value(tax: Taxonomy, key: str, value: str) -> tuple[bool, str]:
    """Validate a proposed value (AI / manual). Returns (ok, normalized_value)."""
    dim = tax.dimension(key)
    value = (value or "").strip()
    if not value or len(value) > AWS_MAX_VALUE_LEN:
        return False, value
    if dim is None:
        return True, value
    ok, _code, fix, _kind = check_value(dim, value, tax._empty)
    if ok:
        return True, value
    if fix is not None:
        return True, fix
    return False, value


def validate_tag_key(key: str) -> bool:
    return bool(key) and len(key) <= AWS_MAX_KEY_LEN and not key.lower().startswith("aws:")


def _resolve_key(tags: dict[str, str], dim: DimensionSpec) -> tuple[str | None, str | None]:
    if dim.key in tags:
        return dim.key, tags[dim.key]
    for k, v in tags.items():
        if dim.matches_key(k):
            return k, v
    return None, None


def _cond_matches(cond: dict, values: dict[str, str]) -> bool:
    key = cond.get("key")
    if not key:
        return False
    current = values.get(key)
    if cond.get("exists") is True:
        return current is not None
    if current is None:
        return False
    allowed = [str(v).lower() for v in cond.get("in", [])]
    return current.lower() in allowed if allowed else True


# ── Evaluation ─────────────────────────────────────────────────────────────

def evaluate(
    tax: Taxonomy,
    resource_type: str,
    tags: dict[str, str],
    ignored_prefixes: tuple[str, ...] | list[str] = ("aws:",),
) -> Evaluation:
    prefixes = tuple(ignored_prefixes)
    user_tags = {k: v for k, v in tags.items() if not (prefixes and k.startswith(prefixes))}
    violations: list[Violation] = []
    warnings: list[Violation] = []
    total_w = 0
    failed_w = 0
    resolved: dict[str, str] = {}

    applicable = [d for d in tax.dimensions if matches_type(d.applies_to, resource_type)]

    for dim in applicable:
        w = SEVERITY_WEIGHT.get(dim.severity, 2)
        mode = dim.enforcement if dim.enforcement in ENFORCEMENTS else "strict"
        found_key, raw = _resolve_key(user_tags, dim)
        if found_key is None:
            if dim.required:
                v = Violation("missing", dim.key, dim.severity, f"Tag '{dim.key}' is missing.")
                if mode == "info":
                    warnings.append(v)
                else:
                    total_w += w
                    failed_w += w
                    violations.append(v)
            continue

        total_w += w
        failed = False
        ok, code, fix, fix_kind = check_value(dim, raw or "", tax._empty)
        # presence: a real (non-placeholder) value is enough; info: nothing blocks.
        tolerated = mode == "info" or (mode == "presence" and code != "empty_value")
        effective = raw or ""
        if not ok:
            expected = [v.value for v in dim.values[:25]] if dim.value_type == "enum" else None
            v = Violation(
                code or "invalid_value", dim.key, dim.severity,
                f"Value '{raw}' is not valid for '{dim.key}'.",
                current=raw, expected=expected, fix=fix, fix_kind=fix_kind,
            )
            if tolerated:
                warnings.append(v)
            else:
                failed = True
                violations.append(v)
            if fix is not None:
                effective = fix
        if found_key != dim.key:
            v = Violation(
                "key_alias", dim.key, dim.severity,
                f"Tag key '{found_key}' should be '{dim.key}'.",
                current=found_key, fix=effective if (ok or fix) else None, fix_kind="key_alias",
            )
            if mode == "strict":
                failed = True
                violations.append(v)
            else:
                warnings.append(v)
        if ok or fix is not None or tolerated:
            resolved[dim.key] = effective
        if failed:
            failed_w += w

    # Hierarchy: child value must belong to the parent's value.
    for dim in applicable:
        if not dim.parent_key or dim.key not in resolved:
            continue
        spec = dim.value_spec(resolved[dim.key])
        parent_val = resolved.get(dim.parent_key)
        if spec and spec.parent and parent_val is not None and spec.parent.lower() != parent_val.lower():
            siblings = [v.value for v in dim.values if (v.parent or "").lower() == parent_val.lower()][:25]
            v = Violation(
                "hierarchy_mismatch", dim.key, dim.severity,
                f"'{dim.key}={spec.value}' belongs to '{dim.parent_key}={spec.parent}', not '{parent_val}'.",
                current=resolved[dim.key], expected=siblings or None,
            )
            if dim.enforcement in ("presence", "info"):
                warnings.append(v)
                continue
            w = SEVERITY_WEIGHT.get(dim.severity, 2)
            total_w += w
            failed_w += w
            violations.append(v)

    # Cross-tag rules.
    for rule in tax.rules:
        if not matches_type(rule.applies_to, resource_type):
            continue
        w = SEVERITY_WEIGHT.get(rule.severity, 2)
        cfg = rule.config or {}
        found: list[Violation] = []
        if rule.kind == "requires" and _cond_matches(cfg.get("if", {}), resolved | user_tags):
            for k in cfg.get("then_required", []):
                if not (resolved.get(k) or user_tags.get(k)):
                    found.append(Violation("rule_requires", k, rule.severity, f"{rule.name}: '{k}' is required.", rule=rule.name))
        elif rule.kind == "equals":
            left, right = cfg.get("left"), cfg.get("right")
            lv = resolved.get(left) or user_tags.get(left)
            rv = resolved.get(right) or user_tags.get(right)
            if left and rv and lv != rv:
                found.append(Violation(
                    "rule_equals", left, rule.severity, f"{rule.name}: '{left}' must equal '{right}'.",
                    current=lv, fix=rv, fix_kind="rule_equals", rule=rule.name,
                ))
        elif rule.kind == "forbidden_value":
            k = cfg.get("key")
            v = resolved.get(k) or user_tags.get(k)
            if v is not None and v.lower() in {str(x).lower() for x in cfg.get("values", [])}:
                found.append(Violation("forbidden_value", k, rule.severity, f"{rule.name}: '{v}' is forbidden.", current=v, rule=rule.name))
        elif rule.kind == "conditional_values" and _cond_matches(cfg.get("if", {}), resolved | user_tags):
            k = cfg.get("key")
            allowed = [str(x) for x in cfg.get("allowed", [])]
            v = resolved.get(k) or user_tags.get(k)
            if v is None or v.lower() not in {a.lower() for a in allowed}:
                found.append(Violation(
                    "rule_conditional", k, rule.severity, f"{rule.name}: '{k}' must be one of {allowed}.",
                    current=v, expected=allowed, rule=rule.name,
                ))
        if rule.kind in RULE_KINDS:
            total_w += w
            if found:
                failed_w += w
                violations.extend(found)

    # Fixes for missing tags: derive_from > hierarchy parent > default.
    for v in violations + warnings:
        if v.code not in ("missing", "rule_requires") or v.fix is not None:
            continue
        dim = tax.dimension(v.key)
        if dim is None:
            continue
        if dim.derive_from and resolved.get(dim.derive_from):
            v.fix, v.fix_kind = resolved[dim.derive_from], "derived"
            continue
        parent_fix = _parent_from_children(tax, dim, resolved)
        if parent_fix:
            v.fix, v.fix_kind = parent_fix, "hierarchy_parent"
            continue
        if dim.default_value:
            v.fix, v.fix_kind = dim.default_value, "default"

    score = 100 if total_w == 0 else max(0, round(100 * (1 - failed_w / total_w)))
    return Evaluation(compliant=not violations, score=score, violations=violations, warnings=warnings)


def _parent_from_children(tax: Taxonomy, parent_dim: DimensionSpec, resolved: dict[str, str]) -> str | None:
    for child in tax.dimensions:
        if child.parent_key != parent_dim.key or child.key not in resolved:
            continue
        spec = child.value_spec(resolved[child.key])
        if spec and spec.parent:
            return spec.parent
    return None


def deterministic_changes(tags: dict[str, str], evaluation: Evaluation) -> list[dict]:
    """Turn fixable violations and warnings into tag changes (op=set|remove)."""
    changes: dict[str, dict] = {}
    removals: dict[str, dict] = {}
    for v in evaluation.violations + evaluation.warnings:
        if v.fix is None or not v.fix_kind:
            continue
        conf = FIX_CONFIDENCE.get(v.fix_kind, 0.8)
        prev = changes.get(v.key)
        if prev is None or conf > prev["confidence"]:
            changes[v.key] = {
                "op": "set", "key": v.key, "from": tags.get(v.key), "to": v.fix,
                "reason": v.message, "confidence": conf, "source": "rule", "kind": v.fix_kind,
            }
        if v.fix_kind == "key_alias" and v.current and v.current != v.key:
            removals[v.current] = {
                "op": "remove", "key": v.current, "from": tags.get(v.current), "to": None,
                "reason": f"Replaced by canonical key '{v.key}'.", "confidence": conf, "source": "rule", "kind": "key_alias",
            }
    return list(changes.values()) + list(removals.values())


def apply_changes(tags: dict[str, str], changes: list[dict]) -> dict[str, str]:
    out = dict(tags)
    for c in changes:
        if c.get("op") == "remove":
            out.pop(c["key"], None)
        else:
            out[c["key"]] = c["to"]
    return out


def inverse_changes(changes: list[dict]) -> list[dict]:
    inv = []
    for c in changes:
        if c.get("from") is None:
            inv.append({"op": "remove", "key": c["key"], "from": c.get("to"), "to": None})
        else:
            inv.append({"op": "set", "key": c["key"], "from": c.get("to"), "to": c["from"]})
    return inv


# ── ARN helpers ────────────────────────────────────────────────────────────

_DEFAULT_TYPES = {"s3": "bucket", "sns": "topic", "sqs": "queue"}


def parse_arn(arn: str) -> dict:
    parts = arn.split(":", 5)
    if len(parts) < 6 or parts[0] != "arn":
        return {"service": "", "region": "", "account": "", "type": "", "id": arn}
    service, region, account, resource = parts[2], parts[3], parts[4], parts[5].lstrip("/")
    # First separator wins: "log-group:/aws/x" and "secret:app/x" are typed log-group and secret.
    cut = min((i for i in (resource.find("/"), resource.find(":")) if i > 0), default=-1)
    if cut > 0:
        rtype, rid = resource[:cut], resource[cut + 1:]
    else:
        rtype, rid = _DEFAULT_TYPES.get(service, service), resource
    return {"service": service, "region": region, "account": account, "type": f"{service}:{rtype.lower()}", "id": rid}
