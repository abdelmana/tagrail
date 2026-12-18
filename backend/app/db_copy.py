"""One-off copy of the SQLite database into PostgreSQL.

    DATABASE_URL=postgresql+psycopg2://... python -m app.db_copy --source sqlite:////app/data/tagrail.db [--check] [--replace]

The target (DATABASE_URL) is brought to the head revision first; the source must be at the same revision. Rows are
copied table by table in foreign-key order and counted on both sides. The source is only read. A target that already
holds rows is refused unless --replace (its tables are emptied first). --check only reports what PostgreSQL would
refuse (values longer than their VARCHAR, NUL characters, orphan foreign keys) and writes nothing.
The backend must be stopped while copying: rows written to SQLite after the copy would be lost.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

import sqlalchemy as sa

from .database import Base, engine as target
from .migrate import load_models, run_migrations

BATCH = 1000


def _revision(conn) -> str | None:
    if not sa.inspect(conn).has_table("alembic_version"):
        return None
    return conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()


def _tables() -> list[sa.Table]:
    load_models()
    return list(Base.metadata.sorted_tables)


def _row(table: sa.Table, row) -> dict:
    """SQLite gives naive datetimes (stored as UTC): make them aware for timestamptz columns."""
    out = dict(row._mapping)
    for c in table.columns:
        v = out.get(c.name)
        if isinstance(v, datetime) and v.tzinfo is None and getattr(c.type, "timezone", False):
            out[c.name] = v.replace(tzinfo=timezone.utc)
    return out


def check(src) -> list[str]:
    """What PostgreSQL would refuse, found in the source."""
    problems: list[str] = []
    with src.connect() as conn:
        for t in _tables():
            for c in t.columns:
                if not isinstance(c.type, (sa.String, sa.Text)):
                    continue
                if isinstance(c.type, sa.String) and c.type.length and not isinstance(c.type, sa.Text):
                    n = conn.execute(sa.select(sa.func.count()).select_from(t)
                                     .where(sa.func.length(c) > c.type.length)).scalar()
                    if n:
                        problems.append(f"{t.name}.{c.name}: {n} value(s) longer than {c.type.length}")
                n = conn.execute(sa.select(sa.func.count()).select_from(t)
                                 .where(sa.func.instr(c, sa.func.char(0)) > 0)).scalar()
                if n:
                    problems.append(f"{t.name}.{c.name}: {n} value(s) with a NUL character")
            for fk in t.foreign_keys:
                col, parent = fk.parent, fk.column.table.alias()  # alias: a key may point to its own table
                orphans = conn.execute(
                    sa.select(sa.func.count()).select_from(t)
                    .where(col.isnot(None), ~sa.exists().where(parent.c[fk.column.name] == col))).scalar()
                if orphans:
                    problems.append(f"{t.name}.{col.name} → {fk.column.table.name}: {orphans} orphan row(s)")
    return problems


def copy(src, dst=None, replace: bool = False) -> list[tuple[str, int, int]]:
    """(table, source rows, target rows) for every table, after the copy."""
    dst = dst if dst is not None else target
    tables = _tables()
    with src.connect() as s, dst.begin() as d:
        if _revision(s) != _revision(d):
            raise SystemExit(f"Revision mismatch: source {_revision(s)}, target {_revision(d)}.")
        filled = [t.name for t in tables if d.execute(sa.select(sa.func.count()).select_from(t)).scalar()]
        if filled and not replace:
            raise SystemExit(f"Target not empty ({', '.join(filled)}): rerun with --replace to overwrite it.")
        if filled:
            d.execute(sa.text("TRUNCATE " + ", ".join(f'"{t.name}"' for t in tables) + " CASCADE"))
        for t in tables:
            result = s.execution_options(stream_results=True).execute(sa.select(t))
            while rows := result.fetchmany(BATCH):
                d.execute(t.insert(), [_row(t, r) for r in rows])
        for t in tables:  # integer keys: the next id follows the copied ones
            for c in t.primary_key.columns:
                if c.autoincrement is True:
                    d.execute(sa.text(f"SELECT setval(pg_get_serial_sequence('{t.name}', '{c.name}'), "
                                      f"COALESCE((SELECT MAX({c.name}) FROM {t.name}), 0) + 1, false)"))
    report = []
    with src.connect() as s, dst.connect() as d:
        for t in tables:
            count = sa.select(sa.func.count()).select_from(t)
            report.append((t.name, s.execute(count).scalar(), d.execute(count).scalar()))
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.db_copy")
    ap.add_argument("--source", required=True, help="SQLite URL, e.g. sqlite:////app/data/tagrail.db")
    ap.add_argument("--check", action="store_true", help="report what PostgreSQL would refuse, write nothing")
    ap.add_argument("--replace", action="store_true", help="empty a non-empty target before copying")
    args = ap.parse_args(argv)
    if not args.source.startswith("sqlite") or target.dialect.name != "postgresql":
        print("The source must be SQLite and DATABASE_URL a PostgreSQL database.", file=sys.stderr)
        return 2
    src = sa.create_engine(args.source)
    known = {t.name for t in _tables()} | {"alembic_version"}
    ignored = sorted(set(sa.inspect(src).get_table_names()) - known)
    if ignored:
        print(f"  Tables not in the models, not copied: {', '.join(ignored)}")
    problems = check(src)
    for p in problems:
        print(f"  ! {p}")
    if args.check or problems:
        print("Nothing written." + (" Fix the problems above first." if problems else " Source is ready to copy."))
        return 1 if problems else 0
    run_migrations()
    report = copy(src, replace=args.replace)
    width = max(len(name) for name, _, _ in report)
    for name, a, b in report:
        print(f"  {name:<{width}}  {a:>8}  {b:>8}  {'ok' if a == b else 'MISMATCH'}")
    bad = [name for name, a, b in report if a != b]
    print(f"{sum(a for _, a, _ in report)} row(s) copied." if not bad else f"Mismatch in: {', '.join(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
