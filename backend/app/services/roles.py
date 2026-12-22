"""What an asset is for: a mail server, a web server or a domain.

Risk score 2 needs this because the same finding means different things. Port
25 refusing connections is an outage on a mail server and normal on a web
server; a provider's range policy (Spamhaus PBL) gets a mail server's mail
refused and does nothing to a website.

The role comes from what the checks saw unless someone set it. It is never
guessed from a silence: a timeout on port 25 is usually a filter on this side
(see mail_server.py), so it is not evidence of anything, and the role stays
"unknown", which leaves nothing out of the score.
"""

from typing import Any

from app.core.domains import registrable_domain
from app.core.hosts import extract_host

ROLES = ("mail", "web", "domain")
UNKNOWN = "unknown"


def observed_role(hostname: Any, parts: dict) -> str | None:
    """The role this one result supports, or None when it settles nothing.

    *parts* is a check result keyed by check name (health.split_result).
    """
    mail = parts.get("mail_server")
    smtp = (mail.get("smtp") or {}) if isinstance(mail, dict) and not mail.get("error") else {}
    if smtp.get("state") == "answered":
        return "mail"

    host = extract_host((getattr(hostname, "hostname", None) or "").strip().lower())
    if host and registrable_domain(host) == host:
        return "domain"

    server = parts.get("server_status")
    web_answers = isinstance(server, dict) and not server.get("error") and bool(server.get("is_up"))
    # Refused, not merely silent: that is the difference between "no mail
    # server here" and "this machine cannot tell".
    if web_answers and smtp.get("state") == "closed":
        return "web"
    return None


def role_of(hostname: Any, parts: dict) -> tuple[str, str]:
    """(role, where it came from): "set" by someone, "seen" by a check, or "none"."""
    chosen = getattr(hostname, "role", None)
    if chosen in ROLES:
        return chosen, "set"
    if chosen == UNKNOWN:  # an old check scored with the asset's present role
        return UNKNOWN, "none"
    seen = getattr(hostname, "seen_role", None)
    # A host once seen answering mail stays a mail server until told otherwise.
    # Reading only the latest check would drop the role at the moment port 25
    # stops answering, which is exactly when it matters.
    if seen == "mail":
        return "mail", "seen"
    observed = observed_role(hostname, parts) or (seen if seen in ROLES else None)
    return (observed, "seen") if observed else (UNKNOWN, "none")


def remember_role(hostname: Any, parts: dict) -> None:
    """Keep what this check showed on the asset. The caller commits."""
    observed = observed_role(hostname, parts)
    if observed and hostname.seen_role != "mail":
        hostname.seen_role = observed
