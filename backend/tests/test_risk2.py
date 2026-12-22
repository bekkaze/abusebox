"""Risk score 2, score history and movers (1.7).

Score 1 stays the default until 2.0, so half of what is pinned here is that
nothing about it moved.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import pytest

from app.db.session import SessionLocal
from app.models import CheckHistory, Hostname, RemovalRequest
from app.services import risk, risk2, roles
from app.services.health import summarize
from app.services.monitoring import record_check
from app.services.removals import relisted_providers

ADDRESS = "203.0.113.50"
ZEN, COP = "zen.spamhaus.org", "bl.spamcop.net"
LISTS = [ZEN, COP, "psbl.surriel.com"]


def _blacklist(*listed, failed=(), inconclusive=False, codes=("127.0.0.2",), severity="critical"):
    return {
        "checked_address": ADDRESS, "providers": LISTS, "failed_providers": list(failed),
        "is_inconclusive": inconclusive, "is_blacklisted": bool(listed),
        "detected_on": [{"provider": p, "codes": list(codes), "severity": severity, "status": "open"} for p in listed],
    }


def _mail(state="answered", code=220, ptr=("mail.example.net",), confirmed=True, starttls=True, greeting=True, tls=None):
    smtp = {"state": state}
    if state == "answered":
        smtp |= {"code": code, "starttls": starttls, "greeting_matches_ptr": greeting}
        if starttls:
            smtp["tls"] = tls or {"ok": True, "days_remaining": 80, "matches_name": True}
    return {"address": ADDRESS, "reverse_dns": {"ptr": list(ptr), "forward_confirmed": confirmed}, "smtp": smtp}


def _asset(hostname=ADDRESS, hostname_type="ipv4", role=None, seen_role=None):
    return SimpleNamespace(hostname=hostname, hostname_type=hostname_type, role=role, seen_role=seen_role)


def _score(result, model=2, **kwargs):
    asset = kwargs.pop("asset", None) or _asset()
    return summarize(asset, result, risk_model=model, **kwargs)["risk"]


def _points(score):
    return {item["factor"]: item["points"] for item in score["factors"]}


DOWN_WEB = {"is_up": False, "reason": "Connection refused"}
UP_WEB = {"is_up": True, "status_code": 200}


# --- roles ---------------------------------------------------------------------------

@pytest.mark.parametrize("asset, result, expected", [
    (_asset(), {"mail_server": _mail()}, "mail"),
    (_asset(), {"mail_server": _mail("closed"), "server_status": UP_WEB}, "web"),
    (_asset("example.com", "domain"), {"server_status": UP_WEB}, "domain"),
    (_asset("mail.example.com", "domain"), {"mail_server": _mail()}, "mail"),
    (_asset("www.example.com", "domain"), {"server_status": UP_WEB}, None),
    # A timeout on 25 is usually a filter on this side, so it proves nothing.
    (_asset(), {"mail_server": _mail("no_answer"), "server_status": UP_WEB}, None),
    (_asset(), {}, None),
])
def test_the_role_comes_from_what_the_checks_saw(asset, result, expected):
    assert roles.observed_role(asset, result) == expected


def test_a_chosen_role_beats_what_was_seen():
    assert roles.role_of(_asset(role="web", seen_role="mail"), {"mail_server": _mail()}) == ("web", "set")


def test_a_mail_server_keeps_its_role_when_port_25_stops_answering():
    # The latest check alone would call this a web server, and score a dead
    # mail server as healthy at the moment it died.
    asset = _asset(seen_role="mail")
    result = {"mail_server": _mail("closed"), "server_status": UP_WEB}
    roles.remember_role(asset, result)
    assert asset.seen_role == "mail"
    score = _score(result, asset=asset)
    assert score["role"] == "mail"
    assert _points(score)["reachability"] == 18


# --- what score 2 counts ---------------------------------------------------------------

def test_the_weights_add_up_to_100():
    assert sum(risk2.FACTOR_WEIGHTS.values()) == 100


def test_a_mail_server_is_not_scored_on_its_website():
    result = {"mail_server": _mail(), "server_status": DOWN_WEB, "ssl": {"valid": False, "days_remaining": -4}}
    assert _score(result, model=1)["score"] == 34     # down and expired, for a healthy mail server
    score = _score(result)
    assert score["score"] == 0
    assert any("because this is a mail server" in item["reason"] for item in score["not_scored"])


def test_a_silent_port_25_is_named_and_not_scored():
    score = _score({"mail_server": _mail("no_answer")}, asset=_asset(role="mail"))
    assert "reachability" not in _points(score)
    assert any(item["factor"] == "reachability" and "no answer" in item["reason"] for item in score["not_scored"])


def test_a_mail_role_without_the_check_says_so():
    score = _score({"blacklist": _blacklist()}, asset=_asset(role="mail"))
    assert score["score"] == 0
    assert any("has not run" in item["reason"] for item in score["not_scored"])


def test_range_policy_counts_for_a_mail_server_and_not_a_website():
    pbl = {"blacklist": _blacklist("zen.spamhaus.org", codes=("127.0.0.10",), severity="high")}
    assert _points(_score(pbl, asset=_asset(role="mail")))["blacklist"] > 20
    website = _score(pbl, asset=_asset(role="web"))
    assert website["score"] == 0
    assert "provider's range" in website["not_scored"][0]["reason"]
    # Nobody has said what this one is, so nothing is left out.
    assert _points(_score(pbl))["blacklist"] > 20


def test_a_spamhaus_answer_with_two_codes_is_not_only_range_policy():
    both = {"blacklist": _blacklist("zen.spamhaus.org", codes=("127.0.0.10", "127.0.0.4"))}
    assert _points(_score(both, asset=_asset(role="web")))["blacklist"] > 20


def test_mail_setup_is_scored_from_the_mail_check():
    good = _score({"mail_server": _mail()})
    no_ptr = _score({"mail_server": _mail(ptr=(), confirmed=False)})
    everything = _score({
        "mail_server": _mail(ptr=(), confirmed=False, starttls=False, greeting=False),
        "email_security": {"grade": "F"},
    })
    assert good["score"] == 0
    assert _points(no_ptr)["mail_config"] == pytest.approx(9.8)
    assert _points(everything)["mail_config"] <= 14
    assert everything["factors"][0]["detail"].startswith("email security grade F; no reverse DNS")


def test_the_mail_certificate_is_the_one_that_counts():
    expiring = _score({"mail_server": _mail(tls={"ok": True, "days_remaining": 2, "matches_name": True}),
                       "ssl": {"valid": True, "days_remaining": 300}})
    assert expiring["factors"][0]["detail"] == "mail certificate expires in 2 d"
    wrong_name = _score({"mail_server": _mail(tls={"ok": True, "days_remaining": 80, "matches_name": False})})
    assert "does not name this server" in wrong_name["factors"][0]["detail"]


def test_a_listing_that_came_back_counts_for_more():
    result = {"blacklist": _blacklist("bl.spamcop.net", severity="medium")}
    fresh = _score(result)
    returned = _score(result, relisted=frozenset({"bl.spamcop.net"}))
    assert returned["score"] > fresh["score"]
    assert "1 back after removal" in returned["factors"][0]["detail"]


def test_a_later_removal_that_worked_settles_a_relisting():
    day = datetime(2026, 12, 1, tzinfo=UTC)

    def request(asked, cleared=None, relisted=None):
        return RemovalRequest(provider="bl.spamcop.net", requested_at=day + timedelta(days=asked),
                              cleared_at=cleared and day + timedelta(days=cleared),
                              relisted_at=relisted and day + timedelta(days=relisted))

    first, waiting, worked = request(0, 1, 5), request(6), request(6, 8)
    assert relisted_providers([first]) == {"bl.spamcop.net"}
    assert relisted_providers([first, waiting]) == {"bl.spamcop.net"}
    assert relisted_providers([first, worked]) == frozenset()
    # As it stood on day 3, before the list took it back.
    assert relisted_providers([first], day + timedelta(days=3)) == frozenset()


# --- score 1 stays put -----------------------------------------------------------------

def test_score_1_is_the_default_and_unchanged():
    result = {"blacklist": _blacklist("zen.spamhaus.org"), "server_status": DOWN_WEB,
              "email_security": {"grade": "D"}, "mail_server": _mail("closed")}
    health = summarize(_asset(role="mail"), result)
    assert health["risk"] == risk.risk_score(health)
    assert health["risk_model"] == 1
    assert "risk_compare" not in health


def test_the_comparison_explains_each_difference():
    result = {"mail_server": _mail("closed"), "server_status": DOWN_WEB, "email_security": {"grade": "F"}}
    compare = summarize(_asset(seen_role="mail"), result, compare_risk=True)["risk_compare"]
    why = {change["factor"]: change["why"] for change in compare["changes"]}
    assert why["reachability"] == "port 25 refuses connections"
    assert why["mail_config"] == "worth up to 14 now, 8 before"
    lost = summarize(_asset(role="mail"), {"mail_server": _mail(), "server_status": DOWN_WEB}, compare_risk=True)
    assert lost["risk_compare"]["changes"][0]["why"] == "not counted: the website, because this is a mail server"


# --- the API ------------------------------------------------------------------------------

@pytest.fixture
def asset(client, admin_headers):
    response = client.post("/hostname/", json={"hostname_type": "ipv4", "hostname": ADDRESS, "check_blacklist": False,
                                               "check_mail_server": False}, headers=admin_headers)
    assert response.status_code == 200, response.text
    return response.json()


def _store(asset_id, *checks):
    """Save (days ago, result) checks as the monitor would have."""
    now = datetime.now(UTC)
    with SessionLocal() as db:
        hostname = db.get(Hostname, asset_id)
        for days, result in checks:
            record_check(db, hostname, result, notify=False)
            check = db.query(CheckHistory).order_by(CheckHistory.id.desc()).first()
            check.created = now - timedelta(days=days)
            db.commit()


def test_the_setting_switches_the_score_for_everyone(client, admin_headers, asset):
    _store(asset["id"], (0, {"mail_server": _mail("closed"), "server_status": DOWN_WEB}))
    client.put(f"/hostname/{asset['id']}", json={**asset, "role": "mail"}, headers=admin_headers)
    assert client.get("/settings/risk/", headers=admin_headers).json() == {"risk_model": 1}
    before = client.get("/hostname/page/", headers=admin_headers).json()["items"][0]["health"]
    assert (before["risk_model"], before["risk"]["score"]) == (1, 20)

    assert client.put("/settings/risk/", json={"risk_model": 2}, headers=admin_headers).json() == {"risk_model": 2}
    after = client.get("/hostname/page/", headers=admin_headers).json()["items"][0]["health"]
    assert (after["risk_model"], after["risk"]["score"]) == (2, 18)
    assert client.put("/settings/risk/", json={"risk_model": 3}, headers=admin_headers).status_code == 422


def test_only_an_admin_switches_the_score(client, admin_headers):
    client.post("/user/create/", json={"username": "bob", "password": "Bob-password-1", "email": "bob@example.net"},
                headers=admin_headers)
    login = client.post("/user/login/", json={"username": "bob", "password": "Bob-password-1"}).json()
    bob = {"Authorization": f"Bearer {login['access']}"}
    assert client.get("/settings/risk/", headers=bob).status_code == 200
    assert client.put("/settings/risk/", json={"risk_model": 2}, headers=bob).status_code == 403


def test_the_preview_lists_only_what_would_change(client, admin_headers, asset):
    other = client.post("/hostname/", json={"hostname_type": "ipv4", "hostname": "203.0.113.60", "check_blacklist": False,
                                            "check_mail_server": False}, headers=admin_headers).json()
    _store(asset["id"], (0, {"mail_server": _mail(), "server_status": DOWN_WEB}))
    _store(other["id"], (0, {"blacklist": _blacklist()}))
    preview = client.get("/hostname/risk-preview/", headers=admin_headers).json()
    assert (preview["risk_model"], preview["scored"], preview["changed"]) == (1, 2, 1)
    assert preview["roles"] == {"mail": 1, "web": 0, "domain": 0, "unknown": 1}
    [row] = preview["rows"]
    assert (row["hostname"], row["role"], row["score_1"], row["score_2"]) == (ADDRESS, "mail", 20, 0)
    assert row["changes"][0]["why"].startswith("not counted: the website")


def test_an_asset_carries_both_scores(client, admin_headers, asset):
    _store(asset["id"], (0, {"mail_server": _mail("closed")}))
    health = client.get(f"/hostname/{asset['id']}", headers=admin_headers).json()["health"]
    assert set(health["risk_compare"]) == {"1", "2", "changes"}
    assert health["risk"] == health["risk_compare"]["1"]


def test_a_role_survives_an_update_that_does_not_mention_it(client, admin_headers, asset):
    url = f"/hostname/{asset['id']}"
    assert client.put(url, json={**asset, "role": "mail"}, headers=admin_headers).json()["role"] == "mail"
    old_script = {key: value for key, value in asset.items() if key != "role"}
    assert client.put(url, json=old_script, headers=admin_headers).json()["role"] == "mail"
    assert client.put(url, json={**asset, "role": None}, headers=admin_headers).json()["role"] is None
    assert client.put(url, json={**asset, "role": "printer"}, headers=admin_headers).status_code == 422


def test_a_new_target_forgets_what_the_old_one_was(client, admin_headers, asset):
    _store(asset["id"], (0, {"mail_server": _mail()}))
    client.put(f"/hostname/{asset['id']}", json={**asset, "hostname": "203.0.113.51"}, headers=admin_headers)
    with SessionLocal() as db:
        assert db.get(Hostname, asset["id"]).seen_role is None


def test_a_new_target_does_not_inherit_a_listing(client, admin_headers, asset):
    _store(asset["id"], (0, {"blacklist": _blacklist(ZEN)}))
    client.put(f"/hostname/{asset['id']}", json={**asset, "hostname": "203.0.113.51"}, headers=admin_headers)
    _store(asset["id"], (0, {"blacklist": _blacklist(failed=[ZEN])}))
    assert client.get(f"/hostname/{asset['id']}", headers=admin_headers).json()["is_blacklisted"] is False
    _store(asset["id"], (0, {"blacklist": _blacklist(ZEN)}))
    assert _events(client, admin_headers, asset) == ["blacklist.listed", "blacklist.listed"]


# --- history and movers ----------------------------------------------------------------------

def _history(client, headers, asset, **params):
    response = client.get(f"/hostname/{asset['id']}/risk-history/", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_history_names_each_big_move(client, admin_headers, asset):
    _store(asset["id"], (4, {"blacklist": _blacklist()}), (3, {"blacklist": _blacklist("zen.spamhaus.org")}),
           (2, {"blacklist": _blacklist("zen.spamhaus.org")}), (1, {"blacklist": _blacklist()}))
    history = _history(client, admin_headers, asset)
    assert [point["score"] for point in history["points"]] == [0, 32, 32, 0]
    assert [(move["from"], move["to"], move["reason"]) for move in history["moves"]] == [
        (0, 32, "Listed on Spamhaus ZEN"), (32, 0, "Cleared from Spamhaus ZEN"),
    ]


def test_a_check_that_got_no_answer_is_a_gap_and_not_a_recovery(client, admin_headers, asset):
    _store(asset["id"], (3, {"blacklist": _blacklist("zen.spamhaus.org")}),
           (2, {"blacklist": _blacklist(failed=LISTS, inconclusive=True)}),
           (1, {"blacklist": _blacklist("zen.spamhaus.org")}))
    history = _history(client, admin_headers, asset)
    assert [point["score"] for point in history["points"]] == [32, None, 32]
    assert history["moves"] == []


def test_the_listing_list_going_silent_is_a_gap_too(client, admin_headers, asset):
    # The others answered, so the check was conclusive. It says nothing of ZEN.
    listed, silent = {"blacklist": _blacklist(ZEN)}, {"blacklist": _blacklist(failed=[ZEN])}
    _store(asset["id"], (9, listed), (2, silent), (1, silent))
    for model in (1, 2):
        history = _history(client, admin_headers, asset, model=model)
        assert [point["score"] is None for point in history["points"]] == [False, True, True]
        assert history["moves"] == []
        # Also when the check that found it is just off the chart.
        assert [point["score"] for point in _history(client, admin_headers, asset, model=model, limit=2)["points"]] == [None, None]
    movers = client.get("/hostname/movers/", headers=admin_headers).json()
    assert movers["up"] == [] and movers["down"] == []


@pytest.mark.parametrize("model", [1, 2])
def test_an_asset_says_which_list_stopped_answering(client, admin_headers, asset, model):
    client.put("/settings/risk/", json={"risk_model": model}, headers=admin_headers)
    _store(asset["id"], (1, {"blacklist": _blacklist(ZEN)}), (0, {"blacklist": _blacklist(failed=[ZEN])}))
    health = client.get("/hostname/page/", headers=admin_headers).json()["items"][0]["health"]
    assert health["status"] == "warning"
    assert "No answer from Spamhaus ZEN, which had it listed" in [item["message"] for item in health["issues"]]
    assert health["risk"]["not_scored"] == [{"factor": "blacklist", "reason": "no answer from Spamhaus ZEN, which had it listed"}]


def test_a_failed_certificate_check_is_not_reported_as_fixed(client, admin_headers, asset):
    _store(asset["id"], (2, {"ssl": {"valid": False, "days_remaining": -1}}),
           (1, {"ssl": {"error": "Connection timed out."}}))
    assert _history(client, admin_headers, asset)["moves"] == []


def test_old_checks_are_scored_as_of_their_own_date(client, admin_headers, asset):
    expiry = (datetime.now(UTC) + timedelta(days=5)).date().isoformat()
    whois = {"whois": {"expiry_date": expiry}}
    _store(asset["id"], (60, whois), (0, whois))
    assert [point["score"] for point in _history(client, admin_headers, asset)["points"]] == [0, 10]


def test_history_can_be_read_under_either_model(client, admin_headers, asset):
    client.put(f"/hostname/{asset['id']}", json={**asset, "role": "mail"}, headers=admin_headers)
    _store(asset["id"], (1, {"mail_server": _mail("closed")}))
    assert _history(client, admin_headers, asset)["points"][0]["score"] == 0
    assert _history(client, admin_headers, asset, model=2)["points"][0]["score"] == 18


def test_movers_compare_with_a_week_ago(client, admin_headers, asset):
    _store(asset["id"], (30, {"blacklist": _blacklist("zen.spamhaus.org")}), (9, {"blacklist": _blacklist()}),
           (1, {"blacklist": _blacklist("bl.spamcop.net", severity="medium")}))
    movers = client.get("/hostname/movers/", headers=admin_headers).json()
    assert movers["down"] == []
    [up] = movers["up"]
    assert (up["hostname"], up["from"], up["reason"]) == (ADDRESS, 0, "Listed on SpamCop")
    # Against 30 days ago the same asset improved.
    month = client.get("/hostname/movers/", params={"days": 20}, headers=admin_headers).json()
    assert month["up"] == [] and month["down"][0]["change"] < 0


def test_movers_are_empty_without_anything_to_compare(client, admin_headers, asset):
    assert client.get("/hostname/movers/", headers=admin_headers).json() == {"days": 7, "model": 1, "up": [], "down": []}


def test_history_of_another_account_is_not_readable(client, admin_headers, asset):
    client.post("/user/create/", json={"username": "bob", "password": "Bob-password-1", "email": "bob@example.net"},
                headers=admin_headers)
    login = client.post("/user/login/", json={"username": "bob", "password": "Bob-password-1"}).json()
    bob = {"Authorization": f"Bearer {login['access']}"}
    assert client.get(f"/hostname/{asset['id']}/risk-history/", headers=bob).status_code == 404
    assert client.get("/hostname/movers/", headers=bob).json()["up"] == []


# --- listings through a check that got no answer (fixed in 1.7) --------------------------------

def _events(client, headers, asset):
    events = client.get("/events/", headers=headers).json()
    return [event["event_type"] for event in reversed(events)]


def test_an_inconclusive_check_does_not_list_the_asset_again(client, admin_headers, asset):
    listed, silent = _blacklist("zen.spamhaus.org"), _blacklist(failed=LISTS, inconclusive=True)
    _store(asset["id"], *((0, {"blacklist": result}) for result in (listed, silent, listed, silent, _blacklist())))
    assert _events(client, admin_headers, asset) == ["blacklist.listed", "blacklist.delisted"]


def test_a_list_that_does_not_answer_has_not_delisted_anything(client, admin_headers, asset):
    _store(asset["id"], (0, {"blacklist": _blacklist("zen.spamhaus.org")}),
           (0, {"blacklist": _blacklist(failed=["zen.spamhaus.org"])}))
    assert _events(client, admin_headers, asset) == ["blacklist.listed"]
    assert client.get(f"/hostname/{asset['id']}", headers=admin_headers).json()["is_blacklisted"] is True


def test_alerts_are_not_repeated_after_an_inconclusive_check(client, admin_headers, asset):
    with SessionLocal() as db:
        db.get(Hostname, asset["id"]).is_alert_enabled = True
        db.commit()
    with mock.patch("app.services.monitoring.threading.Thread") as thread, SessionLocal() as db:
        hostname = db.get(Hostname, asset["id"])
        for result in (_blacklist("zen.spamhaus.org"), _blacklist(failed=LISTS, inconclusive=True), _blacklist("zen.spamhaus.org")):
            record_check(db, hostname, {"blacklist": result})
    assert thread.call_count == 1


SILENT = _blacklist(failed=LISTS, inconclusive=True)
PARTLY = _blacklist(ZEN, failed=LISTS[1:], inconclusive=True)


@pytest.mark.parametrize("checks, logged", [
    # First seen by a check too thin to report it: still news to the next one.
    ([_blacklist(), PARTLY, _blacklist(ZEN)], ["listed"]),
    ([_blacklist(), PARTLY, SILENT, _blacklist(ZEN)], ["listed"]),
    ([_blacklist(COP), _blacklist(COP, ZEN, inconclusive=True), _blacklist(COP, ZEN)], ["listed", "listed"]),
    # However long a list stays silent, its listing is neither cleared nor new.
    ([_blacklist(ZEN), *[SILENT] * 12, _blacklist(ZEN)], ["listed"]),
    ([_blacklist(ZEN), *[SILENT] * 12, _blacklist()], ["listed", "delisted"]),
    ([_blacklist(ZEN), *[_blacklist(failed=[ZEN])] * 12, _blacklist()], ["listed", "delisted"]),
    ([_blacklist(ZEN), *[_blacklist(failed=[ZEN])] * 12, _blacklist(ZEN)], ["listed"]),
])
def test_every_listing_is_logged_once_and_every_clearing(client, admin_headers, asset, checks, logged):
    _store(asset["id"], *((0, {"blacklist": result}) for result in checks))
    assert _events(client, admin_headers, asset) == [f"blacklist.{kind}" for kind in logged]


@pytest.mark.parametrize("was_blacklisted, logged", [(False, ["blacklist.listed"]), (True, [])])
def test_the_first_check_after_the_upgrade_goes_by_what_1_6_said(client, admin_headers, asset, was_blacklisted, logged):
    # 1.6 called a listing over when its list went silent, and told the user so.
    with SessionLocal() as db:
        hostname = db.get(Hostname, asset["id"])
        hostname.open_listings, hostname.is_blacklisted = None, was_blacklisted
        db.add_all([CheckHistory(hostname_id=hostname.id, status="historical", result={"blacklist": _blacklist(ZEN)}),
                    CheckHistory(hostname_id=hostname.id, result={"blacklist": SILENT if was_blacklisted else _blacklist(failed=[ZEN])})])
        db.commit()
    _store(asset["id"], (0, {"blacklist": _blacklist(ZEN)}))
    assert _events(client, admin_headers, asset) == logged


def test_a_list_no_longer_asked_lets_go_of_its_listing(client, admin_headers, asset):
    _store(asset["id"], (0, {"blacklist": _blacklist(ZEN)}), (0, {"blacklist": _blacklist() | {"providers": LISTS[1:]}}))
    assert client.get(f"/hostname/{asset['id']}", headers=admin_headers).json()["is_blacklisted"] is False
    assert _events(client, admin_headers, asset) == ["blacklist.listed"]


@pytest.mark.parametrize("result", [{"blacklist": SILENT}, {"blacklist": {"error": "DNS failure"}}, {"ssl": {"valid": True}}])
def test_a_check_that_says_nothing_leaves_the_status_alone(client, admin_headers, asset, result):
    # Upgraded while listed, with no stored check left to say where.
    with SessionLocal() as db:
        hostname = db.get(Hostname, asset["id"])
        hostname.open_listings, hostname.is_blacklisted = None, True
        db.commit()
    _store(asset["id"], (0, result))
    assert client.get(f"/hostname/{asset['id']}", headers=admin_headers).json()["is_blacklisted"] is True
    assert _events(client, admin_headers, asset) == []
