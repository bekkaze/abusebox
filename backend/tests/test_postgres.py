"""PostgreSQL as an option (1.7).

The rest of the suite runs on both databases in CI. This file covers what is
different between them, and the copy from one to the other.
"""

import os
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import _default_secret_key_file
from app.db import copy as db_copy
from app.db.migrate import run_migrations
from app.db.session import Base, SessionLocal, database_url, engine
from app.db.types import fit
from app.models import AppSettings, AssetEvent, CheckHistory, DmarcReport, Hostname, RemovalRequest, User

ON_POSTGRES = engine.dialect.name == "postgresql"
needs_postgres = pytest.mark.skipif(not ON_POSTGRES, reason="needs TEST_DATABASE_URL")


@pytest.mark.parametrize("given, used", [
    ("postgres://u:p@db/abusebox", "postgresql+psycopg://u:p@db/abusebox"),
    ("postgresql://db/abusebox", "postgresql+psycopg://db/abusebox"),
    ("postgresql+psycopg://db/abusebox", "postgresql+psycopg://db/abusebox"),
    ("sqlite:////app/data/app.db", "sqlite:////app/data/app.db"),
])
def test_any_postgres_url_gets_the_driver_that_ships(given, used):
    assert database_url(given) == used


def test_the_secret_is_kept_in_the_data_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert _default_secret_key_file("sqlite:////app/data/app.db") == "/app/data/.secret_key"
    assert _default_secret_key_file("postgresql://db/abusebox") == str(tmp_path / ".secret_key")
    (tmp_path / "data").mkdir()
    # In the image this is the volume. Anywhere else a rebuilt container would
    # sign everyone out and lose the first admin password.
    assert _default_secret_key_file("postgresql://db/abusebox") == str(tmp_path / "data" / ".secret_key")
    (tmp_path / ".secret_key").write_text("in use")
    assert _default_secret_key_file("postgresql://db/abusebox") == str(tmp_path / ".secret_key")


def test_times_are_stored_as_utc_whatever_the_server_is_set_to(client):
    moment = datetime(2026, 12, 1, 9, 30, tzinfo=timezone(timedelta(hours=9)))
    with SessionLocal() as db:
        db.add(Hostname(user_id=1, hostname_type="ipv4", hostname="203.0.113.9", last_checked=moment))
        db.commit()
        assert db.query(Hostname).one().last_checked == datetime(2026, 12, 1, 0, 30)


def test_text_from_outside_is_cut_to_its_column():
    report = fit(DmarcReport(domain="d" * 300, org_name="o" * 300, report_id="r", policy_p="x" * 40, raw_xml="y" * 900))
    assert (len(report.domain), len(report.org_name), len(report.policy_p), len(report.raw_xml)) == (255, 255, 20, 900)


def test_an_oversized_dmarc_report_is_still_saved(client, admin_headers):
    xml = f"""<feedback><report_metadata><org_name>{'o' * 400}</org_name><report_id>1</report_id></report_metadata>
      <policy_published><domain>example.com</domain></policy_published>
      <record><row><source_ip>203.0.113.9</source_ip><count>99999999999</count></row>
      <auth_results><dkim><domain>example.com</domain><result>{'r' * 60}</result></dkim></auth_results></record></feedback>"""
    response = client.post("/dmarc/upload/", files={"file": ("report.xml", xml, "text/xml")}, headers=admin_headers)
    assert response.status_code == 200, response.text
    assert client.get("/dmarc/reports/", headers=admin_headers).status_code == 200


def test_reports_without_a_date_come_last(client, admin_headers):
    with SessionLocal() as db:
        for name, begin in (("old", datetime(2026, 1, 1)), ("undated", None), ("new", datetime(2026, 12, 1))):
            db.add(DmarcReport(user_id=1, domain="example.com", org_name=name, report_id=name, date_begin=begin))
        db.commit()
    names = [report["org_name"] for report in client.get("/dmarc/reports/", headers=admin_headers).json()]
    assert names == ["new", "old", "undated"]


def test_one_bad_row_does_not_lose_the_batch(client, admin_headers, monkeypatch):
    from sqlalchemy import event

    def refuse(_mapper, _connection, target):
        if target.hostname == "203.0.113.2":
            raise ValueError("refused")

    event.listen(Hostname, "before_insert", refuse)
    try:
        rows = [{"hostname_type": "ipv4", "hostname": f"203.0.113.{n}"} for n in (1, 2, 3)]
        result = client.post("/hostname/bulk/", json={"hostnames": rows}, headers=admin_headers).json()
    finally:
        event.remove(Hostname, "before_insert", refuse)
    assert result["created"] == 2 and len(result["errors"]) == 1
    stored = client.get("/hostname/list/", headers=admin_headers).json()
    assert {item["hostname"] for item in stored} == {"203.0.113.1", "203.0.113.3"}


# --- copying -----------------------------------------------------------------------------

def _sqlite_source(path):
    """A database with every kind of row, and one orphan from before 1.5."""
    source = create_engine(f"sqlite:///{path}")
    run_migrations(source)
    with Session(source) as db:
        db.add(User(id=7, username="ops", email="ops@example.com", phone_number="1", hashed_password="x"))
        db.add(AppSettings(id=1, risk_model=2, history_retention_days=90))
        db.commit()
        db.add(Hostname(id=40, user_id=7, hostname_type="ipv4", hostname="203.0.113.4", description="d" * 400,
                        created=datetime(2026, 5, 1, 8, tzinfo=UTC), is_monitor_enabled=True, role="mail"))
        db.commit()
        db.add_all([
            CheckHistory(id=n, hostname_id=40, result={"blacklist": {"n": n, "text": "nul \x00 here"}}, created=datetime(2026, 5, 1, 8, tzinfo=UTC))
            for n in range(1, 451)
        ])
        db.add(AssetEvent(id=3, hostname_id=40, event_type="blacklist.listed", severity="critical", title="t", details={"added": ["z"]}))
        db.add(RemovalRequest(id=2, hostname_id=40, provider="z", readiness="ready", codes=["127.0.0.2"]))
        db.commit()
    with source.begin() as conn:  # foreign keys were not enforced
        conn.execute(text("INSERT INTO check_histories (id, hostname_id, status, created, updated) "
                          "VALUES (900, 999, 'current', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"))
    source.dispose()
    return path


def _empty_target():
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    engine.dispose()


@needs_postgres
def test_a_copy_brings_everything_and_leaves_the_source_alone(tmp_path):
    path = _sqlite_source(tmp_path / "app.db")
    before = path.read_bytes()
    _empty_target()
    result = db_copy.copy_database(str(path), os.environ["DATABASE_URL"])

    assert result["check_histories"] == (450, 1)
    assert result["hostnames"] == (1, 0) and result["users"] == (1, 0)
    assert path.read_bytes() == before
    with SessionLocal() as db:
        asset = db.query(Hostname).one()
        assert (asset.id, asset.role, asset.is_monitor_enabled, len(asset.description)) == (40, "mail", True, 255)
        assert asset.created == datetime(2026, 5, 1, 8)
        assert db.get(CheckHistory, 5).result["blacklist"]["n"] == 5
        assert db.get(AppSettings, 1).risk_model == 2
        # The next row must follow the copied ones, not collide with them.
        db.add(CheckHistory(hostname_id=40, result={}))
        db.add(User(username="new", email="new@example.com", phone_number="1", hashed_password="x"))
        db.commit()
        assert db.query(User).filter_by(username="new").one().id == 8


@needs_postgres
def test_a_copy_refuses_a_database_in_use(tmp_path, capsys):
    path = _sqlite_source(tmp_path / "app.db")
    _empty_target()
    db_copy.copy_database(str(path), os.environ["DATABASE_URL"])
    assert db_copy.main(["--from", str(path), "--to", os.environ["DATABASE_URL"]]) == 1
    assert "already has rows" in capsys.readouterr().err
    with SessionLocal() as db:
        assert db.query(CheckHistory).count() == 450


def test_a_copy_refuses_an_older_schema_a_missing_file_and_a_wrong_target(tmp_path, capsys):
    old = tmp_path / "old.db"
    with create_engine(f"sqlite:///{old}").begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32))"))
        conn.execute(text("INSERT INTO alembic_version VALUES ('0006')"))
    for source, target, message in (
        (old, "postgresql://nowhere.invalid/x", "Start this version on SQLite once"),
        (tmp_path / "absent.db", "postgresql://nowhere.invalid/x", "No SQLite database"),
        (old, "sqlite:///other.db", "must be a PostgreSQL URL"),
    ):
        assert db_copy.main(["--from", str(source), "--to", target]) == 1
        assert message in capsys.readouterr().err


@needs_postgres
def test_the_schema_matches_the_models_on_postgres():
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    _empty_target()
    run_migrations(engine)
    run_migrations(engine)  # a second start is a no-op
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []
