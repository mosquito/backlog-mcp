"""The SQLite engine: one aiosqlite connection, its settings and its schema."""

from __future__ import annotations

import asyncio
import re
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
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
#: Cyrillic ye and yo; the trigram index keeps them apart.
YE_OR_YO = "[" + chr(0x0435) + chr(0x0451) + "]"
#: The trigram tokenizer with remove_diacritics needs this version.
MINIMUM_VERSION = (3, 45, 0)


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
        if sqlite3.sqlite_version_info < MINIMUM_VERSION:
            needed = ".".join(map(str, MINIMUM_VERSION))
            raise RuntimeError(
                f"SQLite {sqlite3.sqlite_version} is too old: text search needs {needed} or newer"
            )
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
    def text_match(texts: Sequence[str]) -> tuple[str | None, bool]:
        phrases = []
        for text in texts:
            # The trigram index does not fold yo into ye: search the longest part without
            # either letter. Python checks the whole text on the candidates.
            part = max(re.split(YE_OR_YO, text), key=len)
            if len(part) < 3:
                return None, True
            phrases.append('"' + part.replace('"', '""') + '"')
        return (" OR ".join(phrases) or None), False

    @staticmethod
    def translate(error: Exception) -> Exception | None:
        if isinstance(error, sqlite3.IntegrityError):
            return IntegrityError(str(error))
        if isinstance(error, sqlite3.OperationalError) and any(
            token in str(error) for token in SEARCH_ERRORS
        ):
            return SearchSyntaxError(str(error))
        return None

    async def table_rows(self, connection: Any, table: str) -> AsyncIterator[dict[str, Any]]:
        async with connection.execute(f"SELECT * FROM {table} ORDER BY rowid") as cursor:
            async for row in cursor:
                yield dict(row)

    async def find_row(
        self, connection: Any, table: str, key: dict[str, Any]
    ) -> dict[str, Any] | None:
        condition = " AND ".join(f"{name} = ?" for name in key)
        sql = f"SELECT * FROM {table} WHERE {condition}"
        async with connection.execute(sql, tuple(key.values())) as cursor:
            row = await cursor.fetchone()
        return None if row is None else dict(row)

    async def table_columns(self, connection: Any, table: str) -> list[str]:
        async with connection.execute(f"SELECT name FROM pragma_table_info('{table}')") as cursor:
            return [row[0] async for row in cursor]

    async def insert_row(self, connection: Any, table: str, row: dict[str, Any]) -> None:
        names = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        sql = f"INSERT INTO {table} ({names}) VALUES ({marks})"
        async with connection.execute(sql, tuple(row.values())):
            pass

    async def update_row(self, connection: Any, table: str, row: dict[str, Any]) -> None:
        values = {key: value for key, value in row.items() if key != "id"}
        assignments = ", ".join(f"{key} = ?" for key in values)
        sql = f"UPDATE {table} SET {assignments} WHERE id = ?"
        async with connection.execute(sql, (*values.values(), row["id"])):
            pass

    def protocol(self, open: Callable[[], Awaitable[Connection]]) -> tuple[Any, Hub, SessionStore]:
        from .protocol import ProtocolHub, ProtocolSessions, ProtocolStorage

        storage = ProtocolStorage(self, open)
        return storage, ProtocolHub(storage), ProtocolSessions(storage)
