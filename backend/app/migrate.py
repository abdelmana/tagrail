"""Database schema migrations (Alembic), applied automatically at startup.

  - Startup: `run_migrations()` upgrades the schema to the latest revision. No manual step.
  - A database created before Alembic (create_all + additive columns) is adopted once: it is completed exactly as
    before, then stamped at the baseline revision. Nothing is dropped or rebuilt.
  - After a model change: `python -m app.migrate revision -m "add foo"` writes the migration from the models
    (autogenerate); review it and commit it. `tests/test_migrations.py` fails when a model change has no migration.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from .config import get_settings
from .database import Base, engine

log = logging.getLogger(__name__)

BASELINE = "0001_baseline"
_SCRIPTS = Path(__file__).resolve().parent / "migrations"


def load_models() -> None:
    from .models import (  # noqa: F401
        account, agent, ai, ai_config, audit, idp_config, inventory, remediation, settings, taxonomy, user,
    )


def include_object(obj, name, type_, reflected, compare_to):  # noqa: ANN001
    """Tables present in the database but not in the models (legacy schema) are never dropped automatically."""
    return not (type_ == "table" and reflected and compare_to is None)


def alembic_config() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(_SCRIPTS))
    cfg.set_main_option("path_separator", "os")
    cfg.set_main_option("file_template", "%%(rev)s")  # rev ids already carry the slug
    return cfg


def _adopt_legacy_database() -> None:
    """Bring a pre-Alembic database to the baseline schema (same steps as the old init_db), then stamp it."""
    from .database import _migrate_additive

    log.warning("Database created before migrations: completing it and stamping baseline %s.", BASELINE)
    Base.metadata.create_all(bind=engine)  # only creates missing tables
    _migrate_additive()
    command.stamp(alembic_config(), BASELINE)


def _ensure_schema() -> None:
    """DATABASE_SCHEMA on PostgreSQL: created when missing (needs CREATE on the database only in that case)."""
    schema = get_settings().database_schema
    if not schema or engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        if conn.execute(sa.text("SELECT 1 FROM pg_namespace WHERE nspname = :s"), {"s": schema}).first() is None:
            conn.exec_driver_sql(f'CREATE SCHEMA "{schema}"')  # name validated by Settings (lowercase identifier)
            log.warning("Schema %s created.", schema)


def run_migrations() -> None:
    load_models()
    _ensure_schema()
    tables = set(sa.inspect(engine).get_table_names())
    if "alembic_version" not in tables and tables & set(Base.metadata.tables):
        _adopt_legacy_database()
    command.upgrade(alembic_config(), "head")


def _next_rev_id(message: str) -> str:
    """Readable, ordered revision ids: 0003_hot_path_indexes."""
    import re

    n = len(list((_SCRIPTS / "versions").glob("[0-9][0-9][0-9][0-9]_*.py"))) + 1
    slug = re.sub(r"[^a-z0-9]+", "_", message.lower()).strip("_")[:40]
    return f"{n:04d}_{slug}"


def _cli(argv: list[str]) -> None:
    import argparse

    p = argparse.ArgumentParser(prog="python -m app.migrate", description="Tagrail schema migrations")
    sub = p.add_subparsers(dest="cmd", required=True)
    rev = sub.add_parser("revision", help="Generate a migration from the model changes (autogenerate)")
    rev.add_argument("-m", "--message", required=True)
    sub.add_parser("upgrade", help="Apply pending migrations (also done at startup)")
    sub.add_parser("current", help="Show the database revision")
    sub.add_parser("check", help="Fail if the models differ from the migrations")
    args = p.parse_args(argv)
    load_models()
    cfg = alembic_config()
    if args.cmd == "revision":
        command.revision(cfg, message=args.message, autogenerate=True, rev_id=_next_rev_id(args.message))
    elif args.cmd == "upgrade":
        run_migrations()
    elif args.cmd == "current":
        command.current(cfg, verbose=True)
    elif args.cmd == "check":
        command.check(cfg)


if __name__ == "__main__":
    _cli(sys.argv[1:])
