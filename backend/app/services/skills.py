"""
Agent business skills — a business rule written in plain language, compiled (by the AI, reviewed by a human) into a
small declarative spec that the agent executes deterministically. Pure domain: no I/O, no code execution.

Spec:
  scope   [condition]  the rule applies when ALL match (empty = every resource of the agent scope)
  checks  [condition]  what must hold; a failing check is a violation (empty = the fixes define the expected state)
  fixes   [action]     ordered cascade per key: the first fix giving a value that satisfies the checks wins;
                       last_resort fixes (defaults) only apply when rules, neighbours and the AI found nothing
  severity, message, confidence, ai_guidance (instructions given to the LLM for violations without a fix)

condition: {field: tag|name|resource_type|service|region|account|arn, key (tag), op, value, values, ignore_case}
action:    {op: set|remove, key, source: const|tag|name|name_token|account_token|template, value, source_key, pattern,
            group, template, mapping: [{from, to}], default, transform: none|lower|upper, last_resort}
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field

from .rules_engine import AWS_MAX_VALUE_LEN, Taxonomy, compile_pattern, validate_tag_key, validate_value

FIELDS = ("tag", "name", "resource_type", "service", "region", "account", "arn")
OPS = ("exists", "missing", "empty", "not_empty", "equals", "not_equals", "in", "not_in", "matches", "not_matches",
       "contains", "starts_with", "ends_with", "glob")
SOURCES = ("const", "tag", "name", "name_token", "account_token", "template")
TRANSFORMS = ("none", "lower", "upper")
SEVERITIES = ("low", "medium", "high", "critical")
VALUE_OPS = {"equals", "not_equals", "matches", "not_matches", "contains", "starts_with", "ends_with", "glob"}
LIST_OPS = {"in", "not_in"}
MAX_ITEMS = 20
MAX_INPUT = 1024
_PLACEHOLDER = re.compile(r"\{(tag:[^{}]{1,128}|name|region|account|service|resource_type)\}")
_TOKENS = re.compile(r"[^a-z0-9]+")
# A quantified group that itself contains a quantifier, e.g. (a+)+ : catastrophic backtracking risk.
_NESTED_QUANTIFIER = re.compile(r"\([^()]*[+*][^()]*\)\s*(?:[+*]|\{\d*,)")


def _safe_pattern(pattern: str | None) -> re.Pattern | None:
    if pattern and _NESTED_QUANTIFIER.search(pattern):
        raise ValueError("nested quantifiers are not allowed")
    return compile_pattern(pattern)


class SkillError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class Subject:
    """What a skill sees of a resource."""
    resource_type: str
    service: str
    region: str
    account: str
    arn: str
    name: str
    tags: dict


@dataclass
class SkillHit:
    applies: bool
    violated: bool = False
    failed: list[str] = field(default_factory=list)  # human-readable failed checks
    keys: list[str] = field(default_factory=list)  # tag keys of the failed checks
    changes: list[dict] = field(default_factory=list)  # {op, key, from, to}
    resolves: bool = False  # the fixes make every check pass
    fallback: list[dict] = field(default_factory=list)  # last-resort values, used only if nothing else finds one


def _tag(tags: dict, key: str) -> tuple[str | None, str | None]:
    if key in tags:
        return key, tags[key]
    low = key.lower()
    for k, v in tags.items():
        if k.lower() == low:
            return k, v
    return None, None


@dataclass
class _Cond:
    field: str
    key: str | None
    op: str
    value: str | None
    values: tuple[str, ...]
    ignore_case: bool
    regex: re.Pattern | None

    def raw(self, s: Subject) -> tuple[bool, str | None]:
        """(present, value) of the inspected field."""
        if self.field == "tag":
            k, v = _tag(s.tags, self.key or "")
            return k is not None, v
        v = {"name": s.name, "resource_type": s.resource_type, "service": s.service, "region": s.region,
             "account": s.account, "arn": s.arn}[self.field]
        return bool(v), v

    def test(self, s: Subject, empty: frozenset[str]) -> bool:
        present, v = self.raw(s)
        v = (v or "")[:MAX_INPUT]
        blank = not v.strip() or v.strip().lower() in empty
        op = self.op
        if op == "exists":
            return present
        if op == "missing":
            return not present
        if op == "empty":
            return blank
        if op == "not_empty":
            return not blank
        if not present:
            # A missing value never satisfies a positive test, and always satisfies a negative one.
            return op in ("not_equals", "not_in", "not_matches")
        if op in ("matches", "not_matches"):
            hit = bool(self.regex.fullmatch(v))
            return hit if op == "matches" else not hit
        a = v.lower() if self.ignore_case else v
        norm = (lambda x: x.lower()) if self.ignore_case else (lambda x: x)
        if op in LIST_OPS:
            hit = a in {norm(x) for x in self.values}
            return hit if op == "in" else not hit
        b = norm(self.value or "")
        return {
            "equals": a == b, "not_equals": a != b, "contains": b in a, "starts_with": a.startswith(b),
            "ends_with": a.endswith(b), "glob": fnmatch.fnmatchcase(a, b),
        }[op]

    def describe(self) -> str:
        subject = f"tag {self.key}" if self.field == "tag" else self.field
        if self.op in LIST_OPS:
            return f"{subject} {self.op} [{', '.join(self.values)}]"
        if self.op in VALUE_OPS:
            return f"{subject} {self.op} '{self.value}'"
        return f"{subject} {self.op}"


@dataclass
class _Fix:
    op: str
    key: str
    source: str
    value: str | None
    source_key: str | None
    regex: re.Pattern | None
    group: int
    template: str | None
    mapping: dict[str, str]
    default: str | None
    transform: str
    last_resort: bool = False
    known: dict[str, str] = field(default_factory=dict)  # name_token without mapping: referential values/aliases

    def compute(self, s: Subject) -> str | None:
        if self.source == "const":
            out = self.value
        elif self.source == "tag":
            _k, out = _tag(s.tags, self.source_key or "")
        elif self.source == "name":
            m = self.regex.search((s.name or "")[:MAX_INPUT]) if s.name else None
            out = m.group(self.group) if m and self.group <= (self.regex.groups or 0) else None
        elif self.source in ("name_token", "account_token"):
            text = s.name if self.source == "name_token" else s.account
            table = {k.lower(): v for k, v in (self.mapping or self.known).items()}
            found = {table[t] for t in _TOKENS.split((text or "")[:MAX_INPUT].lower()) if t in table}
            # Two different values spelled in the name: ambiguous, better left to the AI.
            out = found.pop() if len(found) == 1 else None
            return self._finish(out if out is not None else self.default)
        else:
            out = _render(self.template or "", s)
        if out is not None and self.mapping:
            low = {k.lower(): v for k, v in self.mapping.items()}
            out = self.mapping.get(out, low.get(out.lower()))
        if out is None or not str(out).strip():
            out = self.default
        return self._finish(out)

    def _finish(self, out) -> str | None:
        if out is None:
            return None
        out = str(out).strip()
        if self.transform == "lower":
            out = out.lower()
        elif self.transform == "upper":
            out = out.upper()
        return out or None


def _render(template: str, s: Subject) -> str | None:
    missing = False

    def sub(m: re.Match) -> str:
        nonlocal missing
        name = m.group(1)
        if name.startswith("tag:"):
            _k, v = _tag(s.tags, name[4:])
        else:
            v = {"name": s.name, "region": s.region, "account": s.account, "service": s.service,
                 "resource_type": s.resource_type}[name]
        if not v:
            missing = True
            return ""
        return v

    out = _PLACEHOLDER.sub(sub, template)
    return None if missing else out


@dataclass
class CompiledSkill:
    id: str
    name: str
    scope: list[_Cond]
    checks: list[_Cond]
    fixes: list[_Fix]
    severity: str
    message: str
    confidence: float
    ai_guidance: str
    tax: Taxonomy | None = None
    empty: frozenset[str] = frozenset()

    @property
    def check_keys(self) -> list[str]:
        return list(dict.fromkeys(c.key for c in self.checks if c.field == "tag" and c.key))

    def _failed(self, s: Subject) -> list[_Cond]:
        return [c for c in self.checks if not c.test(s, self.empty)]

    def run(self, s: Subject) -> SkillHit:
        if not all(c.test(s, self.empty) for c in self.scope):
            return SkillHit(applies=False)
        failed = self._failed(s)
        changes = self._changes(s)
        if not self.checks:
            failed_txt = [f"tag {c['key']} should be '{c['to']}'" if c["op"] == "set" else f"tag {c['key']} should be removed"
                          for c in changes]
            return SkillHit(applies=True, violated=bool(changes), failed=failed_txt,
                            keys=[c["key"] for c in changes], changes=changes, resolves=bool(changes))
        if not failed:
            return SkillHit(applies=True)
        after = dict(s.tags)
        for c in changes:
            if c["op"] == "set":
                after[c["key"]] = c["to"]
            else:
                after.pop(c["key"], None)
        fixed = Subject(s.resource_type, s.service, s.region, s.account, s.arn, s.name, after)
        keys = list(dict.fromkeys(c.key for c in failed if c.field == "tag" and c.key))
        set_keys = {c["key"].lower() for c in changes}
        open_keys = {k.lower() for k in keys} - set_keys
        fallback = [c for c in self._changes(s, last_resort=True) if c["key"].lower() in open_keys]
        return SkillHit(applies=True, violated=True, failed=[c.describe() for c in failed], keys=keys,
                        changes=changes, resolves=bool(changes) and not self._failed(fixed), fallback=fallback)

    def _changes(self, s: Subject, last_resort: bool = False) -> list[dict]:
        """Fixes are an ordered cascade per key: the first one giving a value that satisfies the checks wins."""
        out = []
        decided: set[str] = set()
        for f in self.fixes:
            if f.last_resort != last_resort or f.key.lower() in decided:
                continue
            real, current = _tag(s.tags, f.key)
            if f.op == "remove":
                decided.add(f.key.lower())
                if real is not None:
                    out.append({"op": "remove", "key": real, "from": current, "to": None})
                continue
            value = f.compute(s)
            if value is None or len(value) > AWS_MAX_VALUE_LEN:
                continue
            if self.tax is not None:
                ok, value = validate_value(self.tax, f.key, value)
                if not ok:
                    continue
            if self.checks and not self.accepts(s, f.key, value):
                continue
            decided.add(f.key.lower())
            if current != value:
                out.append({"op": "set", "key": f.key, "from": current, "to": value})
        return out

    def accepts(self, s: Subject, key: str, value: str) -> bool:
        """Would setting key=value satisfy the checks on that key? (used to validate LLM answers)."""
        tags = dict(s.tags)
        real, _v = _tag(tags, key)
        tags[real or key] = value
        probe = Subject(s.resource_type, s.service, s.region, s.account, s.arn, s.name, tags)
        return not any(c.field == "tag" and (c.key or "").lower() == key.lower() for c in self._failed(probe))


def _str(v, limit: int = 256) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s[:limit] if s else None


def _compile_cond(raw: dict, where: str, errors: list[str]) -> _Cond | None:
    if not isinstance(raw, dict):
        errors.append(f"{where}: must be an object.")
        return None
    fld, op = raw.get("field"), raw.get("op")
    if fld not in FIELDS:
        errors.append(f"{where}: unknown field '{fld}' (allowed: {', '.join(FIELDS)}).")
        return None
    if op not in OPS:
        errors.append(f"{where}: unknown operator '{op}'.")
        return None
    key = _str(raw.get("key"), 128)
    if fld == "tag" and not key:
        errors.append(f"{where}: a tag condition needs a key.")
        return None
    value = _str(raw.get("value"))
    values = tuple(v for v in (_str(x) for x in (raw.get("values") or [])[:100]) if v)
    if op in VALUE_OPS and value is None:
        errors.append(f"{where}: operator '{op}' needs a value.")
        return None
    if op in LIST_OPS and not values:
        errors.append(f"{where}: operator '{op}' needs values.")
        return None
    if fld != "tag" and op in ("exists", "missing"):
        op = "not_empty" if op == "exists" else "empty"
    ignore_case = bool(raw.get("ignore_case", True))
    regex = None
    if op in ("matches", "not_matches"):
        try:
            regex = _safe_pattern(f"(?i:{value})" if ignore_case else value)
        except (re.error, ValueError) as e:
            errors.append(f"{where}: invalid regex ({e}).")
            return None
    return _Cond(fld, key if fld == "tag" else None, op, value, values, ignore_case, regex)


def _compile_fix(raw: dict, where: str, errors: list[str], tax: Taxonomy | None) -> _Fix | None:
    if not isinstance(raw, dict):
        errors.append(f"{where}: must be an object.")
        return None
    op = raw.get("op") or "set"
    key = _str(raw.get("key"), 128)
    if op not in ("set", "remove"):
        errors.append(f"{where}: op must be set or remove.")
        return None
    if not key or not validate_tag_key(key):
        errors.append(f"{where}: invalid tag key '{key}'.")
        return None
    source = raw.get("source") or "const"
    if source not in SOURCES:
        errors.append(f"{where}: unknown source '{source}'.")
        return None
    transform = raw.get("transform") or "none"
    if transform not in TRANSFORMS:
        errors.append(f"{where}: unknown transform '{transform}'.")
        return None
    mapping_raw = raw.get("mapping") or []
    if isinstance(mapping_raw, dict):
        mapping_raw = [{"from": k, "to": v} for k, v in mapping_raw.items()]
    mapping = {str(m.get("from")).strip(): str(m.get("to")).strip() for m in mapping_raw[:200]
               if isinstance(m, dict) and _str(m.get("from")) and _str(m.get("to"))}
    fix = _Fix(op, key, source, _str(raw.get("value")), _str(raw.get("source_key"), 128), None,
               int(raw.get("group") or 1), _str(raw.get("template")), mapping, _str(raw.get("default")), transform,
               bool(raw.get("last_resort")))
    if op == "remove":
        return fix
    if source == "const" and not fix.value:
        errors.append(f"{where}: a constant fix needs a value.")
    elif source in ("name_token", "account_token") and not mapping:
        dim = tax.dimension(key) if tax is not None else None
        if dim is None or not dim.values:
            errors.append(f"{where}: {source} needs a mapping (or a referential key with a list of values).")
        else:
            fix.known = {v.value.lower(): v.value for v in dim.values} | {a.lower(): v.value for v in dim.values for a in v.aliases}
    elif source == "tag" and not fix.source_key:
        errors.append(f"{where}: a tag-copy fix needs source_key.")
    elif source == "template" and (not fix.template or not _PLACEHOLDER.search(fix.template)):
        errors.append(f"{where}: a template needs placeholders like {{tag:Project}} or {{name}}.")
    elif source == "name":
        try:
            fix.regex = _safe_pattern(_str(raw.get("pattern"), 200))
        except (re.error, ValueError) as e:
            errors.append(f"{where}: invalid regex ({e}).")
            return None
        if fix.regex is None:
            errors.append(f"{where}: a name extraction needs a pattern.")
        elif fix.group > max(fix.regex.groups, 0) and fix.regex.groups:
            errors.append(f"{where}: group {fix.group} does not exist in the pattern.")
        elif not fix.regex.groups:
            fix.group = 0
    if tax is not None and tax.dimension(key) is not None:
        # Constants and mapped values must be valid referential values.
        for v in [fix.value] if source == "const" else list(mapping.values()) + ([fix.default] if fix.default else []):
            if v and not validate_value(tax, key, v)[0]:
                errors.append(f"{where}: '{v}' is not a valid value for {key} in the referential.")
    return fix


def compile_spec(spec: dict, *, skill_id: str = "", name: str = "", tax: Taxonomy | None = None) -> CompiledSkill:
    """Validate a spec and return an executable skill. Raises SkillError with every problem found."""
    errors: list[str] = []
    if not isinstance(spec, dict):
        raise SkillError(["The skill spec must be an object."])
    scope_raw, checks_raw, fixes_raw = spec.get("scope") or [], spec.get("checks") or [], spec.get("fixes") or []
    for label, items in (("scope", scope_raw), ("checks", checks_raw), ("fixes", fixes_raw)):
        if not isinstance(items, list) or len(items) > MAX_ITEMS:
            errors.append(f"{label}: at most {MAX_ITEMS} items.")
    if errors:
        raise SkillError(errors)
    scope = [c for i, x in enumerate(scope_raw) if (c := _compile_cond(x, f"scope[{i + 1}]", errors))]
    checks = [c for i, x in enumerate(checks_raw) if (c := _compile_cond(x, f"checks[{i + 1}]", errors))]
    fixes = [f for i, x in enumerate(fixes_raw) if (f := _compile_fix(x, f"fixes[{i + 1}]", errors, tax))]
    guidance = (_str(spec.get("ai_guidance"), 1000) or "")
    if not checks and not fixes:
        errors.append("A skill needs at least one check or one fix.")
    if not checks and any(f.last_resort for f in fixes):
        errors.append("A last-resort (default) fix needs a check telling when the value is missing or wrong.")
    severity = spec.get("severity") or "medium"
    if severity not in SEVERITIES:
        errors.append(f"Unknown severity '{severity}'.")
    try:
        confidence = float(spec.get("confidence", 0.9))
    except (TypeError, ValueError):
        confidence = -1
    if not 0.5 <= confidence <= 1:
        errors.append("confidence must be between 0.5 and 1.")
    if errors:
        raise SkillError(errors)
    return CompiledSkill(skill_id, name, scope, checks, fixes, severity, _str(spec.get("message"), 300) or name,
                         confidence, guidance, tax, tax._empty if tax is not None else frozenset())


def normalize_spec(spec: dict) -> dict:
    """Canonical, JSON-safe copy of a spec (unknown fields dropped)."""
    def cond(c: dict) -> dict:
        return {k: c.get(k) for k in ("field", "key", "op", "value", "values", "ignore_case") if c.get(k) not in (None, [], "")}

    def fix(f: dict) -> dict:
        out = {k: f.get(k) for k in ("op", "key", "source", "value", "source_key", "pattern", "group", "template",
                                       "default", "transform") if f.get(k) not in (None, "")}
        if f.get("last_resort"):
            out["last_resort"] = True
        m = f.get("mapping")
        if isinstance(m, dict):
            m = [{"from": k, "to": v} for k, v in m.items()]
        if m:
            out["mapping"] = [{"from": x.get("from"), "to": x.get("to")} for x in m if isinstance(x, dict)]
        return out

    return {
        "scope": [cond(c) for c in spec.get("scope") or [] if isinstance(c, dict)],
        "checks": [cond(c) for c in spec.get("checks") or [] if isinstance(c, dict)],
        "fixes": [fix(f) for f in spec.get("fixes") or [] if isinstance(f, dict)],
        "severity": spec.get("severity") or "medium", "message": (spec.get("message") or "")[:300],
        "confidence": spec.get("confidence", 0.9), "ai_guidance": (spec.get("ai_guidance") or "")[:1000],
    }
