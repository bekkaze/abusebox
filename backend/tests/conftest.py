"""Shared test setup.

Settings are read at import time, so point the app at a throwaway database and
secret file before any ``app`` module is imported.
"""

import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="abusebox-tests-")
# SQLite unless told otherwise. CI also runs the suite with TEST_DATABASE_URL set
# to an empty PostgreSQL database, whose tables are dropped before every test.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{os.path.join(_TMP, 'test.db')}"
# A session a test forgot to close should fail that test, not hang the run.
os.environ.setdefault("PGOPTIONS", "-c lock_timeout=10s")
os.environ["SECRET_KEY_FILE"] = os.path.join(_TMP, ".secret_key")
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["DEFAULT_ADMIN_PASSWORD"] = "password123"
# Fewer PBKDF2 rounds keep the suite fast; production uses 600,000.
os.environ["PASSWORD_HASH_ROUNDS"] = "1000"
os.environ.pop("APP_SECRET_KEY", None)

import pytest  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "network: needs live DNS/Internet access (deselect with -m 'not network')")


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.api.routers import auth as auth_routes
    from app.api.routers import blacklist as blacklist_routes
    from app.db.session import Base, engine
    from app.main import app

    # Fresh database and rate-limit state for every test.
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    auth_routes._login_attempts.clear()
    auth_routes._login_locked_until.clear()
    blacklist_routes._public_check_requests.clear()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def admin_headers(client):
    response = client.post("/user/login/", json={"username": "admin", "password": "password123"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access']}"}
