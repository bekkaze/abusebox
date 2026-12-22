import ipaddress
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.routers.events import serialize_event
from app.core.config import settings
from app.core.security import get_current_user
from app.core.timeutil import to_utc_iso
from app.db.session import get_db
from app.models import AssetEvent, CheckHistory, Hostname, User
from app.schemas import (
    BulkActionRequest,
    BulkActionResult,
    BulkCreateResult,
    BulkHostnameCreateRequest,
    CidrImportRequest,
    HostnameCreateRequest,
    HostnameListItem,
    HostnamePage,
    HostnameResponse,
    HostnameUpdateRequest,
)
from app.services.app_settings import get_app_settings
from app.services.check_runner import get_toggles_from_hostname, run_enabled_checks
from app.services.health import summarize
from app.services.monitoring import queue_rechecks, record_check
from app.services.removals import listing_report, relisted_providers, requests_by_asset
from app.services.risk_history import biggest_movers, risk_history

router = APIRouter(prefix="/hostname", tags=["hostname"])

CHECK_TOGGLE_FIELDS = [
    "check_blacklist",
    "check_abuseipdb",
    "check_dns",
    "check_ssl",
    "check_whois",
    "check_email_security",
    "check_server_status",
    "check_mail_server",
]


def _mail_server_toggle(requested: bool | None, hostname_type: str) -> bool:
    """Whether a new asset gets the mail-server check.

    An explicit choice always wins. Otherwise on for an address someone added
    on purpose, which is usually a mail server, and off for a name, whose port
    25 is as often the web host's. A CIDR import never gets it by default:
    probing port 25 across a whole range every cycle is a scan, not a check.
    """
    if requested is not None:
        return requested
    return hostname_type in ("ipv4", "ipv6")


def _to_hostname_response(hostname: Hostname) -> HostnameResponse:
    return HostnameResponse(
        id=hostname.id,
        user=hostname.user_id,
        hostname_type=hostname.hostname_type,
        hostname=hostname.hostname,
        description=hostname.description,
        owner=hostname.owner,
        role=hostname.role,
        is_alert_enabled=hostname.is_alert_enabled,
        is_monitor_enabled=hostname.is_monitor_enabled,
        status=hostname.status,
        is_blacklisted=hostname.is_blacklisted,
        check_blacklist=hostname.check_blacklist,
        check_abuseipdb=hostname.check_abuseipdb,
        check_dns=hostname.check_dns,
        check_ssl=hostname.check_ssl,
        check_whois=hostname.check_whois,
        check_email_security=hostname.check_email_security,
        check_server_status=hostname.check_server_status,
        check_mail_server=hostname.check_mail_server,
        check_interval_minutes=hostname.check_interval_minutes,
        last_checked=hostname.last_checked,
        created=hostname.created,
        updated=hostname.updated,
    )


def _clean_owner(value: str | None) -> str | None:
    """An owner label, or None. Whitespace only is the same as not set, so the
    field does not quietly fill up with blanks that break grouping."""
    cleaned = (value or "").strip()
    return cleaned or None


def _enforce_asset_limit(db: Session, user: User, adding: int) -> None:
    """Keep one account from loading the scheduler (and the blacklists) with assets."""
    if user.is_superuser:
        return
    owned = db.query(Hostname).filter(Hostname.user_id == user.id).count()
    if owned + adding > settings.max_assets_per_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Asset limit reached: each account can have up to {settings.max_assets_per_user} assets.",
        )


@router.post("/", response_model=HostnameResponse)
def create_hostname(
    payload: HostnameCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    existing = db.query(Hostname).filter(Hostname.user_id == user.id, Hostname.hostname == payload.hostname).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Hostname already exists")
    _enforce_asset_limit(db, user, 1)

    hostname = Hostname(
        user_id=user.id,
        hostname_type=payload.hostname_type,
        hostname=payload.hostname,
        description=payload.description,
        owner=_clean_owner(payload.owner),
        role=payload.role,
        is_alert_enabled=payload.is_alert_enabled,
        is_monitor_enabled=payload.is_monitor_enabled,
        check_blacklist=payload.check_blacklist,
        check_abuseipdb=payload.check_abuseipdb,
        check_dns=payload.check_dns,
        check_ssl=payload.check_ssl,
        check_whois=payload.check_whois,
        check_email_security=payload.check_email_security,
        check_server_status=payload.check_server_status,
        check_mail_server=_mail_server_toggle(payload.check_mail_server, payload.hostname_type),
        check_interval_minutes=payload.check_interval_minutes,
        status="active",
        # Checks run right below; mark the asset as checked now so the
        # scheduler doesn't pick it up and check it a second time meanwhile.
        last_checked=datetime.now(UTC),
    )
    db.add(hostname)
    db.commit()
    db.refresh(hostname)

    # Run all enabled checks. No alerts on creation: the user is looking at it.
    check_result = run_enabled_checks(payload.hostname, get_toggles_from_hostname(hostname))
    if check_result:
        record_check(db, hostname, check_result, notify=False)
        db.refresh(hostname)

    return _to_hostname_response(hostname)


@router.post("/bulk/", response_model=BulkCreateResult)
def create_hostnames_bulk(
    payload: BulkHostnameCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    created = 0
    skipped = 0
    errors: list[str] = []

    existing_set = {
        h.hostname
        for h in db.query(Hostname.hostname).filter(Hostname.user_id == user.id).all()
    }
    _enforce_asset_limit(db, user, len({item.hostname for item in payload.hostnames} - existing_set))

    for item in payload.hostnames:
        if item.hostname in existing_set:
            skipped += 1
            continue
        try:
            hostname = Hostname(
                user_id=user.id,
                hostname_type=item.hostname_type,
                hostname=item.hostname,
                description=item.description,
                owner=_clean_owner(item.owner),
                role=item.role,
                is_alert_enabled=item.is_alert_enabled,
                is_monitor_enabled=item.is_monitor_enabled,
                check_blacklist=item.check_blacklist,
                check_abuseipdb=item.check_abuseipdb,
                check_dns=item.check_dns,
                check_ssl=item.check_ssl,
                check_whois=item.check_whois,
                check_email_security=item.check_email_security,
                check_server_status=item.check_server_status,
                check_mail_server=_mail_server_toggle(item.check_mail_server, item.hostname_type),
                check_interval_minutes=item.check_interval_minutes,
                status="active",
            )
            # A savepoint, so one row the database refuses is one error in the
            # result and not the end of the whole batch.
            with db.begin_nested():
                db.add(hostname)

            existing_set.add(item.hostname)
            created += 1
        except Exception as exc:
            errors.append(f"{item.hostname}: {exc}")

    db.commit()
    return BulkCreateResult(created=created, skipped=skipped, errors=errors)


@router.post("/cidr-import/", response_model=BulkCreateResult)
def import_cidr(
    payload: CidrImportRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        network = ipaddress.IPv4Network(payload.cidr, strict=False)
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid CIDR: {exc}") from exc

    if network.prefixlen < 24:
        raise HTTPException(status_code=400, detail="Maximum /24 (256 addresses) allowed")

    existing_set = {
        h.hostname
        for h in db.query(Hostname.hostname).filter(Hostname.user_id == user.id).all()
    }
    _enforce_asset_limit(db, user, len({str(ip) for ip in network.hosts()} - existing_set))

    created = 0
    skipped = 0
    errors: list[str] = []

    for ip in network.hosts():
        ip_str = str(ip)
        if ip_str in existing_set:
            skipped += 1
            continue
        try:
            hostname = Hostname(
                user_id=user.id,
                hostname_type="ipv4",
                hostname=ip_str,
                description=payload.description or f"CIDR import: {payload.cidr}",
                owner=_clean_owner(payload.owner),
                role=payload.role,
                is_alert_enabled=payload.is_alert_enabled,
                is_monitor_enabled=payload.is_monitor_enabled,
                check_blacklist=payload.check_blacklist,
                check_abuseipdb=payload.check_abuseipdb,
                check_dns=payload.check_dns,
                check_ssl=payload.check_ssl,
                check_whois=payload.check_whois,
                check_email_security=payload.check_email_security,
                check_server_status=payload.check_server_status,
                check_mail_server=payload.check_mail_server,
                status="active",
            )
            # A savepoint, so one row the database refuses is one error in the
            # result and not the end of the whole batch.
            with db.begin_nested():
                db.add(hostname)
            existing_set.add(ip_str)
            created += 1
        except Exception as exc:
            errors.append(f"{ip_str}: {exc}")

    db.commit()
    return BulkCreateResult(created=created, skipped=skipped, errors=errors)


def _latest_checks(db: Session, hostname_ids: list[int]) -> dict[int, CheckHistory]:
    """Latest "current" check per hostname, without loading every history row."""
    if not hostname_ids:
        return {}
    latest_ids = (
        db.query(func.max(CheckHistory.id))
        .filter(CheckHistory.hostname_id.in_(hostname_ids), CheckHistory.status == "current")
        .group_by(CheckHistory.hostname_id)
    )
    rows = db.query(CheckHistory).filter(CheckHistory.id.in_(latest_ids)).all()
    return {row.hostname_id: row for row in rows}


def _health_options(db: Session) -> dict:
    prefs = get_app_settings(db)
    return {
        "ssl_warning_days": prefs.ssl_expiry_warning_days,
        "domain_warning_days": prefs.domain_expiry_warning_days,
        "global_interval_minutes": prefs.scheduler_interval_minutes,
        "scheduler_enabled": prefs.scheduler_enabled,
        "risk_model": prefs.risk_model,
    }


def _to_list_item(
    hostname: Hostname,
    current_check: CheckHistory | None,
    health_options: dict,
    include_result: bool = True,
) -> HostnameListItem:
    raw = current_check.result if current_check and current_check.result else None
    check_result = None
    if raw and include_result:
        check_result = dict(raw)
        # The check id lets the UI reference this result (e.g. for delist requests).
        check_result["id"] = current_check.id
    return HostnameListItem(
        **_to_hostname_response(hostname).model_dump(),
        result=check_result,
        health=summarize(hostname, raw, **health_options) if raw or hostname.is_monitor_enabled else None,
        checked=current_check.created if current_check else "Not checked",
    )


SORTS = ("urgency", "name", "checked", "created")
FILTERS = ("all", "attention", "listed", "clean")


def _matches_filter(item: HostnameListItem, key: str) -> bool:
    health = item.health or {}
    if key == "listed":
        return bool(item.is_blacklisted or (health.get("blacklist") or {}).get("listed"))
    if key == "attention":
        return bool(health.get("issues"))
    if key == "clean":
        return health.get("status") == "ok" and not item.is_blacklisted
    return True


def _search_match(item: HostnameListItem, needle: str) -> bool:
    haystack = " ".join(filter(None, [item.hostname, item.hostname_type, item.owner, item.description]))
    return needle in haystack.lower()


def _sort_key(key: str):
    """Ordering for the whole set, so page one really is the top of it.

    Urgency leads with the risk score, which already folds severity and the
    weight of each list into one number, and falls back to the name so the
    order is stable between requests rather than wandering with dict order.
    """
    if key == "name":
        return lambda item: (item.hostname.lower(),)
    if key == "checked":
        return lambda item: (item.last_checked is None, _descending_time(item.last_checked), item.hostname.lower())
    if key == "created":
        return lambda item: (_descending_time(item.created), item.hostname.lower())
    return lambda item: (
        -((item.health or {}).get("risk") or {}).get("score", 0),
        len((item.health or {}).get("issues") or []) * -1,
        item.hostname.lower(),
    )


def _descending_time(value) -> float:
    return -value.timestamp() if value is not None else 0.0


def _asset_rows(db: Session, user: User, include_result: bool) -> list[HostnameListItem]:
    """Every asset this account owns, as list rows."""
    hostnames = (
        db.query(Hostname)
        .filter(Hostname.user_id == user.id)
        .order_by(Hostname.created.desc())
        .all()
    )
    latest = _latest_checks(db, [hostname.id for hostname in hostnames])
    options = _health_options(db)
    # Only score 2 reads removal requests, so score 1 does not pay for them.
    requests = requests_by_asset(db, [hostname.id for hostname in hostnames]) if options["risk_model"] == 2 else {}
    return [
        _to_list_item(hostname, latest.get(hostname.id),
                      {**options, "relisted": relisted_providers(requests.get(hostname.id, []))}, include_result)
        for hostname in hostnames
    ]


@router.get("/list/", response_model=list[HostnameListItem])
def list_hostnames(
    include_result: bool = Query(True, description="Include each asset's full latest result. Set to false for a lighter list; `health` is always included."),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Every asset, unpaged.

    Kept as it was, returning a plain array: it is documented in the README and
    scripts depend on the shape. `GET /hostname/page/` is the paged view.
    """
    return _asset_rows(db, user, include_result)


@router.get("/page/", response_model=HostnamePage)
def page_hostnames(
    include_result: bool = Query(False, description="Include each asset's full latest result. Off by default: a page only needs `health`."),
    page: int = Query(1, ge=1, description="1-based. A page past the end returns the last one."),
    page_size: int = Query(25, ge=1, le=200, description="Assets per page."),
    sort: str = Query("urgency", description=f"One of {', '.join(SORTS)}."),
    search: str | None = Query(None, description="Matches hostname, type, owner or description."),
    asset_filter: str = Query("all", alias="filter", description=f"One of {', '.join(FILTERS)}."),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """One page of this account's assets, filtered and sorted server-side.

    Sorting by urgency needs every asset's health, so the rows are built for
    the whole account and then sliced. That is what makes page one the
    genuinely most urgent rather than the most urgent of an arbitrary window;
    the saving is in the response rather than in the query.
    """
    if sort not in SORTS:
        sort = "urgency"
    if asset_filter not in FILTERS:
        asset_filter = "all"

    items = _asset_rows(db, user, include_result)

    needle = (search or "").strip().lower()
    if needle:
        items = [item for item in items if _search_match(item, needle)]

    # Counted after the search and before the filter, so a tab's number says
    # what that tab would show from here rather than what the account holds.
    counts = {key: sum(1 for item in items if _matches_filter(item, key)) for key in FILTERS}

    if asset_filter != "all":
        items = [item for item in items if _matches_filter(item, asset_filter)]

    items.sort(key=_sort_key(sort))

    total = len(items)
    pages = max(1, (total + page_size - 1) // page_size)
    # A page past the end is clamped rather than refused: the number comes from
    # a URL that outlives the data it points at.
    current = min(page, pages)
    start_at = (current - 1) * page_size
    return HostnamePage(
        items=items[start_at:start_at + page_size],
        total=total,
        page=current,
        page_size=page_size,
        pages=pages,
        counts=counts,
    )


@router.post("/bulk-action/", response_model=BulkActionResult)
def bulk_action(
    payload: BulkActionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Apply one action to many assets. Re-checks run in the background."""
    hostnames = db.query(Hostname).filter(Hostname.user_id == user.id, Hostname.id.in_(payload.ids)).all()
    if payload.action == "recheck":
        queued = queue_rechecks([h.id for h in hostnames])
        return BulkActionResult(affected=len(hostnames), queued=queued)
    if payload.action == "delete":
        for hostname in hostnames:
            db.delete(hostname)  # ORM delete cascades to checks and events
    else:
        field, value = {
            "enable_monitoring": ("is_monitor_enabled", True),
            "disable_monitoring": ("is_monitor_enabled", False),
            "enable_alerts": ("is_alert_enabled", True),
            "disable_alerts": ("is_alert_enabled", False),
        }[payload.action]
        for hostname in hostnames:
            setattr(hostname, field, value)
    db.commit()
    return BulkActionResult(affected=len(hostnames))


@router.get("/movers/")
def get_movers(
    days: int = Query(7, ge=1, le=90, description="How far back to compare with."),
    limit: int = Query(5, ge=1, le=50, description="Assets in each direction."),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Assets whose risk score rose or fell most, with what moved each one."""
    return biggest_movers(db, user.id, model=get_app_settings(db).risk_model, days=days, limit=limit)


@router.get("/risk-preview/")
def get_risk_preview(
    limit: int = Query(20, ge=1, le=200, description="Assets whose score differs, largest difference first."),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Every asset scored both ways, to read before choosing a model in Settings."""
    hostnames = db.query(Hostname).filter(Hostname.user_id == user.id).all()
    ids = [hostname.id for hostname in hostnames]
    latest, requests = _latest_checks(db, ids), requests_by_asset(db, ids)
    options = {**_health_options(db), "compare_risk": True}
    roles, rows, scored = {"mail": 0, "web": 0, "domain": 0, "unknown": 0}, [], 0
    for hostname in hostnames:
        check = latest.get(hostname.id)
        if check is None:
            continue
        scored += 1
        relisted = relisted_providers(requests.get(hostname.id, []))
        compare = summarize(hostname, check.result, **options, relisted=relisted)["risk_compare"]
        first, second = compare["1"], compare["2"]
        roles[second["role"]] += 1
        if first["score"] != second["score"]:
            rows.append({
                "hostname_id": hostname.id, "hostname": hostname.hostname, "role": second["role"],
                "role_source": second["role_source"], "score_1": first["score"], "score_2": second["score"],
                "changes": compare["changes"],
            })
    rows.sort(key=lambda row: (-abs(row["score_2"] - row["score_1"]), row["hostname"]))
    return {"risk_model": options["risk_model"], "scored": scored, "changed": len(rows), "roles": roles, "rows": rows[:limit]}


@router.get("/{pk}", response_model=HostnameListItem)
def get_hostname(pk: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    hostname = db.query(Hostname).filter(Hostname.id == pk, Hostname.user_id == user.id).first()
    if not hostname:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hostname not found")
    requests = requests_by_asset(db, [hostname.id]).get(hostname.id, [])
    options = {**_health_options(db), "relisted": relisted_providers(requests), "compare_risk": True}
    return _to_list_item(hostname, _latest_checks(db, [hostname.id]).get(hostname.id), options)


@router.get("/{pk}/listings/")
def get_listings(pk: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Why each current listing happened, whether a removal request is worth
    making, the request text, and every removal request this asset has had."""
    hostname = db.query(Hostname).filter(Hostname.id == pk, Hostname.user_id == user.id).first()
    if not hostname:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hostname not found")
    return listing_report(db, hostname)


@router.get("/{pk}/risk-history/")
def get_risk_history(
    pk: int,
    limit: int = Query(100, ge=1, le=500, description="Most recent checks to score."),
    model: int | None = Query(None, ge=1, le=2, description="Score model. Defaults to the one chosen in Settings."),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The asset's risk score at each stored check, oldest first, and every
    move of 10 points or more with its cause. A check whose blacklist run was
    inconclusive has a null score."""
    hostname = db.query(Hostname).filter(Hostname.id == pk, Hostname.user_id == user.id).first()
    if not hostname:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hostname not found")
    return risk_history(db, hostname, model=model or get_app_settings(db).risk_model, limit=limit)


@router.get("/{pk}/checks/{check_id}")
def get_check(pk: int, check_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Full result of one past check, plus the id of the check before it (for diffs)."""
    hostname = db.query(Hostname).filter(Hostname.id == pk, Hostname.user_id == user.id).first()
    if not hostname:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hostname not found")
    check = db.query(CheckHistory).filter(CheckHistory.id == check_id, CheckHistory.hostname_id == pk).first()
    if not check:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Check not found")
    previous = (
        db.query(CheckHistory.id)
        .filter(CheckHistory.hostname_id == pk, CheckHistory.id < check.id)
        .order_by(CheckHistory.id.desc())
        .first()
    )
    return {
        "id": check.id,
        "hostname_id": pk,
        "date": to_utc_iso(check.created),
        "status": check.status,
        "previous_id": previous[0] if previous else None,
        "result": check.result or {},
    }


@router.get("/{pk}/events/")
def get_hostname_events(
    pk: int,
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hostname = db.query(Hostname).filter(Hostname.id == pk, Hostname.user_id == user.id).first()
    if not hostname:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hostname not found")
    events = (
        db.query(AssetEvent)
        .filter(AssetEvent.hostname_id == pk)
        .order_by(AssetEvent.created.desc(), AssetEvent.id.desc())
        .limit(limit)
        .all()
    )
    return [serialize_event(event, hostname) for event in events]


@router.put("/{pk}", response_model=HostnameResponse)
def update_hostname(
    pk: int,
    payload: HostnameUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hostname = db.query(Hostname).filter(Hostname.id == pk, Hostname.user_id == user.id).first()
    if not hostname:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hostname not found")
    duplicate = (
        db.query(Hostname)
        .filter(Hostname.user_id == user.id, Hostname.hostname == payload.hostname, Hostname.id != pk)
        .first()
    )
    if duplicate:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Hostname already exists")

    if hostname.hostname != payload.hostname:
        # What the checks saw was about the old target.
        hostname.seen_role = None
        hostname.open_listings = []
        hostname.is_blacklisted = False
    hostname.hostname_type = payload.hostname_type
    hostname.hostname = payload.hostname
    hostname.description = payload.description
    hostname.owner = _clean_owner(payload.owner)
    if "role" in payload.model_fields_set:
        hostname.role = payload.role
    hostname.is_alert_enabled = payload.is_alert_enabled
    hostname.is_monitor_enabled = payload.is_monitor_enabled
    hostname.status = payload.status
    for field in CHECK_TOGGLE_FIELDS:
        setattr(hostname, field, getattr(payload, field))
    hostname.check_interval_minutes = payload.check_interval_minutes
    db.commit()
    db.refresh(hostname)

    return _to_hostname_response(hostname)


@router.get("/{pk}/history/")
def get_hostname_history(
    pk: int,
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hostname = db.query(Hostname).filter(Hostname.id == pk, Hostname.user_id == user.id).first()
    if not hostname:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hostname not found")

    # Most recent *limit* checks, returned oldest-first for charting.
    checks = (
        db.query(CheckHistory)
        .filter(CheckHistory.hostname_id == pk)
        .order_by(CheckHistory.created.desc(), CheckHistory.id.desc())
        .limit(limit)
        .all()
    )[::-1]

    history = []
    for check in checks:
        result = check.result or {}
        bl = result.get("blacklist", result)  # backward compat: old results have flat structure
        history.append({
            "id": check.id,
            "date": to_utc_iso(check.created),
            "status": check.status,
            "is_blacklisted": bool(bl.get("is_blacklisted", False)),
            "detected_count": len(bl.get("detected_on", [])),
            "total_providers": len(bl.get("providers", [])),
            "checks_run": [k for k in result if k != "id"],
        })

    return {
        "hostname": hostname.hostname,
        "hostname_id": hostname.id,
        "history": history,
    }


@router.post("/{pk}/recheck/", response_model=HostnameResponse)
def recheck_hostname(pk: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    hostname = db.query(Hostname).filter(Hostname.id == pk, Hostname.user_id == user.id).first()
    if not hostname:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hostname not found")

    check_result = run_enabled_checks(hostname.hostname, get_toggles_from_hostname(hostname))
    if check_result:
        record_check(db, hostname, check_result)
        db.refresh(hostname)

    return _to_hostname_response(hostname)


@router.delete("/{pk}", status_code=status.HTTP_204_NO_CONTENT)
def delete_hostname(pk: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    hostname = db.query(Hostname).filter(Hostname.id == pk, Hostname.user_id == user.id).first()
    if not hostname:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hostname not found")

    db.delete(hostname)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
