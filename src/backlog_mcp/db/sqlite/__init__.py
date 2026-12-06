"""The SQLite engine: one aiosqlite connection, its settings and its schema."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast

import aiosql
import aiosqlite
from aiohttp_tiny_mcp.storage.hub import Hub
from aiohttp_tiny_mcp.storage.sessions import SessionStore

from backlog_mcp.db import Connection, Database, IntegrityError, SearchSyntaxError
from backlog_mcp.db import Transaction as BaseTransaction

from .migrate import migrate as apply_migrations
from .transaction import Transaction

# Connection settings are an inline SQL exception; other queries belong in queries.sql.
PRAGMAS = {
    "busy_timeout": 5000,
    "foreign_keys": "ON",
    "journal_mode": "WAL",
}
QUERIES = aiosql.from_path(Path(__file__).with_name("queries.sql"), "aiosqlite")
#: Parts of FTS5 error messages that tell a bad search expression from other errors.
SEARCH_ERRORS = ("fts5:", "unterminated", "no such column")


class SqliteDatabase(Database):
    native = aiosqlite.Connection
    queries = QUERIES

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    @property
    def location(self) -> str:
        return str(self.path)

    @property
    def in_memory(self) -> bool:
        return str(self.path) == ":memory:"

    async def connect(self) -> tuple[Connection, BaseTransaction]:
        if not self.in_memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = await aiosqlite.connect(str(self.path))
        connection.row_factory = aiosqlite.Row
        try:
            for name, value in PRAGMAS.items():
                # WAL can return BUSY immediately during concurrent startup.
                for attempt in range(5):
                    try:
                        await connection.execute_fetchall(f"PRAGMA {name} = {value}")
                        break
                    except sqlite3.OperationalError as error:
                        if (
                            name != "journal_mode"
                            or error.sqlite_errorcode != sqlite3.SQLITE_BUSY
                            or attempt == 4
                        ):
                            raise
                        await asyncio.sleep(0.05)
        except BaseException:
            await connection.close()
            raise
        return connection, Transaction(connection, asyncio.Lock())

    async def migrate(self, connection: Connection, transaction: BaseTransaction) -> None:
        await apply_migrations(
            cast(aiosqlite.Connection, connection), transaction=cast(Transaction, transaction)
        )

    @staticmethod
    async def version(connection: Any) -> int:
        # Cache invalidation is an inline PRAGMA exception; data queries belong in queries.sql.
        async with connection.execute("PRAGMA data_version") as cursor:
            row = await cursor.fetchone()
        assert row is not None
        return int(row[0])

    @staticmethod
    def translate(error: Exception) -> Exception | None:
        if isinstance(error, sqlite3.IntegrityError):
            return IntegrityError(str(error))
        if isinstance(error, sqlite3.OperationalError) and any(
            token in str(error) for token in SEARCH_ERRORS
        ):
            return SearchSyntaxError(str(error))
        return None

    def protocol(self, open: Callable[[], Awaitable[Connection]]) -> tuple[Any, Hub, SessionStore]:
        from .protocol import ProtocolHub, ProtocolSessions, ProtocolStorage

        storage = ProtocolStorage(self, open)
        return storage, ProtocolHub(storage), ProtocolSessions(storage)
