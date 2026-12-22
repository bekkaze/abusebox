"""Column types that behave the same on SQLite and PostgreSQL."""

from datetime import UTC, datetime

from sqlalchemy import DateTime
from sqlalchemy.types import TypeDecorator


class UTCNaive(TypeDecorator):
    """A UTC time stored without an offset, whichever database holds it.

    SQLite drops an offset, so every stored time has always been bare UTC.
    PostgreSQL converts one instead, into the *session's* time zone, so the
    same write on a server set to Asia/Tokyo would be nine hours out. Removing
    the offset here leaves neither database anything to interpret.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None or value.tzinfo is None:
            return value
        return value.astimezone(UTC).replace(tzinfo=None)


def fit(row):
    """*row* with every text value cut to its column's length.

    SQLite ignores the length in VARCHAR(255) and PostgreSQL refuses the row,
    so text that arrives from outside, such as a DMARC report, is cut to size
    before it is saved.
    """
    for column in row.__table__.columns:
        limit = getattr(column.type, "length", None)
        value = getattr(row, column.key)
        if limit and isinstance(value, str) and len(value) > limit:
            setattr(row, column.key, value[:limit])
    return row
