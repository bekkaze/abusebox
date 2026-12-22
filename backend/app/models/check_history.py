from datetime import UTC, datetime

from sqlalchemy import JSON, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.db.types import UTCNaive


class CheckHistory(Base):
    __tablename__ = "check_histories"
    # `created` sits after the result in each row, so finding a check by date
    # without this reads every stored result.
    __table_args__ = (Index("ix_check_histories_hostname_created", "hostname_id", "created", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    hostname_id: Mapped[int] = mapped_column(ForeignKey("hostnames.id", ondelete="CASCADE"), nullable=False, index=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="current", nullable=False)
    created: Mapped[datetime] = mapped_column(UTCNaive, default=lambda: datetime.now(UTC), nullable=False)
    updated: Mapped[datetime] = mapped_column(UTCNaive, default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC), nullable=False)

    hostname_ref = relationship("Hostname", back_populates="checks")
