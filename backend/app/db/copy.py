"""Copy an AbuseBox SQLite database into an empty PostgreSQL one.

    python -m app.db.copy --to postgresql://user@host/abusebox

The source is opened read-only and never changed, so going back is a matter of
pointing DATABASE_URL at it again. The copy is one transaction: it arrives
whole or not at all, and the row counts are compared before it is committed.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from urllib.parse import quote

from alembic.script import ScriptDirectory
from sqlalchemy import Integer, String, create_engine, func, insert, inspect, select, text
from sqlalchemy.engine import Connection, Engine

from app.core.config import settings
from app.db.migrate import _MIGRATIONS_DIR, run_migrations
from app.db.session import Base, database_url

_BATCH = 200


class CopyError(Exception):
    """Something that has to be put right first. The message says what."""


def _open_source(path: str) -> Engine:
    if not os.path.isfile(path):
        raise CopyError(f"No SQLite database at {path}.")
    return create_engine(f"sqlite:///file:{quote(os.path.abspath(path))}?mode=ro&uri=true")


def _check_source(source: Connection) -> None:
    head = ScriptDirectory(str(_MIGRATIONS_DIR)).get_current_head()
    version = None
    if inspect(source).has_table("alembic_version"):
        version = source.execute(text("SELECT version_num FROM alembic_version")).scalar()
    if version != head:
        raise CopyError(
            f"The SQLite database is at schema {version or 'unknown'} and this release needs {head}. "
            "Start this version on SQLite once, so it upgrades itself, then copy."
        )


def _check_target(target: Connection) -> None:
    for table in Base.metadata.sorted_tables:
        if target.execute(select(func.count()).select_from(table)).scalar():
            raise CopyError(
                f"The target already has rows in {table.name}. Copy into an empty database: "
                "create a new one, and do not start AbuseBox on it first."
            )


def _copy_table(source: Connection, target: Connection, table, kept: dict[str, set]) -> tuple[int, int]:
    """Rows copied and rows left out, for one table.

    A row is left out only when the row it belongs to is gone. Releases before
    1.5 did not enforce foreign keys on SQLite, so deleting an asset could
    leave its checks behind. Nothing shows them and PostgreSQL refuses them.
    """
    limits = {c.name: c.type.length for c in table.columns if isinstance(c.type, String) and getattr(c.type, "length", None)}
    parents = [(key.parent.name, key.column.table.name) for key in table.foreign_keys]
    copied = orphaned = 0
    batch: list[dict] = []
    kept[table.name] = set()
    for row in source.execute(select(table).order_by(table.c.id)).mappings():
        values = dict(row)
        if any(values[column] is not None and values[column] not in kept[parent] for column, parent in parents):
            orphaned += 1
            continue
        for name, limit in limits.items():
            if isinstance(values[name], str):
                # PostgreSQL enforces the length and refuses NUL; SQLite did neither.
                values[name] = values[name].replace("\x00", "")[:limit]
        kept[table.name].add(values["id"])
        batch.append(values)
        copied += 1
        if len(batch) >= _BATCH:
            target.execute(insert(table), batch)
            batch = []
    if batch:
        target.execute(insert(table), batch)
    return copied, orphaned


def _reset_sequence(target: Connection, table) -> None:
    """Make the next id follow the copied ones, which were written directly."""
    if target.dialect.name != "postgresql" or not isinstance(table.c.id.type, Integer):
        return
    target.execute(
        text("SELECT setval(pg_get_serial_sequence(:name, 'id'), GREATEST((SELECT MAX(id) FROM " + table.name + "), 1))"),
        {"name": table.name},
    )


def copy_database(source_path: str, target_url: str) -> dict[str, tuple[int, int]]:
    """Copy everything. Returns {table: (rows copied, orphaned rows left out)}."""
    target_url = database_url(target_url)
    if not target_url.startswith("postgresql"):
        raise CopyError("The target must be a PostgreSQL URL, such as postgresql://user@host/abusebox.")
    source_engine, target_engine = _open_source(source_path), create_engine(target_url)
    try:
        with source_engine.connect() as source:
            _check_source(source)
            run_migrations(target_engine)
            result: dict[str, tuple[int, int]] = {}
            kept: dict[str, set] = {}
            with target_engine.begin() as target:
                _check_target(target)
                for table in Base.metadata.sorted_tables:
                    result[table.name] = _copy_table(source, target, table, kept)
                    _reset_sequence(target, table)
                for table in Base.metadata.sorted_tables:
                    expected = result[table.name][0]
                    arrived = target.execute(select(func.count()).select_from(table)).scalar()
                    if arrived != expected:
                        raise CopyError(f"{table.name}: {expected} rows were sent and {arrived} arrived. Nothing was kept.")
            return result
    finally:
        source_engine.dispose()
        target_engine.dispose()


def _default_source() -> str:
    url = settings.database_url
    prefix = "sqlite:///"
    return url[len(prefix):] if url.startswith(prefix) else str(Path("data") / "app.db")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.db.copy", description="Copy an AbuseBox SQLite database into an empty PostgreSQL one.")
    parser.add_argument("--from", dest="source", default=_default_source(), help="SQLite file (default: %(default)s)")
    parser.add_argument("--to", dest="target", default=settings.database_url if settings.database_url.startswith("postgres") else None,
                        help="PostgreSQL URL (default: DATABASE_URL)")
    args = parser.parse_args(argv)
    if not args.target:
        parser.error("say where to copy to with --to, or set DATABASE_URL to the PostgreSQL database")
    try:
        result = copy_database(args.source, args.target)
    except CopyError as exc:
        print(f"Not copied: {exc}", file=sys.stderr)
        return 1
    for table, (copied, orphaned) in result.items():
        print(f"{table}: {copied} rows" + (f", {orphaned} left out because what they belonged to was deleted" if orphaned else ""))
    print("Copied. The SQLite file is unchanged; keep it until you are happy with the new database.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
