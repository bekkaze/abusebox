"""How an asset's risk score moved, worked out from the checks already stored.

Nothing is stored for this. Every saved check holds the evidence the score is
built from, so old checks are scored when they are read. That gives the chart
a past on the day an install upgrades, and a correction to the scoring applies
to the whole line rather than leaving a step in it.

Two things keep the line honest:

* The whole line uses one score model and the asset's role as it is now. Points
  scored different ways would show moves that never happened.
* A check that got no answer is not a recovery. A blacklist run that was
  inconclusive leaves a gap, and any other check that failed is left out when a
  move is explained, so "certificate check timed out" is never reported as the
  certificate being fixed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.timeutil import as_utc, naive_utc, to_utc_iso
from app.models import CheckHistory, Hostname, RemovalRequest
from app.services.dnsbl import describe_listing
from app.services.health import blacklist_state, domain_expiry_days, server_state, split_result, ssl_state, summarize
from app.services.removals import relisted_providers, requests_by_asset
from app.services.roles import UNKNOWN, role_of

# Points a score has to move by to be worth naming. Smaller steps are a
# certificate one day closer to expiry.
MOVE_THRESHOLD = 10

FACTOR_NAMES = {
    "blacklist": "Blacklists",
    "reachability": "Reachability",
    "certificate": "Certificate",
    "domain": "Domain registration",
    "email_auth": "Email authentication",
    "mail_config": "Mail setup",
    "reputation": "AbuseIPDB reputation",
}


class _FixedRole:
    """An asset for scoring an old check: the same one, with today's role."""

    def __init__(self, hostname: Hostname, role: str):
        self.hostname = hostname.hostname
        self.hostname_type = hostname.hostname_type
        self.role = role
        self.seen_role = None


def _current_role(hostname: Hostname, latest: dict | None) -> str:
    return role_of(hostname, split_result(latest))[0]


def _unanswered(parts: dict, result: dict | None, model: int, role: str) -> set[str]:
    """Factors this check says nothing about, because their check failed."""
    missing = set()
    if "blacklist" in parts:
        state = blacklist_state(result)
        if state is None or state["inconclusive"]:
            missing.add("blacklist")
    mail = parts.get("mail_server")
    if model == 2 and role == "mail":
        smtp = (mail.get("smtp") or {}) if isinstance(mail, dict) and not mail.get("error") else {}
        if smtp.get("state") not in ("answered", "closed", "no_greeting"):
            missing |= {"reachability", "certificate", "mail_config"}
        elif not isinstance(smtp.get("tls"), dict):
            missing.add("certificate")
    else:
        if server_state(result) is None:
            missing.add("reachability")
        if ssl_state(result) is None:
            missing.add("certificate")
    email = parts.get("email_security")
    if not isinstance(email, dict) or email.get("error") or not email.get("grade"):
        if model == 1:
            missing.add("email_auth")
        elif role != "mail":
            missing.add("mail_config")
    if domain_expiry_days(result) is None:
        missing.add("domain")
    abuse = parts.get("abuseipdb")
    if not isinstance(abuse, dict) or not isinstance(abuse.get("abuse_confidence_score"), int):
        missing.add("reputation")
    return missing


def score_check(
    hostname: Hostname, check: CheckHistory, *, model: int, role: str, requests: list[RemovalRequest],
) -> dict[str, Any]:
    """One stored check, scored as of the moment it was made."""
    created = as_utc(check.created)
    parts = split_result(check.result)
    health = summarize(
        _FixedRole(hostname, role), check.result, now=created, risk_model=model,
        relisted=relisted_providers(requests, created),
    )
    unanswered = _unanswered(parts, check.result, model, role)
    state = blacklist_state(check.result)
    return {
        "check_id": check.id,
        "date": to_utc_iso(created),
        "score": None if "blacklist" in unanswered else health["risk"]["score"],
        "factors": {item["factor"]: item for item in health["risk"]["factors"]},
        "unanswered": unanswered,
        "listed": set(state["listed"]) if state else set(),
    }


def _names(providers: set[str]) -> str:
    names = sorted(describe_listing(provider, [])["name"] for provider in providers)
    return ", ".join(names[:2]) + (f" and {len(names) - 2} more" if len(names) > 2 else "")


def explain_move(before: dict[str, Any], after: dict[str, Any]) -> str | None:
    """The one thing that moved the score most, comparing only factors both
    checks have an answer for. None when nothing comparable moved."""
    shared = set(FACTOR_NAMES) - before["unanswered"] - after["unanswered"]
    deltas = {
        name: after["factors"].get(name, {}).get("points", 0) - before["factors"].get(name, {}).get("points", 0)
        for name in shared
    }
    direction = (after["score"] or 0) - (before["score"] or 0)
    moved = {name: delta for name, delta in deltas.items() if delta * direction > 0}
    if not moved:
        return None
    lead = max(moved, key=lambda name: abs(moved[name]))
    if lead == "blacklist":
        added, removed = after["listed"] - before["listed"], before["listed"] - after["listed"]
        if direction > 0 and added:
            return f"Listed on {_names(added)}"
        if direction < 0 and removed:
            return f"Cleared from {_names(removed)}"
        return "Listing severity changed"
    if direction < 0 and lead not in after["factors"]:
        return f"{FACTOR_NAMES[lead]} recovered"
    detail = (after["factors"].get(lead) or before["factors"].get(lead) or {}).get("detail") or FACTOR_NAMES[lead]
    return detail[:1].upper() + detail[1:]


def risk_history(db: Session, hostname: Hostname, *, model: int, limit: int = 100) -> dict[str, Any]:
    """Scores for the asset's last *limit* checks, oldest first, and the moves."""
    checks = (
        db.query(CheckHistory)
        .filter(CheckHistory.hostname_id == hostname.id)
        .order_by(CheckHistory.created.desc(), CheckHistory.id.desc())
        .limit(limit)
        .all()
    )[::-1]
    requests = requests_by_asset(db, [hostname.id]).get(hostname.id, [])
    role = _current_role(hostname, checks[-1].result) if checks else UNKNOWN

    points, moves = [], []
    last = None
    for check in checks:
        point = score_check(hostname, check, model=model, role=role, requests=requests)
        points.append({
            "check_id": point["check_id"], "date": point["date"], "score": point["score"],
            "unanswered": sorted(FACTOR_NAMES[name] for name in point["unanswered"] if name == "blacklist"),
        })
        if point["score"] is None:
            continue
        if last is not None and abs(point["score"] - last["score"]) >= MOVE_THRESHOLD:
            reason = explain_move(last, point)
            if reason:
                moves.append({"check_id": point["check_id"], "date": point["date"],
                              "from": last["score"], "to": point["score"], "reason": reason})
        last = point
    return {"hostname_id": hostname.id, "model": model, "points": points, "moves": moves}


def biggest_movers(db: Session, user_id: int, *, model: int, days: int = 7, limit: int = 5,
                   now: datetime | None = None) -> dict[str, Any]:
    """Assets whose score moved most over the last *days*, both ways.

    Compared with the last check made before the window. An asset added inside
    it is compared with its first check, and `since` says so.
    """
    now = now or datetime.now(UTC)
    cutoff = naive_utc(now - timedelta(days=days))
    hostnames = {row.id: row for row in db.query(Hostname).filter(Hostname.user_id == user_id).all()}
    result: dict[str, Any] = {"days": days, "model": model, "up": [], "down": []}
    if not hostnames:
        return result

    def check_ids(aggregate, *conditions) -> dict[int, int]:
        rows = (
            db.query(CheckHistory.hostname_id, aggregate)
            .join(Hostname, Hostname.id == CheckHistory.hostname_id)
            .filter(Hostname.user_id == user_id, *conditions)
            .group_by(CheckHistory.hostname_id)
        )
        return dict(rows.all())

    latest = check_ids(func.max(CheckHistory.id))
    baseline = check_ids(func.min(CheckHistory.id)) | check_ids(func.max(CheckHistory.id), CheckHistory.created <= cutoff)
    pairs = {pk: (baseline[pk], latest[pk]) for pk in latest if baseline.get(pk) not in (None, latest[pk])}
    if not pairs:
        return result

    wanted = [check_id for pair in pairs.values() for check_id in pair]
    checks: dict[int, CheckHistory] = {}
    for start in range(0, len(wanted), 500):
        chunk = wanted[start:start + 500]
        checks |= {row.id: row for row in db.query(CheckHistory).filter(CheckHistory.id.in_(chunk)).all()}
    requests = requests_by_asset(db, list(pairs))

    moves = []
    for pk, (first_id, last_id) in pairs.items():
        first, last = checks.get(first_id), checks.get(last_id)
        if first is None or last is None:
            continue  # pruned between the queries
        hostname = hostnames[pk]
        role = _current_role(hostname, last.result)
        before = score_check(hostname, first, model=model, role=role, requests=requests.get(pk, []))
        after = score_check(hostname, last, model=model, role=role, requests=requests.get(pk, []))
        if before["score"] is None or after["score"] is None or before["score"] == after["score"]:
            continue
        reason = explain_move(before, after)
        if reason is None:
            continue
        moves.append({"hostname_id": pk, "hostname": hostname.hostname, "from": before["score"], "to": after["score"],
                      "change": after["score"] - before["score"], "reason": reason, "since": before["date"]})
    moves.sort(key=lambda move: (-abs(move["change"]), move["hostname"]))
    result["up"] = [move for move in moves if move["change"] > 0][:limit]
    result["down"] = [move for move in moves if move["change"] < 0][:limit]
    return result
