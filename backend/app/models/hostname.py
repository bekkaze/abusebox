from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.db.types import UTCNaive


class Hostname(Base):
    __tablename__ = "hostnames"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    hostname_type: Mapped[str] = mapped_column(String(20), nullable=False)
    hostname: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Who is accountable for this asset: a team, a person, a customer. A free
    # label rather than a user relation, because assets are private to the
    # account that added them (see migration 0004).
    owner: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # What the asset is for, which decides what risk score 2 counts: mail, web
    # or domain. `role` is someone's choice; `seen_role` is what the checks last
    # showed, used while `role` is empty (see services/roles.py).
    role: Mapped[str | None] = mapped_column(String(10), nullable=True)
    seen_role: Mapped[str | None] = mapped_column(String(10), nullable=True)
    is_alert_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_monitor_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    is_blacklisted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # The lists behind is_blacklisted: every listing that has been announced
    # and not seen to clear. Kept here because no single check knows it. A list
    # that does not answer says nothing, and its listing stays open until it
    # does. NULL until the first check after the upgrade to 1.7.
    open_listings: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    # Check toggles — which tools to run during monitoring
    check_blacklist: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    check_abuseipdb: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    check_dns: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    check_ssl: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    check_whois: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    check_email_security: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    check_server_status: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Reverse DNS and the SMTP handshake (1.6). Off for every asset that
    # existed before the upgrade; on by default for an address added after.
    check_mail_server: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    check_interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    last_checked: Mapped[datetime | None] = mapped_column(UTCNaive, nullable=True, default=None)
    created: Mapped[datetime] = mapped_column(UTCNaive, default=lambda: datetime.now(UTC), nullable=False)
    updated: Mapped[datetime] = mapped_column(UTCNaive, default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC), nullable=False)

    user = relationship("User", back_populates="hostnames")
    checks = relationship("CheckHistory", back_populates="hostname_ref", cascade="all, delete-orphan")
    events = relationship("AssetEvent", back_populates="hostname_ref", cascade="all, delete-orphan")
    removal_requests = relationship("RemovalRequest", back_populates="hostname_ref", cascade="all, delete-orphan")
