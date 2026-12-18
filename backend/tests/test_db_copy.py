"""SQLite → PostgreSQL copy. The check runs everywhere; the copy itself needs TAGRAIL_TEST_DATABASE_URL."""
import os
import uuid
from datetime import datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session


def _source(tmp_path, rev="test-rev"):
    from app.database import Base
    from app.migrate import load_models

    load_models()
    src = sa.create_engine(f"sqlite:///{tmp_path / 'src.db'}")
    Base.metadata.create_all(src)
    with src.begin() as c:
        c.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        c.exec_driver_sql(f"INSERT INTO alembic_version VALUES ('{rev}')")
    return src


def test_check_reports_what_postgresql_would_refuse(tmp_path):
    from app import db_copy
    from app.models.account import Account
    from app.models.taxonomy import TagAllowedValue, TagDimension

    src = _source(tmp_path)
    assert db_copy.check(src) == []
    with Session(src) as db:  # SQLite enforces neither lengths nor (without the pragma) foreign keys
        db.add_all([Account(id="a1", name="x", aws_account_id="1234567890123456"),
                    TagDimension(id="d1", key="k", label="a" + chr(0) + "b"),
                    TagAllowedValue(id="v1", dimension_id="missing", value="x")])
        db.commit()
    problems = db_copy.check(src)
    assert any(p.startswith("accounts.aws_account_id: 1 value(s) longer than 12") for p in problems)
    assert any(p.startswith("tw_dimensions.label: 1 value(s) with a NUL") for p in problems)
    assert any(p.startswith("tw_dimension_values.dimension_id → tw_dimensions: 1 orphan") for p in problems)


@pytest.mark.skipif(not os.environ.get("TAGRAIL_TEST_DATABASE_URL"), reason="needs a PostgreSQL test database")
def test_copy_counts_tables_converts_dates_and_refuses_a_filled_target(tmp_path):
    from app import db_copy
    from app.database import Base
    from app.models.account import Account
    from app.models.ai import TraceSpan
    from app.models.inventory import Resource

    url = sa.engine.make_url(os.environ["TAGRAIL_TEST_DATABASE_URL"]).set(database="tagrail_copy_test")
    admin = sa.create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.exec_driver_sql("DROP DATABASE IF EXISTS tagrail_copy_test")
        c.exec_driver_sql("CREATE DATABASE tagrail_copy_test")
    dst = sa.create_engine(url, connect_args={"options": "-c timezone=UTC"})
    try:
        Base.metadata.create_all(dst)
        with dst.begin() as c:
            c.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
            c.exec_driver_sql("INSERT INTO alembic_version VALUES ('test-rev')")
        src = _source(tmp_path)
        with Session(src) as db:
            db.add_all([Account(id="a1", name="acc", enabled=True),
                        Resource(id=str(uuid.uuid4()), arn="arn:x", account_id="a1", region="eu-west-1", service="ec2",
                                 resource_type="ec2:instance", waived=True, waiver_until=datetime(2026, 11, 19, 12)),
                        TraceSpan(id=41, phase="scan", name="s")])
            db.commit()

        report = {name: (a, b) for name, a, b in db_copy.copy(src, dst)}
        assert report["accounts"] == (1, 1) and report["tw_resources"] == (1, 1) and report["tw_trace_spans"] == (1, 1)
        assert all(a == b for a, b in report.values())
        with dst.connect() as c:
            enabled = c.execute(sa.text("SELECT enabled FROM accounts")).scalar()
            until = c.execute(sa.text("SELECT waiver_until FROM tw_resources")).scalar()
            next_id = c.execute(sa.text("SELECT nextval(pg_get_serial_sequence('tw_trace_spans', 'id'))")).scalar()
        assert enabled is True and next_id == 42
        assert until.utcoffset().total_seconds() == 0 and until.replace(tzinfo=None) == datetime(2026, 11, 19, 12)

        with pytest.raises(SystemExit, match="Target not empty"):
            db_copy.copy(src, dst)
        assert all(a == b for _, a, b in db_copy.copy(src, dst, replace=True))  # rerun: same result

        with dst.begin() as c:
            c.exec_driver_sql("UPDATE alembic_version SET version_num = 'other'")
        with pytest.raises(SystemExit, match="Revision mismatch"):
            db_copy.copy(src, dst, replace=True)
    finally:
        dst.dispose()
        with admin.connect() as c:
            c.exec_driver_sql("DROP DATABASE IF EXISTS tagrail_copy_test")
        admin.dispose()
