"""Scheduler due-time logic (regression tests for issue #20)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from app.db.session import Base, SessionLocal, engine
from app.models import Hostname, User
from app.services.scheduler import _is_asset_due


def _stored_hostname(last_checked: datetime | None, interval: int | None = None) -> Hostname:
    """Persist a hostname and load it back the way the scheduler does (fresh session)."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        user = User(username="u", email="u@example.com", phone_number="1234", hashed_password="x")
        db.add(user)
        db.commit()
        db.add(Hostname(
            user_id=user.id,
            hostname_type="ipv4",
            hostname="203.0.113.10",
            is_monitor_enabled=True,
            last_checked=last_checked,
            check_interval_minutes=interval,
        ))
        db.commit()
    with SessionLocal() as db:
        hostname = db.query(Hostname).one()
        # Detached rather than left in an open session: on PostgreSQL that
        # session's read lock would block the next test from dropping tables.
        db.expunge(hostname)
        return hostname


def test_never_checked_is_due():
    assert _is_asset_due(_stored_hostname(None), 60) is True


def test_naive_timestamp_from_sqlite_does_not_crash():
    # SQLite drops tzinfo; comparing it with an aware "now" used to raise
    # "can't subtract offset-naive and offset-aware datetimes" and stop the scheduler.
    hostname = _stored_hostname(datetime.now(UTC))
    assert hostname.last_checked.tzinfo is None
    assert _is_asset_due(hostname, 60) is False


def test_due_after_global_interval():
    hostname = _stored_hostname(datetime.now(UTC) - timedelta(minutes=61))
    assert _is_asset_due(hostname, 60) is True


def test_per_asset_interval_overrides_global():
    hostname = _stored_hostname(datetime.now(UTC) - timedelta(minutes=20), interval=15)
    assert _is_asset_due(hostname, 360) is True
    hostname = _stored_hostname(datetime.now(UTC) - timedelta(minutes=20), interval=30)
    assert _is_asset_due(hostname, 1) is False


def test_cycle_saves_results_even_when_a_stop_is_requested(monkeypatch):
    """A settings change sets the stop event briefly; the checks have already
    run by then, so their results must still be saved rather than discarded."""
    from app.services import scheduler

    assets = [SimpleNamespace(id=1, hostname="a.example"), SimpleNamespace(id=2, hostname="b.example")]
    saved = []

    monkeypatch.setattr(scheduler, "SessionLocal", lambda: mock.MagicMock())
    monkeypatch.setattr(scheduler, "_get_global_interval", lambda db: 360)
    monkeypatch.setattr(scheduler, "due_hostnames", lambda db, interval: assets)
    monkeypatch.setattr(scheduler, "get_toggles_from_hostname", lambda h: {"check_blacklist": True})
    monkeypatch.setattr(scheduler, "run_enabled_checks", lambda value, toggles: {"blacklist": {}})
    monkeypatch.setattr(scheduler, "_maybe_prune", lambda db: None)
    monkeypatch.setattr(scheduler, "record_check", lambda db, h, result: saved.append(h.hostname) or [])

    scheduler._stop_event.set()
    try:
        checked = scheduler.run_cycle()
    finally:
        scheduler._stop_event.clear()

    assert checked == 2
    assert saved == ["a.example", "b.example"]
