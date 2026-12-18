"""Turn any pasted text / file into candidate tables (columns + rows of strings). Pure: no I/O, no DB."""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field

MAX_ROWS = 20000
MAX_COLUMNS = 200
_DELIMITERS = ("\t", ";", ",", "|")
_LIST_SPLIT = re.compile(r"[\r\n,;\t|]+")


@dataclass
class Table:
    """A candidate table. `rows` include the first line; `header` says whether it holds column names."""
    name: str
    columns: list[str]
    rows: list[list[str]]
    header: bool = False
    meta: dict = field(default_factory=dict)

    @property
    def body(self) -> list[list[str]]:
        return self.rows[1:] if self.header else self.rows

    @property
    def names(self) -> list[str]:
        if self.header and self.rows:
            return [c or f"col{i + 1}" for i, c in enumerate(self.rows[0])]
        return self.columns


def decode(raw: bytes) -> tuple[str, str]:
    """Bytes → text. Excel exports are often cp1252: try UTF-8 first, latin-1 never fails."""
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1"


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, tuple)):
        return "|".join(_cell(x) for x in v if not isinstance(x, (dict, list)))
    if isinstance(v, dict):
        return ""
    return str(v).strip()


# ── JSON ─────────────────────────────────────────────────────────────────────

def _flatten(obj: dict, prefix: str = "", depth: int = 0, out: dict | None = None) -> dict:
    out = {} if out is None else out
    for k, v in obj.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and depth < 2:
            _flatten(v, key + ".", depth + 1, out)
        else:
            out[key] = v
    return out


def _json_tables(data) -> list[Table]:
    """Every array in the document is a candidate: arrays of scalars (one column) or of objects (flattened)."""
    found: list[Table] = []

    def walk(node, path: str, depth: int) -> None:
        if depth > 20 or len(found) >= 50:
            return
        if isinstance(node, list):
            scalars = [x for x in node if isinstance(x, (str, int, float)) and not isinstance(x, bool)]
            objects = [x for x in node if isinstance(x, dict)]
            if scalars and len(scalars) >= len(objects):
                found.append(Table(path or "$", ["value"], [[_cell(x)] for x in scalars[:MAX_ROWS]],
                                   meta={"path": path or "$", "count": len(scalars)}))
            elif objects:
                flat = [_flatten(o) for o in objects[:MAX_ROWS]]
                cols: list[str] = []
                for f in flat:
                    for k in f:
                        if k not in cols and len(cols) < MAX_COLUMNS:
                            cols.append(k)
                rows = [[_cell(f.get(c)) for c in cols] for f in flat]
                found.append(Table(path or "$", cols, rows, meta={"path": path or "$", "count": len(objects)}))
            for i, x in enumerate(node[:200]):
                if isinstance(x, (dict, list)):
                    walk(x, f"{path}[{i}]" if isinstance(x, list) else f"{path}[]", depth + 1)
        elif isinstance(node, dict):
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    walk(v, f"{path}.{k}" if path else k, depth + 1)

    walk(data, "", 0)
    if not found and isinstance(data, dict):  # {"prod": "Production", ...}: a key → label map
        rows = [[str(k), _cell(v)] for k, v in data.items() if not isinstance(v, (dict, list))]
        if rows:
            found.append(Table("$", ["key", "value"], rows[:MAX_ROWS], meta={"path": "$", "count": len(rows)}))
    # Nested arrays reached through every element ("items[].children") are duplicates: keep the first by path.
    seen: set[str] = set()
    unique = []
    for t in found:
        if t.name not in seen:
            seen.add(t.name)
            unique.append(t)
    return sorted(unique, key=lambda t: (-len(t.rows) * max(1, min(len(t.columns), 4)), t.name))


# ── Delimited text ───────────────────────────────────────────────────────────

def _delimited(text: str) -> tuple[str, list[list[str]]] | None:
    """A real table: same number (>1) of fields on ≥ 80 % of the non-empty lines."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    best: tuple[float, int, str] | None = None
    for d in _DELIMITERS:
        counts = [len(next(csv.reader([ln], delimiter=d))) for ln in lines[:200]]
        if not counts:
            continue
        mode = max(set(counts), key=counts.count)
        share = counts.count(mode) / len(counts)
        if mode > 1 and share >= 0.8 and (best is None or (share, mode) > best[:2]):
            best = (share, mode, d)
    if best is None:
        return None
    reader = csv.reader(io.StringIO(text), delimiter=best[2])
    rows = [[c.strip() for c in r[:MAX_COLUMNS]] for r in reader if any(c.strip() for c in r)]
    width = max(len(r) for r in rows)
    return best[2], [r + [""] * (width - len(r)) for r in rows[:MAX_ROWS + 1]]


_HEADER_WORDS = {
    "value", "values", "valeur", "valeurs", "code", "key", "cle", "clé", "id", "name", "nom", "label", "libelle",
    "libellé", "title", "titre", "description", "desc", "parent", "alias", "aliases", "synonymes", "synonyms",
    "display", "displayname", "display_name", "commentaire", "comment",
}


def _norm_header(c: str) -> str:
    return re.sub(r"[\s\-]+", "_", c.strip().lower())


def looks_like_header(rows: list[list[str]]) -> bool:
    if len(rows) < 2:
        return False
    first = rows[0]
    cells = [c for c in first if c]
    if not cells or len(set(cells)) != len(cells):
        return False
    if any(_norm_header(c) in _HEADER_WORDS for c in cells):
        return True
    if len(first) < 2 or len(cells) != len(first) or any(re.fullmatch(r"[\d.,\s-]+", c) for c in cells):
        return False
    # Column names do not reappear in their column.
    return all(all(r[i] != c for r in rows[1:50] if i < len(r)) for i, c in enumerate(first))


def parse(text: str, filename: str | None = None, as_list: bool = False) -> list[Table]:
    """Return candidate tables, best first. `as_list` forces a plain list. Raises ValueError when nothing usable is found."""
    text = (text or "").replace("\x00", "")
    stripped = text.strip()
    if not stripped:
        raise ValueError("The source is empty.")
    is_json = not as_list and ((filename or "").lower().endswith(".json") or stripped[0] in "[{")
    if is_json:
        try:
            data = json.loads(stripped)
        except ValueError as e:
            if (filename or "").lower().endswith(".json"):
                raise ValueError(f"Invalid JSON: {e}") from None
        else:
            tables = _json_tables(data)
            if not tables:
                raise ValueError("No list of values found in this JSON.")
            for t in tables:
                t.meta["format"] = "json"
            return tables

    table = None if as_list else _delimited(text)
    if table:
        delim, rows = table
        t = Table("table", [f"col{i + 1}" for i in range(len(rows[0]))], rows, header=looks_like_header(rows),
                  meta={"format": "csv", "delimiter": delim, "count": len(rows)})
        return [t]

    # A plain list: values separated by new lines, commas, semicolons, tabs or pipes, in any mix.
    values = [v.strip() for v in _LIST_SPLIT.split(text) if v.strip()]
    rows = [[v] for v in values[:MAX_ROWS + 1]]
    t = Table("list", ["value"], rows, header=looks_like_header(rows) and _norm_header(rows[0][0]) in _HEADER_WORDS,
              meta={"format": "list", "count": len(values)})
    return [t]
