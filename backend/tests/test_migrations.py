"""The Alembic migrations must describe exactly the models: a model change without its migration fails here.

Fix: `python -m app.migrate revision -m "what changed"` (from backend/), review the generated file, commit it.
"""


def test_models_and_migrations_are_in_sync(client):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from app.database import Base, engine
    from app.migrate import alembic_config, include_object

    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True, "include_object": include_object})
        head = ScriptDirectory.from_config(alembic_config()).get_current_head()
        assert ctx.get_current_revision() == head, "The test database was not migrated to head at startup."
        diffs = compare_metadata(ctx, Base.metadata)
    assert diffs == [], f"Models changed without a migration: {diffs}"


def test_table_rebuild_keeps_child_rows(client):
    """SQLite batch migrations rebuild tables (DROP + rename): the DROP must not cascade to child tables."""
    import uuid

    from alembic import command

    from app.database import SessionLocal
    from app.migrate import alembic_config
    from app.models.account import Account
    from app.models.inventory import Resource

    db = SessionLocal()
    try:
        acc = Account(id=str(uuid.uuid4()), name=f"mig-{uuid.uuid4().hex[:6]}")
        res = Resource(id=str(uuid.uuid4()), arn=f"arn:mig:{uuid.uuid4().hex}", account_id=acc.id, region="eu-west-1")
        db.add_all([acc, res])
        db.commit()
        rid = res.id
    finally:
        db.close()

    cfg = alembic_config()
    command.downgrade(cfg, "0004_copilot_protected_keys")  # 0005 rebuilds `accounts`, parent of tw_resources
    command.upgrade(cfg, "head")
    db = SessionLocal()
    try:
        assert db.get(Resource, rid) is not None
    finally:
        db.close()
