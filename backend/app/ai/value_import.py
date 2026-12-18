"""AI reading of a value import: understand the raw data *for the chosen dimension*, pick the columns and the
declarative transforms. The model never writes values: its plan is validated, then applied deterministically and
reviewed by a human before anything is written."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from strands import Agent

from ..database import SessionLocal
from ..models.taxonomy import ValueImport
from ..services import value_stats
from ..services.value_import import mapping as mp
from ..services.value_import import service as vi
from ..services.value_import.parse import parse
from . import llm, redact
from .assist import BASE, _lang

SAMPLE_ROWS = 15
MAX_TABLES = 5
MAX_AI_COLUMNS = 40


class _Plan(BaseModel):
    table: str = Field(description="Name of the table that holds the values")
    header: bool | None = Field(default=None, description="Delimited text only: does the first row hold column names?")
    value_column: str = Field(description="Column whose cells hold the tag values for this dimension")
    label_column: str | None = Field(default=None, description="Column that labels the VALUE itself (not the row), else null")
    description_column: str | None = None
    parent_column: str | None = Field(default=None, description="Column holding the parent value (hierarchy), else null")
    aliases_column: str | None = None
    case: Literal["keep", "lower", "upper"] = "keep"
    split: str = Field(default="", max_length=8, description="Separator when one cell holds several values")
    extract_regex: str = Field(default="", max_length=120,
                               description="Python regex applied to each cell to keep only the value (one capture group max)")
    strip_prefix: str = Field(default="", max_length=16)
    strip_suffix: str = Field(default="", max_length=16)
    confidence: float = Field(ge=0, le=1)
    explanation: str = Field(max_length=700, description="2-4 sentences: what the data is, which column was chosen and why")
    warnings: list[str] = Field(default_factory=list, max_length=5)


def _cell(v: str) -> str:
    return redact.scrub(v)[:60].replace("\n", " ")


def _context(imp: ValueImport, db) -> tuple[str, list]:
    d = imp.dimension
    tables = parse(imp.raw_text, imp.source_name, as_list=False)[:MAX_TABLES]
    usage, _seen, _total = value_stats.collect(db, value_stats.dimension_keys(d))
    existing = [v.value for v in d.values if v.is_active][:40]
    dim = (f"key: {d.key}\nlabel: {d.label or '-'}\ndescription: {(d.description or '-')[:400]}\n"
           f"hint: {(d.ai_hint or '-')[:300]}\nvalue_type: {d.value_type}\ncase_policy: {d.case_policy}\n"
           f"pattern: {d.pattern or '-'}\nparent dimension: {d.parent_key or '-'}\n"
           f"existing allowed values (sample of {len(existing)} out of {len([v for v in d.values if v.is_active])}): "
           f"{', '.join(existing) or '-'}\n"
           f"values observed on AWS resources (value:count): "
           + (", ".join(f"{v}:{n}" for v, n in usage.most_common(40)) or "-"))
    parts = []
    for t in tables:
        rows = [t.names] + t.body[:SAMPLE_ROWS] if not t.header else [t.rows[0]] + t.body[:SAMPLE_ROWS]
        lines = "\n".join(" | ".join(_cell(c) for c in r[:MAX_AI_COLUMNS]) for r in rows)
        parts.append(f"### table: {_cell(t.name)} ({len(t.body)} rows, header detected: {t.header})\ncolumns: "
                     f"{' | '.join(_cell(n) for n in t.names[:MAX_AI_COLUMNS])}\n{lines}")
    return dim + "\n\n" + "\n\n".join(parts), tables


def analyze(import_id: str, actor: str, lang: str) -> None:
    with SessionLocal() as db:
        imp = db.get(ValueImport, import_id)
        if imp is None:
            raise LookupError("Import not found.")
        if imp.status != "draft":
            raise ValueError(f"This import is {imp.status}.")
        if imp.dimension.sensitive:
            raise PermissionError("Sensitive dimension: its data is never sent to the AI.")
        llm.ensure_budget(db, 4000)
        context, tables = _context(imp, db)
        key = imp.dimension.key
        model = llm.build_model(db, temperature=0.0, streaming=True)
    system = BASE.format(lang=_lang(lang)) + (
        f" A user wants to import allowed values for the AWS tag dimension '{key}' from raw data (a pasted list, a "
        "spreadsheet export, or an API JSON flattened into tables). Understand what the data describes and find where "
        f"the values of '{key}' are. A column named like the dimension, or whose cells match the existing / observed "
        "values, is a strong signal. Row identifiers (1, 2, 3…, UUIDs) are not tag values unless the dimension is "
        "about them. Only map a label/description/parent column if it describes the VALUE itself: when each row is "
        "another entity (an application, a project…) sharing the value, its name is NOT the label of the value. "
        "If values are embedded in a longer text (e.g. 'Billing - FIN'), use extract_regex. Respect the case_policy. "
        "Use exact column and table names from the data. The value lists above are samples: never claim that a value "
        "is missing or already present, Tagrail checks that against the full referential after your plan.")
    agent = Agent(model=model, system_prompt=system, tools=[], callback_handler=None)
    result = agent(f"<data>\n{redact.fence(context)}\n</data>", structured_output_model=_Plan)
    with SessionLocal() as db:
        llm.record(db, "value_import", llm.usage_from_result(result), actor)
    plan: _Plan | None = result.structured_output
    if plan is None:
        raise ValueError("The model returned no plan.")

    names = [t.name for t in tables]
    if plan.table not in names:
        raise ValueError(f"The model chose an unknown table ({plan.table[:60]}).")
    idx = names.index(plan.table)
    table = tables[idx]
    if plan.header is not None and table.meta.get("format") == "csv":
        table.header = plan.header
    cols = table.names

    def col(name: str | None) -> int | None:
        if not name:
            return None
        if name not in cols:
            raise ValueError(f"The model chose an unknown column ({name[:60]}).")
        return cols.index(name)

    mapping = {"value": col(plan.value_column), "label": col(plan.label_column), "parent": col(plan.parent_column),
               "description": col(plan.description_column), "aliases": col(plan.aliases_column)}
    transforms = {"case": plan.case, "split": plan.split, "extract": plan.extract_regex.strip(),
                  "strip_prefix": plan.strip_prefix, "strip_suffix": plan.strip_suffix, "collapse_spaces": True}
    mp.clean_transforms(transforms)  # raises on an unsafe regex
    ai = {"explanation": plan.explanation.strip(), "confidence": round(plan.confidence, 2),
          "warnings": [w[:200] for w in plan.warnings], "mapping": mapping, "transforms": transforms,
          "table": idx, "columns": {k: cols[v] for k, v in mapping.items() if v is not None}}
    with SessionLocal() as db:
        imp = db.get(ValueImport, import_id)
        body = {"table": idx, "mapping": mapping, "transforms": transforms, "ai": ai,
                "confidence": {k: ai["confidence"] for k, v in mapping.items() if v is not None}}
        if table.meta.get("format") == "csv":
            body["header"] = table.header
        vi.restructure(db, imp, body)
