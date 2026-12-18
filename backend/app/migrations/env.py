"""Alembic environment: uses the application's engine and models (no alembic.ini URL to keep in sync)."""
from __future__ import annotations

import sqlalchemy as sa
from alembic import context

from app.database import Base, engine
from app.migrate import include_object, load_models

load_models()
target_metadata = Base.metadata
_LOCK_ID = 727274  # PostgreSQL advisory lock: one replica migrates at a time


def run_migrations_offline() -> None:
    context.configure(url=str(engine.url), target_metadata=target_metadata, literal_binds=True,
                      render_as_batch=engine.dialect.name == "sqlite", include_object=include_object)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with engine.connect() as connection:
        sqlite = connection.dialect.name == "sqlite"
        if connection.dialect.name == "postgresql":
            connection.execute(sa.text(f"SELECT pg_advisory_lock({_LOCK_ID})"))
        if sqlite:
            # Batch mode rebuilds a table (copy, DROP, rename): with foreign keys on, the DROP cascades and empties
            # every child table (DROP of `accounts` wiped the inventory). Must be set outside a transaction.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
        try:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=connection.dialect.name == "sqlite",  # SQLite cannot ALTER most things in place
                compare_type=True,
                include_object=include_object,
            )
            with context.begin_transaction():
                context.run_migrations()
        finally:
            if sqlite:
                connection.commit()
                broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
                if broken:
                    raise RuntimeError(f"Migration left {len(broken)} row(s) violating foreign keys: {broken[:5]}")
            if connection.dialect.name == "postgresql":
                connection.execute(sa.text(f"SELECT pg_advisory_unlock({_LOCK_ID})"))
                connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
