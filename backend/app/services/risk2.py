"""Risk score 2: the same idea as risk.py, scored for what the asset is.

Score 1 measures every asset as a website. Its 20 reachability points come
from ports 80 and 443 and its certificate is the web one, so a mail server
with port 25 closed loses nothing for it, and one that never served HTTP is
scored as down. Score 2 asks what the asset is for (see roles.py) and scores
the port, the certificate and the listings that matter for that.

What changed besides the role:

* `mail_config` replaces `email_auth` and is worth more. It adds reverse DNS,
  the greeting and STARTTLS to the SPF/DKIM/DMARC grade. Since the 2024-25
  sender rules at Gmail and Outlook.com these decide whether mail is refused,
  not only how it is filtered.
* A listing that came back after a removal request counts for more than a
  fresh one: it is the strongest evidence there is that the cause is not fixed.

What did not: every point is a finding a check made, each factor saturates,
the weights sit in one table and are a judgement rather than a calibration,
and the result says which factors made it. It adds one thing to that:
`not_scored` names what was left out and why, so a low number is never
mistaken for a check that could not be made.

It is a preview until 2.0. Settings chooses which model ranks the assets, and
score 1 stays the default, because changing it moves every existing score.
"""

from typing import Any

from app.services.dnsbl import describe_listing
from app.services.risk import (
    FACTOR_WEIGHTS as FACTOR_WEIGHTS_1,
)
from app.services.risk import (
    LISTING_WEIGHT,
    _certificate_factor,
    _domain_factor,
    _email_factor,
    _reachability_factor,
    _reputation_factor,
    _saturate,
)

FACTOR_WEIGHTS: dict[str, int] = {
    "blacklist": 40,
    "reachability": 18,
    "mail_config": 14,
    "certificate": 12,
    "domain": 10,
    "reputation": 6,
}

# A listing that returned after removal, against one seen for the first time.
_RELISTED_FACTOR = 1.5

# How much of `mail_config` each finding claims on its own. Missing reverse DNS
# leads because Gmail and Outlook.com refuse mail over it.
_NO_PTR = 0.7
_PTR_NOT_CONFIRMED = 0.5
_NO_STARTTLS = 0.3
_GREETING_MISMATCH = 0.15

_ROLE_NAMES = {"mail": "a mail server", "web": "a web server", "domain": "a domain"}

Factor = tuple[float, str | None]


def _blacklist(detected: list[dict], role: str, relisted: frozenset[str]) -> tuple[Factor, str | None]:
    total = 0.0
    counted: list[str] = []
    returned = 0
    policy_only = 0
    for entry in detected:
        provider = entry.get("provider", "")
        described = describe_listing(provider, entry.get("codes") or [])
        if role in ("web", "domain") and described["causes"] == ["upstream"]:
            policy_only += 1
            continue
        severity = entry.get("severity") or described["severity"]
        weight = LISTING_WEIGHT.get(severity, LISTING_WEIGHT["low"])
        if provider in relisted:
            weight *= _RELISTED_FACTOR
            returned += 1
        total += weight
        counted.append(severity)

    skipped = None
    if policy_only:
        skipped = (f"{policy_only} listing{'s' if policy_only != 1 else ''} about the provider's range, "
                   f"which affects sending mail and not {_ROLE_NAMES[role]}")
    if not counted:
        return (0.0, None), skipped
    order = list(LISTING_WEIGHT)
    worst = min(counted, key=lambda severity: order.index(severity) if severity in order else len(order))
    detail = f"listed on {len(counted)} ({worst})"
    if returned:
        detail += f", {returned} back after removal"
    return (_saturate(total), detail), skipped


def _smtp_reachability(mail: dict | None) -> tuple[Factor, str | None]:
    if mail is None:
        return (0.0, None), "the mail-server check has not run"
    smtp = mail.get("smtp") or {}
    state = smtp.get("state")
    if state == "closed":
        return (1.0, "port 25 refuses connections"), None
    if state == "no_greeting":
        return (0.7, "port 25 accepts connections and says nothing"), None
    if state == "answered":
        if smtp.get("code") != 220:
            return (0.7, f"port 25 answers {smtp.get('code')}"), None
        return (0.0, None), None
    if state == "not_checked":
        return (0.0, None), "port 25 was not checked: no IPv6 route from here"
    return (0.0, None), "port 25 gave no answer, which may be a filter on this side"


def _mail_certificate(mail: dict | None) -> tuple[Factor, str | None]:
    tls = ((mail or {}).get("smtp") or {}).get("tls")
    if not isinstance(tls, dict):
        return (0.0, None), "no mail certificate was seen"
    if tls.get("ok") is False:
        # Not 1.0: most senders deliver anyway. The ones that follow a
        # recipient's MTA-STS policy do not.
        return (0.7, f"mail TLS fails: {tls['error']}" if tls.get("error") else "mail TLS fails"), None
    value, detail = _certificate_factor({"valid": True, "days_remaining": tls.get("days_remaining")})
    if tls.get("matches_name") is False and value < 0.3:
        return (0.3, "mail certificate does not name this server"), None
    return (value, f"mail {detail}" if detail else None), None


def _mail_config(mail: dict | None, grade: str | None, role: str) -> Factor:
    findings: list[tuple[float, str]] = []
    if role == "mail" and mail is not None:
        reverse = mail.get("reverse_dns") or {}
        smtp = mail.get("smtp") or {}
        if reverse.get("ptr") == []:
            findings.append((_NO_PTR, "no reverse DNS"))
        elif reverse.get("forward_confirmed") is False:
            findings.append((_PTR_NOT_CONFIRMED, "reverse DNS does not point back"))
        if smtp.get("starttls") is False:
            findings.append((_NO_STARTTLS, "no STARTTLS"))
        if smtp.get("greeting_matches_ptr") is False:
            findings.append((_GREETING_MISMATCH, "greeting differs from reverse DNS"))
    value, detail = _email_factor(grade)
    if detail:
        findings.append((value, detail))
    if not findings:
        return 0.0, None
    # Each finding claims its share of what the others left, so any number of
    # them stays under 1 and the worst still leads.
    left = 1.0
    for share, _ in findings:
        left *= 1.0 - share
    findings.sort(key=lambda finding: finding[0], reverse=True)
    return 1.0 - left, "; ".join(text for _, text in findings)


def risk_score_2(
    health: dict[str, Any],
    *,
    detected: list[dict],
    mail: dict | None,
    role: str,
    role_source: str = "none",
    relisted: frozenset[str] = frozenset(),
    unanswered: str = "",
) -> dict[str, Any]:
    """Score 2 for one asset: *health* as score 1 reads it, plus the raw
    listings, the mail-server result and the asset's role. *unanswered* names
    lists that had the asset listed and did not answer this time."""
    skipped: dict[str, str | None] = {}
    factors: dict[str, Factor] = {}

    factors["blacklist"], skipped["blacklist"] = _blacklist(detected, role, relisted)
    if unanswered:
        silent = f"no answer from {unanswered}, which had it listed"
        skipped["blacklist"] = "; ".join(filter(None, (silent, skipped["blacklist"])))
    if role == "mail":
        factors["reachability"], skipped["reachability"] = _smtp_reachability(mail)
        factors["certificate"], skipped["certificate"] = _mail_certificate(mail)
        web_ran = [name for name, key in (("website", "server"), ("web certificate", "ssl")) if health.get(key)]
        if web_ran:
            skipped["web"] = f"the {' and '.join(web_ran)}, because this is a mail server"
    else:
        factors["reachability"] = _reachability_factor(health.get("server"))
        factors["certificate"] = _certificate_factor(health.get("ssl"))
    factors["mail_config"] = _mail_config(mail, health.get("email_grade"), role)
    factors["domain"] = _domain_factor(health.get("domain_expiry_days"))
    if role == "domain":
        factors["reputation"] = (0.0, None)
        if _reputation_factor(health.get("abuse_score"))[0]:
            skipped["reputation"] = "AbuseIPDB rates the address behind the name, not the domain"
    else:
        factors["reputation"] = _reputation_factor(health.get("abuse_score"))

    contributions = []
    total = 0.0
    for name, (value, detail) in factors.items():
        points = FACTOR_WEIGHTS[name] * value
        total += points
        if points > 0:
            contributions.append({"factor": name, "points": round(points, 1), "of": FACTOR_WEIGHTS[name], "detail": detail})
    contributions.sort(key=lambda item: item["points"], reverse=True)
    return {
        "score": round(total),
        "factors": contributions,
        "role": role,
        "role_source": role_source,
        "not_scored": [{"factor": name, "reason": reason} for name, reason in skipped.items() if reason],
    }


# --- why the two scores differ ---------------------------------------------------

_SCORE_1_NAME = {"mail_config": "email_auth"}


def score_changes(first: dict[str, Any], second: dict[str, Any]) -> list[dict[str, Any]]:
    """Each factor that scores differently under the two models, and why."""
    before = {item["factor"]: item for item in first["factors"]}
    after = {item["factor"]: item for item in second["factors"]}
    reasons = {item["factor"]: item["reason"] for item in second.get("not_scored", [])}
    changes = []
    for name, weight in FACTOR_WEIGHTS.items():
        old_name = _SCORE_1_NAME.get(name, name)
        old, new = before.get(old_name), after.get(name)
        was, now = (old or {}).get("points", 0), (new or {}).get("points", 0)
        if abs(now - was) < 0.5:
            continue
        old_weight = FACTOR_WEIGHTS_1[old_name]
        if new and new["detail"] != (old or {}).get("detail"):
            why = new["detail"]
        elif not new:
            why = reasons.get(name) or (reasons.get("web") if name in ("reachability", "certificate") else None)
            why = f"not counted: {why}" if why else f"was: {old['detail']}"
        else:
            why = f"worth up to {weight} now, {old_weight} before"
        changes.append({"factor": name, "from": was, "to": now, "why": why})
    changes.sort(key=lambda change: abs(change["to"] - change["from"]), reverse=True)
    return changes
