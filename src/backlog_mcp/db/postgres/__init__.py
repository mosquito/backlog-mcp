"""The PostgreSQL engine: one psycopg connection, its schema, and the change counter."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit, urlunsplit
from weakref import WeakKeyDictionary

import aiosql
import psycopg
from aiohttp_tiny_mcp.storage.hub import Hub
from aiohttp_tiny_mcp.storage.postgres import PostgresHub, PostgresSessionStore, PostgresStorage
from aiohttp_tiny_mcp.storage.sessions import SessionStore
from aiosql.types import SQLOperationType
from psycopg import AsyncConnection, AsyncCursor, sql

from backlog_mcp.db import Connection, Database, IntegrityError, ProtocolStorage
from backlog_mcp.db import Transaction as BaseTransaction

from .migrate import migrate
from .transaction import Revision, Transaction

QUERIES = aiosql.from_path(Path(__file__).with_name("queries.sql"), "apsycopg")
#: Query operations that do not change data.
READS = frozenset(
    {SQLOperationType.SELECT, SQLOperationType.SELECT_ONE, SQLOperationType.SELECT_VALUE}
)
#: Tables with an identity column `id`, and tables without one.
NUMBERED = ("projects", "tasks", "notes", "task_comments")
UNNUMBERED = frozenset(
    {
        "principals",
        "group_members",
        "agent_tokens",
        "project_members",
        "project_roots",
        "task_links",
        "task_edit_claims",
    }
)
#: The change counter state of each open connection.
REVISIONS: WeakKeyDictionary[AsyncConnection[Any], Revision] = WeakKeyDictionary()


def name(table: str) -> sql.Identifier:
    return sql.Identifier(table)


class Row(tuple[Any, ...]):
    """A result row. Read a column by name or by position; `dict(row)` gives a mapping."""

    names: tuple[str, ...]
    positions: dict[str, int]

    def __new__(
        cls, values: Sequence[Any], names: tuple[str, ...], positions: dict[str, int]
    ) -> Row:
        row = super().__new__(cls, values)
        row.names = names
        row.positions = positions
        return row

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            return super().__getitem__(self.positions[key])
        return super().__getitem__(key)

    def keys(self) -> tuple[str, ...]:
        return self.names


def rows(cursor: AsyncCursor[Any]) -> Callable[[Sequence[Any]], Row]:
    names = tuple(column.name for column in cursor.description or ())
    positions = {name: position for position, name in enumerate(names)}
    return lambda values: Row(values, names, positions)


class Queries:
    """The PostgreSQL queries. A write query marks the open transaction for the counter."""

    def __getattr__(self, name: str) -> Callable[..., Any]:
        query = getattr(QUERIES, name)
        if query.operation in READS:
            return cast(Callable[..., Any], query)

        def write(connection: AsyncConnection[Any], *args: Any, **kwargs: Any) -> Any:
            REVISIONS[connection].dirty = True
            return query(connection, *args, **kwargs)

        return write


class Lender:
    """A pool for aiohttp-tiny-mcp that lends the one application connection.

    Each use holds the writer lock of this process, so that protocol state never runs inside
    an application transaction. The protocol storage opens its own transactions.
    """

    closed = False

    def __init__(self, database: PostgresDatabase, open: Callable[[], Awaitable[Connection]]):
        self.database = database
        self.opener = open

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[AsyncConnection[Any]]:
        connection = cast(AsyncConnection[Any], await self.opener())
        transaction = self.database.transaction
        assert transaction is not None, "database is not open"
        async with transaction.lock:
            yield connection

    async def open(self) -> None:
        return None

    async def close(self) -> None:
        return None


class PostgresDatabase(Database):
    native = AsyncConnection
    queries = Queries()

    def __init__(self, url: str) -> None:
        super().__init__()
        self.url = url

    @property
    def location(self) -> str:
        # A connection string can hold a password. Keep it out of the logs.
        parts = urlsplit(self.url)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        user = f"{parts.username}@" if parts.username else ""
        return urlunsplit((parts.scheme, user + host, parts.path, "", ""))

    async def connect(self) -> tuple[Connection, BaseTransaction]:
        connection = await AsyncConnection.connect(self.url, autocommit=True, row_factory=rows)
        revision = Revision()
        REVISIONS[connection] = revision
        return connection, Transaction(connection, asyncio.Lock(), revision)

    async def migrate(self, connection: Connection, transaction: BaseTransaction) -> None:
        await migrate(cast(AsyncConnection[Any], connection), cast(Transaction, transaction))

    @staticmethod
    async def version(connection: Any) -> int:
        """Change only after a commit of another node.

        The caller holds the writer lock of this process, so no own transaction is open.
        """
        revision = REVISIONS[connection]
        value = await QUERIES.revision(connection)
        if value != revision.seen:
            revision.seen = value
            revision.version += 1
        return revision.version

    @staticmethod
    def text_match(texts: Sequence[str]) -> tuple[str | None, bool]:
        # One case-insensitive regular expression; pg_trgm indexes accelerate it.
        alternatives = [re.sub(r"(\W)", r"\\\1", text) for text in texts]
        return ("|".join(alternatives) or None), False

    @staticmethod
    def translate(error: Exception) -> Exception | None:
        if isinstance(error, psycopg.errors.IntegrityError):
            return IntegrityError(str(error))
        return None

    async def table_rows(self, connection: Any, table: str) -> AsyncIterator[dict[str, Any]]:
        order = "" if table in UNNUMBERED else " ORDER BY id"
        cursor = await connection.execute(sql.SQL("SELECT * FROM {}" + order).format(name(table)))
        async for row in cursor:
            yield dict(row)

    async def find_row(
        self, connection: Any, table: str, key: dict[str, Any]
    ) -> dict[str, Any] | None:
        query = sql.SQL("SELECT * FROM {} WHERE {}").format(
            name(table),
            sql.SQL(" AND ").join(
                sql.SQL("{} = %s").format(sql.Identifier(column)) for column in key
            ),
        )
        cursor = await connection.execute(query, tuple(key.values()))
        row = await cursor.fetchone()
        return None if row is None else dict(row)

    async def table_columns(self, connection: Any, table: str) -> list[str]:
        cursor = await connection.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position",
            (table,),
        )
        return [row[0] async for row in cursor]

    async def insert_row(self, connection: Any, table: str, row: dict[str, Any]) -> None:
        query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            name(table),
            sql.SQL(", ").join(map(sql.Identifier, row)),
            sql.SQL(", ").join(sql.Placeholder() * len(row)),
        )
        await connection.execute(query, tuple(row.values()))
        # Other nodes must notice the restored data.
        REVISIONS[connection].dirty = True

    async def update_row(self, connection: Any, table: str, row: dict[str, Any]) -> None:
        values = {key: value for key, value in row.items() if key != "id"}
        query = sql.SQL("UPDATE {} SET {} WHERE id = %s").format(
            name(table),
            sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(key)) for key in values),
        )
        await connection.execute(query, (*values.values(), row["id"]))

    async def restored(self, connection: Any) -> None:
        # Restored rows keep their ids: move each identity past the largest one.
        for table in NUMBERED:
            await connection.execute(
                sql.SQL(
                    "SELECT setval(pg_get_serial_sequence(%s, 'id'), "
                    "COALESCE((SELECT max(id) FROM {}), 0) + 1, false)"
                ).format(name(table)),
                (table,),
            )

    def protocol(
        self, open: Callable[[], Awaitable[Connection]]
    ) -> tuple[ProtocolStorage, Hub, SessionStore]:
        storage = PostgresStorage(cast(Any, Lender(self, open)))
        return storage, PostgresHub(storage), PostgresSessionStore(storage)
