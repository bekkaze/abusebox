"""The outcomes report (1.7): totals over a period, and nothing it cannot know."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.db.session import SessionLocal
from app.models import AppSettings, AssetEvent, CheckHistory, Hostname, RemovalRequest
from app.services.outcomes import outcomes

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
ZEN, COP = "zen.spamhaus.org", "bl.spamcop.net"


def _ago(days):
    return NOW - timedelta(days=days)


@pytest.fixture
def world(client, admin_headers):
    """An account with one asset added 100 days ago, and helpers to give it a past."""
    with SessionLocal() as db:
        asset = Hostname(user_id=1, hostname_type="ipv4", hostname="203.0.113.77", is_monitor_enabled=True, created=_ago(100))
        db.add(asset)
        db.commit()
        first = CheckHistory(hostname_id=asset.id, result={}, created=_ago(100))
        db.add(first)
        db.commit()

        class World:
            asset_id = asset.id
            first_check_id = first.id

            @staticmethod
            def event(days, added=(), removed=(), codes=None, check_id=None):
                if codes:
                    check = CheckHistory(hostname_id=asset.id, created=_ago(days), result={"blacklist": {
                        "providers": [ZEN, COP], "detected_on": [{"provider": p, "codes": codes} for p in added]}})
                    db.add(check)
                    db.commit()
                    check_id = check.id
                asset.open_listings = sorted((set(asset.open_listings or []) | set(added)) - set(removed))
                asset.is_blacklisted = bool(asset.open_listings)
                db.add(AssetEvent(hostname_id=asset.id, check_id=check_id, severity="info", title="t", created=_ago(days),
                                  event_type="blacklist.listed" if added else "blacklist.delisted",
                                  details={"added": list(added), "removed": list(removed)}))
                db.commit()

            @staticmethod
            def request(asked, cleared=None, relisted=None, readiness="ready"):
                db.add(RemovalRequest(hostname_id=asset.id, provider=COP, readiness=readiness, requested_at=_ago(asked),
                                      cleared_at=None if cleared is None else _ago(cleared),
                                      relisted_at=None if relisted is None else _ago(relisted)))
                db.commit()

            @staticmethod
            def check(days, listed=(), silent=(), providers=(ZEN, COP)):
                db.add(CheckHistory(hostname_id=asset.id, created=_ago(days), result={"blacklist": {
                    "providers": list(providers), "failed_providers": list(silent),
                    "detected_on": [{"provider": p} for p in listed]}}))
                db.commit()

            @staticmethod
            def asset_is(**values):
                for name, value in values.items():
                    setattr(asset, name, value)
                db.commit()

            @staticmethod
            def report(days=30, **kwargs):
                return outcomes(db, 1, start=_ago(days), end=NOW, now=NOW, **kwargs)

        yield World


def test_new_and_cleared_listings_and_how_long_they_lasted(world):
    world.event(50, added=[ZEN])                 # previous period, 10 days
    world.event(40, removed=[ZEN])
    world.event(20, added=[ZEN, COP])            # this one: 2 days and 4 days
    world.event(18, removed=[ZEN])
    world.event(16, removed=[COP])
    world.event(3, added=[COP])                  # still open
    report = world.report()
    now, before = report["current"], report["previous"]
    assert (now["new_listings"], now["listings_cleared"], now["still_listed"]) == (3, 2, 1)
    assert now["median_hours_listed"] == 72
    assert (before["new_listings"], before["listings_cleared"], before["still_listed"]) == (1, 1, 0)
    assert before["median_hours_listed"] == 240
    assert now["assets_affected"] == 1
    by_list = {row["provider"]: row for row in report["by_list"]}
    assert (by_list[COP]["new"], by_list[COP]["still_listed"], by_list[COP]["median_hours_listed"]) == (2, 1, 96)
    assert sum(bucket["new"] for bucket in report["over_time"]) == 3


def test_a_listing_logged_twice_is_one_listing(world):
    # Releases before 1.7 logged it again after an inconclusive check.
    world.event(20, added=[ZEN])
    world.event(19, added=[ZEN])
    world.event(18, removed=[ZEN])
    now = world.report()["current"]
    assert (now["new_listings"], now["listings_cleared"], now["median_hours_listed"]) == (1, 1, 48)


def test_a_listing_with_no_known_start_has_no_duration(world):
    world.event(10, removed=[ZEN])                                          # its start was pruned
    world.event(9, added=[COP], check_id=world.first_check_id)              # there when the asset was added
    world.event(5, removed=[COP])
    now = world.report()["current"]
    assert now["listings_cleared"] == 2
    assert now["median_hours_listed"] is None


def test_removals_are_followed_to_the_end(world):
    world.request(55, cleared=54)                        # held, 30 days later, in this period
    world.request(20, cleared=19, relisted=10)
    world.request(8, cleared=5, readiness="blocked")     # cleared, too soon to say it held
    world.request(2)
    world.check(20)                                      # the one that shows the first removal lasted
    removals = world.report()["current"]["removals"]
    assert removals == {"requested": 3, "requested_against_advice": 1, "cleared": 2, "median_hours_to_clear": 48,
                        "held": 1, "relisted": 1, "not_known": 0, "held_percent": 50}


@pytest.mark.parametrize("checks", [
    [],                                                  # monitoring was off
    [{"days": 40}],                                      # last asked before the 30 days were up
    [{"days": 20, "silent": [COP]}],                     # asked, no answer
    [{"days": 20, "providers": [ZEN]}],                  # not asked
    [{"days": 20, "listed": [COP]}, {"days": 1}],        # back, and nobody saw when
])
def test_a_removal_nobody_followed_up_has_not_held(world, checks):
    world.request(55, cleared=54)
    for check in checks:
        world.check(**check)
    removals = world.report()["current"]["removals"]
    assert (removals["held"], removals["not_known"], removals["held_percent"]) == (0, 1, None)


def test_a_list_that_answers_late_still_settles_a_removal(world):
    world.request(55, cleared=54)
    for days in range(24, 2, -1):
        world.check(days, silent=[COP])
    world.check(1)
    assert world.report()["current"]["removals"]["held"] == 1


def test_a_listing_whose_start_was_pruned_is_still_listed(world):
    world.asset_is(open_listings=[ZEN], is_blacklisted=True)
    report = world.report(retention_days=90)
    now = report["current"]
    assert (now["new_listings"], now["still_listed"], now["assets_affected"]) == (0, 1, 1)
    assert now["median_hours_listed"] is None
    assert [(row["provider"], row["still_listed"]) for row in report["by_list"]] == [(ZEN, 1)]


def test_a_list_no_longer_asked_is_not_still_listing(world):
    world.event(60, added=["cbl.abuseat.org"])
    world.asset_is(open_listings=[], is_blacklisted=False)
    report = world.report()
    assert (report["current"]["still_listed"], report["current"]["assets_affected"]) == (0, 0)
    assert report["current"]["listings_cleared"] == 0 and report["by_list"] == []


def test_an_asset_not_checked_since_the_upgrade_is_read_from_its_checks(world):
    world.event(10, added=[ZEN])
    world.check(10, listed=[ZEN])
    world.asset_is(open_listings=None, is_blacklisted=True)
    assert world.report()["current"]["still_listed"] == 1


def test_causes_come_from_the_codes_and_are_never_guessed(world):
    world.event(20, added=[ZEN], codes=["127.0.0.10"])
    world.event(19, removed=[ZEN])
    world.event(18, added=[ZEN])                         # its check is gone, and ZEN has several causes
    world.event(17, added=[COP])                         # its check is gone, and SpamCop has one
    causes = {row["cause"]: row["new"] for row in world.report()["by_cause"]}
    assert causes == {"upstream": 1, "unknown": 1, "sending": 1}


def test_the_report_says_which_dates_it_covers(world):
    assert world.report(days=30)["coverage"] | {"data_from": None} == {
        "data_from": None, "complete": True, "previous_complete": True, "retention_days": 0}
    pruned = world.report(days=30, retention_days=45)["coverage"]
    assert pruned["complete"] is True and pruned["previous_complete"] is False
    assert pruned["data_from"] == _ago(45).isoformat()
    assert world.report(days=200)["coverage"]["complete"] is False


def test_a_long_period_is_charted_by_week(world):
    assert len(world.report(days=30)["over_time"]) == 30
    assert len(world.report(days=90)["over_time"]) == 13


# --- the API and the export --------------------------------------------------------------

def _seed_recent(world):
    with SessionLocal() as db:
        now = datetime.now(UTC)
        for days, kind, details in ((5, "blacklist.listed", {"added": [ZEN]}), (4, "blacklist.delisted", {"removed": [ZEN]})):
            db.add(AssetEvent(hostname_id=world.asset_id, severity="info", title="t", event_type=kind, details=details,
                              created=now - timedelta(days=days)))
        db.commit()


def test_the_export_has_the_totals_and_nothing_that_names_an_asset(client, admin_headers, world):
    _seed_recent(world)
    for kind in ("csv", "json"):
        response = client.get("/outcomes/export/", params={"format": kind}, headers=admin_headers)
        assert response.status_code == 200
        assert f".{kind}" in response.headers["content-disposition"]
        assert "203.0.113.77" not in response.text and "admin" not in response.text
        assert "hostname" not in response.text
    assert json.loads(response.text)["current"]["new_listings"] == 1
    text = client.get("/outcomes/export/", headers=admin_headers).text
    assert "New listings,0,1" in text and "Median hours listed,,24.0" in text


def test_periods_can_be_given_as_dates(client, admin_headers, world):
    _seed_recent(world)
    today = datetime.now(UTC).date()
    params = {"start": str(today - timedelta(days=10)), "end": str(today - timedelta(days=5))}
    report = client.get("/outcomes/", params=params, headers=admin_headers).json()
    assert report["current"]["new_listings"] == 1 and report["current"]["listings_cleared"] == 0
    far = {"start": str(today - timedelta(days=10)), "end": "9999-12-31"}
    assert client.get("/outcomes/", params=far, headers=admin_headers).json()["current"]["new_listings"] == 1
    for bad in ({"start": str(today + timedelta(days=3))}, {"end": str(today)}, {"start": "2020-01-01"},
                {"start": str(today), "end": str(today - timedelta(days=2))}):
        assert client.get("/outcomes/", params=bad, headers=admin_headers).status_code == 400


def test_only_your_own_assets_are_counted(client, admin_headers, world):
    _seed_recent(world)
    client.post("/user/create/", json={"username": "bob", "password": "Bob-password-1", "email": "bob@example.net"},
                headers=admin_headers)
    login = client.post("/user/login/", json={"username": "bob", "password": "Bob-password-1"}).json()
    report = client.get("/outcomes/", headers={"Authorization": f"Bearer {login['access']}"}).json()
    assert report["assets"]["total"] == 0 and report["current"]["new_listings"] == 0
    assert client.get("/outcomes/").status_code == 401


def test_retention_reaches_the_report(client, admin_headers, world):
    client.get("/settings/scheduler/", headers=admin_headers)
    with SessionLocal() as db:
        db.get(AppSettings, 1).history_retention_days = 45
        db.commit()
    assert client.get("/outcomes/", headers=admin_headers).json()["coverage"]["retention_days"] == 45
