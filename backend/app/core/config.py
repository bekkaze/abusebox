import logging
import os
import re
import secrets
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# Values shipped in docs/examples. Using any of them as the JWT secret would let
# anyone forge tokens, so they are treated the same as "not set".
_PLACEHOLDER_SECRETS = {
    "insecure-dev-secret-key-change-me",
    "change-me-in-production",
    "replace-this-secret",
}


def parse_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def parse_csv(name: str, default: str) -> list[str]:
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def parse_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _default_secret_key_file(database_url: str) -> str:
    """Keep the generated secret next to the SQLite database (inside the Docker
    volume). Any other database has no file to sit beside, so it goes in the
    data directory when there is one, which is where the volume is mounted."""
    prefix = "sqlite:///"
    if database_url.startswith(prefix):
        db_path = database_url[len(prefix):]
        if db_path and db_path != ":memory:":
            return os.path.join(os.path.dirname(os.path.abspath(db_path)), ".secret_key")
    elif not os.path.exists(".secret_key") and os.path.isdir("data"):
        return os.path.abspath(os.path.join("data", ".secret_key"))
    return os.path.abspath(".secret_key")


def secret_key_file(database_url: str) -> str:
    return os.getenv("SECRET_KEY_FILE") or _default_secret_key_file(database_url)


def load_secret_key(database_url: str) -> str:
    """Return APP_SECRET_KEY, or a random secret persisted to SECRET_KEY_FILE.

    The random key is generated once and reused so issued tokens survive restarts.
    """
    env_value = os.getenv("APP_SECRET_KEY", "").strip()
    if env_value and env_value not in _PLACEHOLDER_SECRETS:
        return env_value
    if env_value:
        logger.warning("APP_SECRET_KEY is set to a published placeholder value; ignoring it and using a generated secret.")

    path = secret_key_file(database_url)
    try:
        with open(path, encoding="utf-8") as handle:
            existing = handle.read().strip()
        if existing:
            return existing
    except FileNotFoundError:
        logger.debug("No secret key file at %s yet; generating one.", path)
    except OSError as exc:
        logger.warning("Could not read secret key file %s: %s", path, exc)

    generated = secrets.token_urlsafe(64)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        # O_EXCL: if another worker created the file first, use its key instead.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(generated)
        logger.info("Generated a new JWT secret key at %s", path)
        return generated
    except FileExistsError:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip() or generated
    except OSError as exc:
        logger.warning("Could not persist secret key to %s (%s); sessions will reset on restart.", path, exc)
        return generated


def _helo_name(value: str) -> str:
    """A hostname safe to put on an SMTP command line, or the default."""
    value = value.strip().lower()
    if value and re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", value):
        return value
    return "abusebox.invalid"


@dataclass(frozen=True)
class Settings:
    app_name: str = os.getenv("APP_NAME", "AbuseBox API")
    app_debug: bool = parse_bool("APP_DEBUG", False)
    # Hide /swagger/, /redoc/ and /openapi.json.
    disable_api_docs: bool = parse_bool("DISABLE_API_DOCS", False)

    app_secret_key: str = ""
    # The data directory's secret file; the generated admin password is kept beside it.
    secret_key_file: str = ""
    jwt_algorithm: str = os.getenv("JWT_ALGORITHM", "HS256")
    access_token_minutes: int = parse_int("ACCESS_TOKEN_MINUTES", 30)
    refresh_token_days: int = parse_int("REFRESH_TOKEN_DAYS", 14)

    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./app.db")
    cors_allowed_origins: list[str] | None = None

    default_admin_username: str = os.getenv("DEFAULT_ADMIN_USERNAME", "admin")
    default_admin_email: str = os.getenv("DEFAULT_ADMIN_EMAIL", "admin@abusebox.local")
    # Empty: a random password is generated on first start (see init_data.py).
    default_admin_password: str = os.getenv("DEFAULT_ADMIN_PASSWORD", "")
    default_admin_phone: str = os.getenv("DEFAULT_ADMIN_PHONE", "11111111")

    # Per non-admin user, so one account can't overload the scheduler.
    max_assets_per_user: int = parse_int("MAX_ASSETS_PER_USER", 1000)
    # PBKDF2-SHA256 rounds for new password hashes (OWASP recommends 600,000).
    password_hash_rounds: int = parse_int("PASSWORD_HASH_ROUNDS", 600_000)

    abuseipdb_api_key: str = os.getenv("ABUSEIPDB_API_KEY", "")

    # SMTP settings for email alerts
    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = parse_int("SMTP_PORT", 587)
    smtp_username: str = os.getenv("SMTP_USERNAME", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_from_email: str = os.getenv("SMTP_FROM_EMAIL", "")
    smtp_use_tls: bool = parse_bool("SMTP_USE_TLS", True)

    # Webhook alerts
    webhook_url: str = os.getenv("WEBHOOK_URL", "")

    # Scheduler settings
    scheduler_enabled: bool = parse_bool("SCHEDULER_ENABLED", True)
    scheduler_interval_minutes: int = parse_int("SCHEDULER_INTERVAL_MINUTES", 360)

    # WHOIS settings. Some registries (SIDN/.nl among them) answer slowly when
    # they are throttling, so the old fixed 10s was easy to trip (issue #36).
    whois_timeout_seconds: int = parse_int("WHOIS_TIMEOUT_SECONDS", 30)
    # The name the mail-server check gives in EHLO. RFC 2606 .invalid by
    # default: it says who is knocking, and it can never resolve to anyone.
    mail_check_helo: str = _helo_name(os.getenv("MAIL_CHECK_HELO", ""))
    # Registries rate limit by the hour; the scheduler re-checks every asset on
    # its own interval, so answers are reused instead of asked for again.
    whois_cache_minutes: int = parse_int("WHOIS_CACHE_MINUTES", 360)

    def __post_init__(self) -> None:
        object.__setattr__(self, "cors_allowed_origins", parse_csv("APP_CORS_ALLOWED_ORIGINS", "http://localhost:3000"))
        object.__setattr__(self, "secret_key_file", secret_key_file(self.database_url))
        object.__setattr__(self, "app_secret_key", load_secret_key(self.database_url))


settings = Settings()
