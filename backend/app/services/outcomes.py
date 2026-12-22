"""What monitoring achieved over a period, in totals.

How many listings appeared, how long they lasted, how long a removal request
took to work, and how often the removal held. Two equal periods side by side,
so the question "is this getting better" has an answer.

Everything is counted from the activity log and the removal requests. Some
limits are stated rather than hidden:

* AbuseBox sees a listing at the check that finds it, so a duration is only as
  fine as the check interval.
* A listing already present when its asset was added, or whose start has been
  pruned, has no known beginning. It is counted, and left out of durations.
* A removal held only if the list was asked again after 30 days and said no.
* History removed by the retention setting cannot be counted, so the result
  says which dates it covers. Deleting an asset deletes its history too.

The export carries these totals and nothing that identifies an asset, so an
operator can share it without sharing what they run.
"""

from __future__ import annotations

import csv
import io
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import __version__
from app.core.timeutil import as_utc, naive_utc, to_utc_iso
from app.models import AssetEvent, CheckHistory, Hostname, RemovalRequest
from app.services.causes import CAUSE_TEXT
from app.services.dnsbl import LISTS_BY_ZONE, describe_listing
from app.services.health import blacklist_state, split_result, unanswered_lists
from app.services.monitoring import open_listings
from app.services.removals import RELIST_WINDOW

_LISTING_EVENTS = ("blacklist.listed", "blacklist.changed", "blacklist.delisted")
_CHUNK = 500


@dataclass
class Episode:
    """One asset on one list, from the check that found it to the one that did not."""

    hostname_id: int
    provider: str
    start: datetime | None      # None: the record does not say when it began
    since: datetime             # when it can have begun at the earliest
    check_id: int | None = None
    first_check: bool = False   # found by the asset's first check, so it may be older
    end: datetime | None = None
    # Over, with no check that saw it clear: AbuseBox stopped asking that list,
    # or the asset was pointed at another address. Neither cleared nor listed.
    lost: bool = False

    @property
    def hours(self) -> float | None:
        if self.start is None or self.end is None or self.first_check:
            return None
        return (self.end - self.start).total_seconds() / 3600


@dataclass
class Period:
    start: datetime
    end: datetime

    def holds(self, when: datetime | None) -> bool:
        return when is not None and self.start <= when < self.end

    def listed_at_end(self, episode: Episode) -> bool:
        return not episode.lost and episode.since < self.end and (episode.end is None or episode.end >= self.end)

    def touches(self, episode: Episode) -> bool:
        if episode.lost:
            return self.holds(episode.start)
        return episode.since < self.end and (episode.end is None or episode.end >= self.start)


def listing_episodes(db: Session, user_id: int) -> list[Episode]:
    """Every listing the activity log knows of, squared with what is open now.

    The log alone is not enough at either end: pruning removes the start of a
    long listing, and a list AbuseBox no longer asks never logs a clearing.
    """
    assets = {asset.id: asset for asset in db.query(Hostname).filter(Hostname.user_id == user_id).all()}
    rows = (
        db.query(AssetEvent.hostname_id, AssetEvent.check_id, AssetEvent.details, AssetEvent.created)
        .join(Hostname, Hostname.id == AssetEvent.hostname_id)
        .filter(Hostname.user_id == user_id, AssetEvent.event_type.in_(_LISTING_EVENTS))
        .order_by(AssetEvent.created, AssetEvent.id)
        .all()
    )
    first_checks = _first_check_ids(db, user_id)
    episodes: list[Episode] = []
    running: dict[tuple[int, str], Episode] = {}
    cleared: dict[tuple[int, str], datetime] = {}

    def earliest(key: tuple[int, str]) -> datetime:
        return cleared.get(key) or as_utc(assets[key[0]].created)

    for hostname_id, check_id, details, created in rows:
        created = as_utc(created)
        details = details or {}
        for provider in details.get("removed") or []:
            key = (hostname_id, provider)
            episode = running.pop(key, None)
            if episode is None:
                episode = Episode(hostname_id, provider, None, earliest(key))
                episodes.append(episode)
            episode.end = cleared[key] = created
        for provider in details.get("added") or []:
            # Releases before 1.7 could log a listing again while it was open,
            # after a check that got no answer. It is the same listing.
            key = (hostname_id, provider)
            if key in running:
                continue
            running[key] = Episode(hostname_id, provider, created, created, check_id,
                                   first_check=check_id is not None and first_checks.get(hostname_id) == check_id)
            episodes.append(running[key])

    for asset in assets.values():
        for provider in open_listings(db, asset):
            key = (asset.id, provider)
            if running.pop(key, None) is None:
                episodes.append(Episode(asset.id, provider, None, earliest(key)))
    for episode in running.values():
        episode.lost = True
    return episodes


def _first_check_ids(db: Session, user_id: int) -> dict[int, int]:
    return dict(
        db.query(CheckHistory.hostname_id, func.min(CheckHistory.id))
        .join(Hostname, Hostname.id == CheckHistory.hostname_id)
        .filter(Hostname.user_id == user_id)
        .group_by(CheckHistory.hostname_id)
        .all()
    )


def _causes(db: Session, episodes: list[Episode]) -> dict[int, str]:
    """The cause class of each new listing, keyed by its place in *episodes*.

    Read from the codes in the check that found it. Where that check has been
    pruned, a list with one cause still answers, and one whose codes mean
    different things (Spamhaus) is "unknown" rather than guessed at.
    """
    ids = sorted({episode.check_id for episode in episodes if episode.check_id})
    codes: dict[tuple[int, str], list[str]] = {}
    for start in range(0, len(ids), _CHUNK):
        rows = db.query(CheckHistory.id, CheckHistory.result).filter(CheckHistory.id.in_(ids[start:start + _CHUNK]))
        for check_id, result in rows:
            blacklist = split_result(result).get("blacklist")
            for entry in (blacklist.get("detected_on") or []) if isinstance(blacklist, dict) else []:
                codes[(check_id, entry.get("provider"))] = entry.get("codes") or []
    found = {}
    for index, episode in enumerate(episodes):
        known = codes.get((episode.check_id, episode.provider))
        causes = [] if not known and _several_causes(episode.provider) else describe_listing(episode.provider, known or [])["causes"]
        found[index] = causes[0] if causes else "unknown"
    return found


def _several_causes(provider: str) -> bool:
    meta = LISTS_BY_ZONE.get(provider)
    return meta is not None and len({meta.cause, *(entry[2] for entry in (meta.codes or {}).values() if len(entry) > 2)}) > 1


def _median(values: list[float]) -> float | None:
    return round(median(values), 1) if values else None


def _share(part: int, whole: int) -> int | None:
    return round(100 * part / whole) if whole else None


# Checks to look through for one that says whether a removal lasted.
_FOLLOW_UP_CHECKS = 20


def _followed_up(db: Session, request: RemovalRequest) -> bool:
    """Whether the list was asked again once the window was over, and said no.

    A removal nobody watched has not held as far as AbuseBox knows. Monitoring
    may have been off, or the list silent ever since.
    """
    due = as_utc(request.cleared_at) + RELIST_WINDOW
    after = db.query(CheckHistory.result).filter(
        CheckHistory.hostname_id == request.hostname_id, CheckHistory.created >= naive_utc(due))
    first = after.order_by(CheckHistory.created, CheckHistory.id).limit(_FOLLOW_UP_CHECKS).all()
    # And the newest, for a list that was silent through all of those.
    newest = after.order_by(CheckHistory.created.desc(), CheckHistory.id.desc()).limit(1).all()
    for (result,) in first + newest:
        state = blacklist_state(result)
        if state is None or request.provider not in state["providers"]:
            continue
        if request.provider in state["listed"]:
            return False
        if request.provider not in unanswered_lists(result):
            return True
    return False


def _summarize(db: Session, period: Period, episodes: list[Episode], requests: list[RemovalRequest]) -> dict[str, Any]:
    new = [e for e in episodes if period.holds(e.start)]
    ended = [e for e in episodes if period.holds(e.end)]

    asked = [r for r in requests if period.holds(as_utc(r.requested_at))]
    cleared = [r for r in requests if period.holds(as_utc(r.cleared_at))]
    relisted = [r for r in requests if period.holds(as_utc(r.relisted_at))]
    due = [r for r in requests
           if r.cleared_at and not r.relisted_at and period.holds(as_utc(r.cleared_at) + RELIST_WINDOW)]
    held = [r for r in due if _followed_up(db, r)]
    return {
        "start": to_utc_iso(period.start),
        "end": to_utc_iso(period.end),
        "new_listings": len(new),
        "listings_cleared": len(ended),
        "still_listed": sum(1 for e in episodes if period.listed_at_end(e)),
        "assets_affected": len({e.hostname_id for e in episodes if period.touches(e)}),
        "median_hours_listed": _median([e.hours for e in ended if e.hours is not None]),
        "removals": {
            "requested": len(asked),
            "requested_against_advice": sum(1 for r in asked if r.readiness == "blocked"),
            "cleared": len(cleared),
            "median_hours_to_clear": _median([
                (as_utc(r.cleared_at) - as_utc(r.requested_at)).total_seconds() / 3600 for r in cleared
            ]),
            "held": len(held),
            "relisted": len(relisted),
            "not_known": len(due) - len(held),
            "held_percent": _share(len(held), len(held) + len(relisted)),
        },
    }


def _by_list(period: Period, episodes: list[Episode], requests: list[RemovalRequest]) -> list[dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = defaultdict(lambda: {"new": 0, "cleared": 0, "still_listed": 0, "relisted": 0, "hours": []})
    for episode in episodes:
        if period.holds(episode.start):
            rows[episode.provider]["new"] += 1
        if period.holds(episode.end):
            rows[episode.provider]["cleared"] += 1
            if episode.hours is not None:
                rows[episode.provider]["hours"].append(episode.hours)
        if period.listed_at_end(episode):
            rows[episode.provider]["still_listed"] += 1
    for request in requests:
        if period.holds(as_utc(request.relisted_at)):
            rows[request.provider]["relisted"] += 1
    listed = [
        {"provider": provider, "name": describe_listing(provider, [])["name"], "new": row["new"], "cleared": row["cleared"],
         "still_listed": row["still_listed"], "median_hours_listed": _median(row["hours"]), "relisted": row["relisted"]}
        for provider, row in rows.items()
    ]
    return sorted(listed, key=lambda row: (-row["new"], -row["still_listed"], row["name"].lower()))


def _over_time(period: Period, episodes: list[Episode]) -> list[dict[str, Any]]:
    """New and cleared listings per bucket: a day up to 31 days, else a week."""
    days = (period.end - period.start).total_seconds() / 86400
    step = timedelta(days=1 if days <= 31 else 7)
    buckets = []
    at = period.start
    while at < period.end:
        bucket = Period(at, min(at + step, period.end))
        buckets.append({
            "start": to_utc_iso(bucket.start),
            "new": sum(1 for e in episodes if bucket.holds(e.start)),
            "cleared": sum(1 for e in episodes if bucket.holds(e.end)),
        })
        at += step
    return buckets


def outcomes(db: Session, user_id: int, *, start: datetime, end: datetime, retention_days: int = 0,
             now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    start, end = as_utc(start), as_utc(end)
    period = Period(start, end)
    before = Period(start - (end - start), start)

    episodes = listing_episodes(db, user_id)
    requests = (
        db.query(RemovalRequest).join(Hostname, Hostname.id == RemovalRequest.hostname_id)
        .filter(Hostname.user_id == user_id).all()
    )
    hostnames = db.query(Hostname.created, Hostname.is_monitor_enabled).filter(Hostname.user_id == user_id).all()

    data_from = min((as_utc(created) for created, _ in hostnames), default=None)
    if data_from and retention_days > 0:
        data_from = max(data_from, now - timedelta(days=retention_days))

    new = [episode for episode in episodes if period.holds(episode.start)]
    causes = Counter(_causes(db, new).values())
    return {
        "version": __version__,
        "coverage": {
            "data_from": to_utc_iso(data_from),
            "complete": bool(data_from and data_from <= period.start),
            "previous_complete": bool(data_from and data_from <= before.start),
            "retention_days": retention_days,
        },
        "assets": {"total": len(hostnames), "monitored": sum(1 for _, monitored in hostnames if monitored)},
        "current": _summarize(db, period, episodes, requests),
        "previous": _summarize(db, before, episodes, requests),
        "over_time": _over_time(period, episodes),
        "by_list": _by_list(period, episodes, requests),
        "by_cause": [
            {"cause": cause, "label": CAUSE_TEXT[cause].label if cause in CAUSE_TEXT else "Not known", "new": count}
            for cause, count in causes.most_common()
        ],
    }


# --- export ------------------------------------------------------------------------

_ROWS = (
    ("New listings", ("new_listings",)),
    ("Listings cleared", ("listings_cleared",)),
    ("Still listed at the end", ("still_listed",)),
    ("Assets affected", ("assets_affected",)),
    ("Median hours listed", ("median_hours_listed",)),
    ("Removal requests", ("removals", "requested")),
    ("Requested against advice", ("removals", "requested_against_advice")),
    ("Removals cleared", ("removals", "cleared")),
    ("Median hours from request to clear", ("removals", "median_hours_to_clear")),
    ("Removals that held 30 days", ("removals", "held")),
    ("Removals relisted", ("removals", "relisted")),
    ("Removals not checked after 30 days", ("removals", "not_known")),
    ("Held, percent", ("removals", "held_percent")),
)


def _value(summary: dict[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = summary
    for key in path:
        value = value[key]
    return "" if value is None else value


def outcomes_csv(data: dict[str, Any]) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    current, previous, coverage = data["current"], data["previous"], data["coverage"]
    writer.writerow(["AbuseBox outcomes", data["version"]])
    writer.writerow(["Data from", coverage["data_from"] or ""])
    writer.writerow(["Assets", data["assets"]["total"], "Monitored", data["assets"]["monitored"]])
    writer.writerow([])
    writer.writerow(["Measure", "Previous period", "This period"])
    writer.writerow(["From", previous["start"], current["start"]])
    writer.writerow(["To", previous["end"], current["end"]])
    writer.writerow(["Fully covered by the data", "yes" if coverage["previous_complete"] else "no", "yes" if coverage["complete"] else "no"])
    for label, path in _ROWS:
        writer.writerow([label, _value(previous, path), _value(current, path)])
    writer.writerow([])
    writer.writerow(["List", "New", "Cleared", "Still listed", "Median hours listed", "Relisted"])
    for row in data["by_list"]:
        writer.writerow([row["name"], row["new"], row["cleared"], row["still_listed"],
                         "" if row["median_hours_listed"] is None else row["median_hours_listed"], row["relisted"]])
    writer.writerow([])
    writer.writerow(["Cause", "New listings"])
    for row in data["by_cause"]:
        writer.writerow([row["label"], row["new"]])
    return output.getvalue()
