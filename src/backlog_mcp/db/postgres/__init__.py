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
from psycopg import AsyncConnection, AsyncCursor

from backlog_mcp.db import Connection, Database, IntegrityError, ProtocolStorage
from backlog_mcp.db import Transaction as BaseTransaction

from .migrate import migrate
from .transaction import Revision, Transaction

QUERIES = aiosql.from_path(Path(__file__).with_name("queries.sql"), "apsycopg")
#: Query operations that do not change data.
READS = frozenset(
    {SQLOperationType.SELECT, SQLOperationType.SELECT_ONE, SQLOperationType.SELECT_VALUE}
)
#: The change counter state of each open connection.
REVISIONS: WeakKeyDictionary[AsyncConnection[Any], Revision] = WeakKeyDictionary()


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

    def protocol(
        self, open: Callable[[], Awaitable[Connection]]
    ) -> tuple[ProtocolStorage, Hub, SessionStore]:
        storage = PostgresStorage(cast(Any, Lender(self, open)))
        return storage, PostgresHub(storage), PostgresSessionStore(storage)
