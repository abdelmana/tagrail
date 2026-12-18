"""SQLAlchemy 2 setup (sync engine). SQLite in dev, PostgreSQL in prod via DATABASE_URL."""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings

settings = get_settings()

_db_url = settings.database_url

if _db_url.startswith("sqlite"):
    if ":///./" in _db_url:
        rel = _db_url.split(":///", 1)[1]
        abs_path = (settings.base_dir / rel).resolve()
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        _db_url = f"sqlite:///{abs_path}"

    engine = create_engine(_db_url, connect_args={"check_same_thread": False}, echo=settings.debug)

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, connection_record):  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
else:
    # Sessions in UTC: func.date() and naive datetimes read the same as under SQLite (which stores UTC).
    _url = settings.sqlalchemy_url()
    engine = create_engine(_url, echo=settings.debug, pool_pre_ping=True,
                           connect_args={"options": settings.pg_options()} if _url.get_backend_name() == "postgresql" else {})

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


class Base(DeclarativeBase):
    __allow_unmapped__ = True


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# FROZEN — schema changes now go through Alembic migrations (app/migrations, see app/migrate.py).
# Only used once, to bring a database created before migrations to the baseline before stamping it.
_ADDITIVE_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "users": [
        ("idp_issuer", "VARCHAR(512)"),
    ],
    "tw_dimension_values": [
        ("import_id", "VARCHAR(36)"),
    ],
    "accounts": [
        ("aws_account_id", "VARCHAR(12)"),
        ("scan_regions", "TEXT NOT NULL DEFAULT ''"),
        ("inventory_source", "VARCHAR(16) NOT NULL DEFAULT 'tagging_api'"),
        ("environment_hint", "VARCHAR(64)"),
        ("enabled", "BOOLEAN NOT NULL DEFAULT TRUE"),
        ("last_scan_at", "TIMESTAMP"),
    ],
    "tw_dimensions": [
        ("ignored_values_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("sensitive", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("enforcement", "VARCHAR(16) NOT NULL DEFAULT 'strict'"),
    ],
    "tw_resources": [
        ("warnings_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("managed_by", "VARCHAR(16)"),
        ("iac_tool", "VARCHAR(64)"),
        ("iac_source", "VARCHAR(512)"),
        ("links_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("gone_reason", "VARCHAR(64)"),
    ],
    "tw_settings": [
        ("empty_values_json", "TEXT NOT NULL DEFAULT '[\"NA\", \"N/A\", \"none\", \"null\", \"-\", \"TBD\", \"todo\"]'"),
        ("iac_rules_json", "TEXT"),
        ("config_relationships", "BOOLEAN NOT NULL DEFAULT TRUE"),
        ("exclusion_reasons_json", "TEXT NOT NULL DEFAULT '{}'"),
    ],
    "ai_config": [
        ("job_token_budget", "INTEGER NOT NULL DEFAULT 200000"),
        ("daily_token_budget", "INTEGER NOT NULL DEFAULT 2000000"),
    ],
    "tw_proposals": [
        ("job_id", "VARCHAR(36)"),
        ("meta_json", "TEXT NOT NULL DEFAULT '{}'"),
    ],
    "tw_agents": [
        ("engine", "VARCHAR(16) NOT NULL DEFAULT 'full'"),
        ("token_budget", "INTEGER NOT NULL DEFAULT 100000"),
        ("target_keys_json", "TEXT NOT NULL DEFAULT '[]'"),
    ],
    "tw_agent_runs": [
        ("params_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("progress_json", "TEXT NOT NULL DEFAULT '{}'"),
    ],
    "tw_scans": [
        ("by_slice_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("excluded_json", "TEXT NOT NULL DEFAULT '{}'"),
    ],
}


def _migrate_additive() -> None:
    inspector = sa.inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table, cols in _ADDITIVE_COLUMNS.items():
            if table not in tables:
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in cols:
                if name not in existing:
                    if _db_url.startswith("sqlite"):
                        ddl = ddl.replace("TRUE", "1").replace("FALSE", "0")
                    conn.execute(sa.text(f'ALTER TABLE {table} ADD COLUMN "{name}" {ddl}'))


def init_db() -> None:
    """Create / upgrade the schema with the Alembic migrations (automatic, at every start)."""
    from .migrate import run_migrations

    run_migrations()
