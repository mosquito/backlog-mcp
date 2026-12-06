"""Apply numbered SQL files on the PostgreSQL application connection."""

from __future__ import annotations

import asyncio
import logging
import time
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any, LiteralString

from psycopg import errors, sql

from backlog_mcp.db.migrations import candidates

if TYPE_CHECKING:
    from psycopg import AsyncConnection

    from .transaction import Transaction

# Migration setup and bookkeeping are inline SQL exceptions: the migrator must not
# depend on application queries.sql. Application queries belong in queries.sql;
# application schema changes belong in migrations/*.sql of this engine.
MIGRATIONS = Path(__file__).with_name("migrations")
#: The comment on the migrations table tells a backlog database from a foreign one.
MARKER = "backlog-mcp migrations"
log = logging.getLogger(__name__)


async def rows(
    connection: AsyncConnection[Any], query: LiteralString, *parameters: Any
) -> list[Any]:
    cursor = await connection.execute(query, parameters or None)
    return await cursor.fetchall()


async def migrate(
    connection: AsyncConnection[Any], transaction: Transaction, directory: Path = MIGRATIONS
) -> None:
    """Apply each pending file and record it in the same transaction.

    The writer lock of the transaction makes concurrent startups of several nodes apply
    each file once. A file runs as one simple query, so function bodies stay whole.
    """
    current = "migration setup"
    pending: set[tuple[Path, str]] = set()
    try:
        async with transaction:
            marker = await rows(
                connection,
                "SELECT obj_description(to_regclass('migrations'), 'pg_class')",
            )
            if marker[0][0] != MARKER:
                tables = await rows(
                    connection,
                    "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
                    "AND tablename NOT LIKE 'mcp\\_%'",
                )
                if tables:
                    raise ValueError("Unsupported database schema. Use an empty database.")
                await connection.execute("""
                    CREATE TABLE migrations (
                        filename TEXT PRIMARY KEY,
                        sha256 TEXT NOT NULL,
                        applied_at DOUBLE PRECISION NOT NULL
                    )
                """)
                await connection.execute(
                    sql.SQL("COMMENT ON TABLE migrations IS {}").format(sql.Literal(MARKER))
                )
            files = await asyncio.to_thread(candidates, directory)
            previous = {
                directory / name: checksum
                for name, checksum in await rows(
                    connection, "SELECT filename, sha256 FROM migrations"
                )
            }
            missing = previous.keys() - files.keys()
            if missing:
                raise ValueError(f"applied migration is missing: {min(missing).name}")
            pending = files.items() - previous.items()
            changed = {path for path, _ in pending} & previous.keys()
            if changed:
                raise ValueError(f"applied migration SHA-256 changed: {min(changed).name}")
            log.info("%d migrations needed", len(pending))
            for path, checksum in sorted(pending):
                current = path.name
                log.info("Applying migration %s", path.name)
                content = await asyncio.to_thread(path.read_bytes)
                if sha256(content).hexdigest() != checksum:
                    raise ValueError(f"migration changed after discovery: {path.name}")
                try:
                    await connection.execute(content)
                except errors.InsufficientPrivilege as error:
                    raise RuntimeError(
                        f"{path.name}: {error}. A superuser or the owner of the database must "
                        "run: CREATE EXTENSION pg_trgm; CREATE EXTENSION unaccent;"
                    ) from error
                await connection.execute(
                    "INSERT INTO migrations(filename, sha256, applied_at) VALUES (%s, %s, %s)",
                    (path.name, checksum, time.time()),
                )
            current = "migration commit"
    except BaseException:
        log.exception("Migration failed during %s; transaction rolled back", current)
        raise
    for path, checksum in sorted(pending):
        log.info("Applied migration %s (sha256=%s)", path.name, checksum)
