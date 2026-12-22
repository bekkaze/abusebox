import ipaddress
import re
from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.core.timeutil import as_utc

# Stored timestamps are UTC but SQLite hands them back naive; mark them as UTC so
# the JSON carries an offset and browsers don't shift them into local time.
UTCDateTime = Annotated[datetime, AfterValidator(as_utc)]

# The scheduler never checks an asset more often than this, whatever its
# own interval says (older releases accepted any number, even negative ones).
MIN_CHECK_INTERVAL_MINUTES = 15
MAX_CHECK_INTERVAL_MINUTES = 10080  # 7 days

# Spaces, control characters and characters URLs never contain unescaped.
_FORBIDDEN = re.compile(r'[\x00-\x20\x7f<>"{}|\\^`]')
_DNS_NAME = re.compile(r"(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.?")


def _valid_target(value: str) -> str:
    """A domain, an IP address, or an http(s) URL (for server-status checks).

    Asset names end up in alert emails and Slack/Discord messages, so text that
    isn't a real target (spaces, line breaks, markup) is rejected.
    """
    value = value.strip()
    if not value or _FORBIDDEN.search(value):
        raise ValueError("Enter a domain, an IP address or a URL, without spaces.")

    # A bare IPv6 literal has to be recognised before the URL parsing: its
    # colons would otherwise be read as a port separator. It is stored in the
    # compressed form so 2001:0db8::1 and 2001:db8::1 are one asset and not
    # two. Brackets are accepted because that is how an address is written in
    # a URL, and dropped because the bare address is what gets looked up.
    try:
        return str(ipaddress.IPv6Address(value.strip("[]")))
    except ValueError:
        pass

    parsed = urlparse(value if "://" in value else f"//{value}")
    if "://" in value and parsed.scheme not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs are supported.")
    try:
        host = parsed.hostname or ""
        parsed.port  # noqa: B018 - evaluated for its side effect: raises on a malformed port
    except ValueError as exc:
        raise ValueError("Enter a domain, an IP address or a URL.") from exc
    try:
        ipaddress.IPv4Address(host)
        return value
    except ValueError:
        pass
    try:
        # A URL with a bracketed IPv6 host; urlparse has already unwrapped it.
        ipaddress.IPv6Address(host)
        return value
    except ValueError:
        pass
    if not _DNS_NAME.fullmatch(host):
        raise ValueError("Enter a domain, an IP address or a URL.")
    return value


Target = Annotated[str, Field(min_length=1, max_length=255), AfterValidator(_valid_target)]
IntervalMinutes = Annotated[int, Field(ge=MIN_CHECK_INTERVAL_MINUTES, le=MAX_CHECK_INTERVAL_MINUTES)]
# What the asset is for; None leaves it to what the checks see.
Role = Literal["mail", "web", "domain"]
# Free text in older releases; letters, digits and dashes only from 1.3.2.
_KEYWORD = r"^[a-z0-9_-]{1,20}$"


CHECK_TOGGLE_DEFAULTS = {
    "check_blacklist": True,
    "check_abuseipdb": False,
    "check_dns": False,
    "check_ssl": False,
    "check_whois": False,
    "check_email_security": False,
    "check_server_status": False,
    "check_mail_server": False,
}


class HostnameCreateRequest(BaseModel):
    hostname_type: str = Field(pattern=_KEYWORD)
    hostname: Target
    description: str | None = Field(default=None, max_length=255)
    owner: str | None = Field(default=None, max_length=100)
    role: Role | None = None
    is_alert_enabled: bool = False
    is_monitor_enabled: bool = False

    check_blacklist: bool = True
    check_abuseipdb: bool = False
    check_dns: bool = False
    check_ssl: bool = False
    check_whois: bool = False
    check_email_security: bool = False
    check_server_status: bool = False
    # None: on for an IP address, off for a name. See _mail_server_toggle.
    check_mail_server: bool | None = None
    check_interval_minutes: IntervalMinutes | None = None


class HostnameUpdateRequest(BaseModel):
    hostname_type: str = Field(pattern=_KEYWORD)
    hostname: Target
    description: str | None = Field(default=None, max_length=255)
    owner: str | None = Field(default=None, max_length=100)
    # Left as it is when not sent, so a script written before 1.7 does not
    # clear a role someone chose.
    role: Role | None = None
    is_alert_enabled: bool
    is_monitor_enabled: bool
    status: str = Field(pattern=_KEYWORD)

    check_blacklist: bool = True
    check_abuseipdb: bool = False
    check_dns: bool = False
    check_ssl: bool = False
    check_whois: bool = False
    check_email_security: bool = False
    check_server_status: bool = False
    check_mail_server: bool = False
    check_interval_minutes: IntervalMinutes | None = None


class HostnameResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user: int
    hostname_type: str
    hostname: str
    description: str | None
    owner: str | None = None
    role: str | None = None
    is_alert_enabled: bool
    is_monitor_enabled: bool
    status: str
    is_blacklisted: bool

    check_blacklist: bool
    check_abuseipdb: bool
    check_dns: bool
    check_ssl: bool
    check_whois: bool
    check_email_security: bool
    check_server_status: bool
    check_mail_server: bool = False
    check_interval_minutes: int | None
    last_checked: UTCDateTime | None = None

    created: UTCDateTime
    updated: UTCDateTime


class HostnameListItem(HostnameResponse):
    result: dict[str, Any] | None
    # Compact status + actionable issues (see app/services/health.py).
    health: dict[str, Any] | None = None
    checked: UTCDateTime | str


class HostnamePage(BaseModel):
    """One page of assets, with the counts the caller needs to draw a pager.

    `total` is the size of the filtered set rather than the account's, so a
    search that matches three of four hundred assets reports three.
    """

    items: list[HostnameListItem]
    total: int
    page: int
    page_size: int
    pages: int
    # One count per filter, over the searched set rather than the page, so the
    # filter tabs can say how many each would show without a request each.
    counts: dict[str, int]


class BulkHostnameCreateRequest(BaseModel):
    hostnames: list[HostnameCreateRequest] = Field(min_length=1, max_length=300)


class CidrImportRequest(BaseModel):
    cidr: str = Field(min_length=1, max_length=50, description="CIDR notation e.g. 192.168.1.0/24")
    description: str | None = Field(default=None, max_length=255)
    owner: str | None = Field(default=None, max_length=100)
    role: Role | None = None
    is_alert_enabled: bool = False
    is_monitor_enabled: bool = False
    check_blacklist: bool = True
    check_abuseipdb: bool = False
    check_dns: bool = False
    check_ssl: bool = False
    check_whois: bool = False
    check_email_security: bool = False
    check_server_status: bool = False
    check_mail_server: bool = False


class BulkCreateResult(BaseModel):
    created: int
    skipped: int
    errors: list[str]


class BulkActionRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    action: Literal["recheck", "delete", "enable_monitoring", "disable_monitoring", "enable_alerts", "disable_alerts"]


class BulkActionResult(BaseModel):
    affected: int
    queued: int = 0
