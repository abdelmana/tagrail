import os
import sys
import tempfile
from pathlib import Path

import pytest

_tmp = tempfile.mkdtemp(prefix="tagrail-test-")
# TAGRAIL_TEST_DATABASE_URL runs the suite on PostgreSQL; its database must end with "_test" (schema reset first).
_pg = os.environ.get("TAGRAIL_TEST_DATABASE_URL", "")
if _pg:
    import sqlalchemy as _sa

    _url = _sa.engine.make_url(_pg)
    if not (_url.database or "").endswith("_test"):
        raise RuntimeError("TAGRAIL_TEST_DATABASE_URL must point to a database whose name ends with '_test'.")
    _eng = _sa.create_engine(_url)
    with _eng.begin() as _c:
        _c.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    _eng.dispose()
os.environ["DATABASE_URL"] = _pg or f"sqlite:///{Path(_tmp) / 'test.db'}"
os.environ["FIRST_ADMIN_EMAIL"] = "admin@test.local"
os.environ["FIRST_ADMIN_PASSWORD"] = "Admin-Test-123"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["TAGGING_ERROR_LOG"] = str(Path(_tmp) / "tagging-errors.jsonl")
os.environ["APP_ENV"] = "development"
os.environ["ENCRYPTION_KEY"] = "u6Q2b7Y1o0yQd0iQb7n8m6WcJ0q3a0xg4o1S9cM8c1U="

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def auth_headers(client):
    r = client.post("/api/auth/login", json={"username": "admin@test.local", "password": "Admin-Test-123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
