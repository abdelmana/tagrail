"""Compact, token-frugal context for the LLM (plain text, not JSON)."""
from __future__ import annotations

from collections import Counter

from sqlalchemy.orm import Session

from ..models.taxonomy import TagDimension
from ..services import value_stats
from . import redact

MAX_VALUES = 150
FULL_VALUES = 1000
DESC_LEN = 90


def _short(text: str | None, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def active_dimensions(db: Session) -> list[TagDimension]:
    return db.query(TagDimension).filter(TagDimension.is_active.is_(True)) \
        .order_by(TagDimension.sort_order, TagDimension.key).all()


def sensitive_keys(dims: list[TagDimension]) -> set[str]:
    out = set()
    for d in dims:
        if d.sensitive:
            out |= {d.key.lower(), *(a.lower() for a in d.aliases)}
    return out


def dimension_block(d: TagDimension, usage: Counter | None = None, max_values: int = MAX_VALUES) -> str:
    fmt = d.value_type + (f" /{d.pattern}/" if d.pattern else "") + ("" if d.case_policy == "exact" else f", case {d.case_policy}")
    head = f"### {d.key}{f' ({d.label})' if d.label and d.label != d.key else ''} — {'required' if d.required else 'optional'} — {fmt}"
    lines = [head]
    if d.description:
        lines.append(f"Purpose: {_short(d.description, 240)}")
    if d.ai_hint:
        lines.append(f"Hint: {_short(d.ai_hint, 240)}")
    if d.sensitive:
        lines.append("Sensitive: values hidden, never propose a value.")
        return "\n".join(lines)
    values = [v for v in d.values if v.is_active]
    if values:
        usage = usage or Counter()
        values.sort(key=lambda v: -usage.get(v.value, 0))
        shown = values[:max_values]
        closed = "closed list, use one of" if d.value_type == "enum" else "known values, prefer one of"
        lines.append(f"Values ({closed}; {len(shown)}/{len(values)} shown, most used first):")
        for v in shown:
            desc = _short(v.description or v.label, DESC_LEN)
            parent = f" [parent {d.parent_key}={v.parent_value}]" if v.parent_value and d.parent_key else ""
            lines.append(f"- {v.value}{': ' + desc if desc else ''}{parent}")
    return "\n".join(lines)


def taxonomy_digest(db: Session, dims: list[TagDimension], max_values: int = MAX_VALUES,
                    full_keys: set[str] | None = None) -> str:
    """full_keys: dimensions listed with every value (the ones the LLM has to fill), the others are truncated."""
    blocks = []
    for d in dims:
        counts, _seen, _total = value_stats.collect(db, value_stats.dimension_keys(d))
        limit = FULL_VALUES if full_keys is not None and d.key.lower() in full_keys else max_values
        blocks.append(dimension_block(d, counts, limit))
    return "\n\n".join(blocks)


def resource_block(ref: str, res, account: tuple[str, str | None] | None, keys: list[str],
                   hints: dict[str, list[tuple[str, float]]], sensitive: set[str], max_tags: int = 25,
                   rules: list[str] | None = None, related: list[dict] | None = None) -> str:
    acct_name, env_hint = account or ("", None)
    tags = redact.tags(res.tags, sensitive)
    tag_txt = "; ".join(f"{k}={_short(v, 80)}" for k, v in list(tags.items())[:max_tags]) or "none"
    lines = [
        f"[{ref}] type={res.resource_type} region={res.region} account=\"{_short(redact.scrub(acct_name or ''), 60)}\""
        + (f" env_hint={redact.scrub(env_hint)}" if env_hint else "") + f" name=\"{_short(redact.scrub(res.name or ''), 120)}\"",
        f"  tags: {tag_txt}",
        f"  to fill: {', '.join(keys)}",
    ]
    hint_txt = [f"{k} → " + ", ".join(f"{redact.scrub(v)} ({s})" for v, s in h) for k, h in hints.items() if k in keys and h]
    if hint_txt:
        lines.append("  neighbour hints: " + " | ".join(hint_txt))
    for r in related or []:
        shown = redact.tags(r["tags"], sensitive)
        tags_txt = "; ".join(f"{k}={_short(v, 60)}" for k, v in list(shown.items())[:15]) or "no tags"
        kind = r["type"].replace("AWS::", "")
        lines.append(f"  linked: {_short(r['rel'], 40)} {kind} \"{_short(redact.scrub(r['name']), 60)}\" → {tags_txt}")
    if rules:
        lines.append("  breaks business rules: " + ", ".join(rules))
    return redact.fence("\n".join(lines))
