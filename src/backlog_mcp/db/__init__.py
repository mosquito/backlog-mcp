"""Database engines behind one interface.

Code outside this package uses only the names of this module. Each engine is a subpackage
with its own migrations, queries and connection code. The database setting selects the
engine once, in `connect`.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Sequence
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, ClassVar, Protocol, Self

from backlog_mcp.names import owner_name

if TYPE_CHECKING:
    from aiohttp_tiny_mcp.storage.hub import Hub
    from aiohttp_tiny_mcp.storage.sessions import SessionStore


class Row(Protocol):
    """A result row. Read a column by name; `keys` gives the column names."""

    def __getitem__(self, key: str, /) -> Any: ...

    def keys(self) -> Iterable[str]: ...


class Connection(Protocol):
    """The engine connection. Pass it to `QUERIES`; do not run SQL on it directly."""

    async def close(self) -> None: ...


class IntegrityError(Exception):
    """A query broke a constraint. The engine error is the cause."""


class SearchSyntaxError(ValueError):
    """The engine refused a text-search expression. The engine error is the cause."""


class Transaction(ABC):
    """One write transaction at a time on a connection.

    Writers hold `lock` for the whole transaction. Readers that must not see a partial
    write hold only `lock`.
    """

    lock: asyncio.Lock

    @abstractmethod
    async def __aenter__(self) -> Self: ...

    @abstractmethod
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...


class ProtocolStorage(Protocol):
    """MCP sessions and notification events in the application database."""

    async def open(self) -> Any: ...

    async def close(self) -> None: ...

    async def sweep(self) -> None: ...

    def cleanup_ctx(self, app: Any) -> AsyncIterator[None]: ...


class Database(ABC):
    """One connection per process, its transaction, and the schema of one engine.

    A subclass names its native connection class in `native`. `QUERIES` and
    `data_version` use that class to find the engine of a connection.
    """

    engines: ClassVar[dict[type, type[Database]]] = {}
    native: ClassVar[type]
    queries: ClassVar[Any]

    def __init__(self) -> None:
        self.connection: Connection | None = None
        self.transaction: Transaction | None = None
        self.opening = asyncio.Lock()

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        Database.engines[cls.native] = cls

    @property
    @abstractmethod
    def location(self) -> str:
        """Where the data is, for logs. It must not contain a password."""

    @abstractmethod
    async def connect(self) -> tuple[Connection, Transaction]:
        """Open the native connection, apply its settings and make its transaction."""

    @abstractmethod
    async def migrate(self, connection: Connection, transaction: Transaction) -> None:
        """Apply the pending migrations of this engine."""

    @staticmethod
    @abstractmethod
    async def version(connection: Any) -> int:
        """A number that changes after another connection commits a change."""

    @staticmethod
    @abstractmethod
    def text_match(texts: Sequence[str]) -> tuple[str | None, bool]:
        """The `match` and `scan` arguments of a text-search candidate query.

        `texts` are folded quoted texts. A record that contains one of them must be among
        the candidates. `scan` is True when the index cannot find a text, so the query
        reads every record in scope.
        """

    @staticmethod
    @abstractmethod
    def translate(error: Exception) -> Exception | None:
        """Return the interface error for an engine error, or None to keep it."""

    # Backup statements are an inline SQL exception, like the migrator: they work on every
    # application table, and `backup.TABLES` gives the only table names they accept.
    @abstractmethod
    def table_rows(self, connection: Any, table: str) -> AsyncIterator[dict[str, Any]]:
        """Every row of an application table, as column names and values."""

    @abstractmethod
    async def find_row(
        self, connection: Any, table: str, key: dict[str, Any]
    ) -> dict[str, Any] | None:
        """The row of an application table with these key values, or None."""

    @abstractmethod
    async def table_columns(self, connection: Any, table: str) -> list[str]:
        """The column names of an application table."""

    @abstractmethod
    async def insert_row(self, connection: Any, table: str, row: dict[str, Any]) -> None:
        """Insert one row with its given values, the id included."""

    @abstractmethod
    async def update_row(self, connection: Any, table: str, row: dict[str, Any]) -> None:
        """Set the given columns of the row with the given `id`."""

    async def restored(self, connection: Any) -> None:
        """Make the database ready after a restore inside the same transaction."""
        return

    @abstractmethod
    def protocol(
        self, open: Callable[[], Awaitable[Connection]]
    ) -> tuple[ProtocolStorage, Hub, SessionStore]:
        """Protocol storage that borrows the application connection and transaction."""

    async def open(self, principal: str) -> Connection:
        async with self.opening:
            if self.connection is not None:
                return self.connection
            connection, transaction = await self.connect()
            try:
                await self.migrate(connection, transaction)
                async with transaction:
                    await QUERIES.register_principal(
                        connection,
                        identity=principal,
                        handle=owner_name(principal),
                        name=owner_name(principal),
                    )
                    if await QUERIES.principal_kind(connection, identity=principal) == "group":
                        raise PermissionError(f"{principal!r} is a group: a group cannot sign in")
            except BaseException:
                await connection.close()
                raise
            self.connection = connection
            self.transaction = transaction
            return connection

    async def close(self) -> None:
        from backlog_mcp.embeddings import stop

        await stop(self)
        if self.connection is not None:
            await self.connection.close()
            self.connection = None
            self.transaction = None


def engine(connection: Any) -> type[Database]:
    """The engine that made this connection."""
    try:
        return Database.engines[type(connection)]
    except KeyError:
        raise TypeError(f"no database engine for {type(connection).__name__}") from None


class Queries:
    """Run each named query with the queries of the engine that owns the connection.

    A query gives an awaitable or, for a plain select, an async iterator of rows. The engine
    error of a query becomes `IntegrityError` or `SearchSyntaxError` when the engine
    translates it; other errors pass unchanged.
    """

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def call(connection: Any, *args: Any, **kwargs: Any) -> Any:
            found = engine(connection)
            result = getattr(found.queries, name)(connection, *args, **kwargs)
            if hasattr(result, "__aiter__"):
                return rows(found, result)
            return value(found, result)

        call.__name__ = name
        return call


async def value(found: type[Database], result: Awaitable[Any]) -> Any:
    try:
        return await result
    except Exception as error:
        translated = found.translate(error)
        if translated is None:
            raise
        raise translated from error


async def rows(found: type[Database], result: AsyncIterator[Any]) -> AsyncIterator[Any]:
    try:
        async for row in result:
            yield row
    except Exception as error:
        translated = found.translate(error)
        if translated is None:
            raise
        raise translated from error


QUERIES = Queries()


def text_match(connection: Connection, texts: Sequence[str]) -> tuple[str | None, bool]:
    """The candidate arguments of a text search for the engine of this connection."""
    return engine(connection).text_match(texts)


async def data_version(connection: Connection) -> int:
    """A number that changes after another connection commits a change."""
    return await engine(connection).version(connection)


#: A database setting with one of these prefixes is a PostgreSQL connection URL.
POSTGRES_SCHEMES = ("postgresql://", "postgres://")
EXTRA = "PostgreSQL needs the postgres extra: install 'backlog-tiny-mcp[postgres]'"


def connect(setting: Path | str) -> Database:
    """The database for a database setting. The engine is chosen here, once.

    A PostgreSQL URL selects PostgreSQL; any other value is the path of a SQLite file.
    Without psycopg, a PostgreSQL URL gives a RuntimeError that names the extra.
    """
    text = str(setting)
    if text.startswith(POSTGRES_SCHEMES):
        try:
            from .postgres import PostgresDatabase
        except ImportError as error:
            if (error.name or "").startswith("psycopg"):
                raise RuntimeError(EXTRA) from error
            raise
        return PostgresDatabase(text)
    from .sqlite import SqliteDatabase

    return SqliteDatabase(Path(setting))


def normalize(setting: Path | str) -> str:
    """The setting as another process must receive it: a SQLite path becomes absolute."""
    text = str(setting)
    if text.startswith(POSTGRES_SCHEMES):
        return text
    return str(Path(text).expanduser().resolve())


__all__ = (
    "QUERIES",
    "Connection",
    "Database",
    "IntegrityError",
    "ProtocolStorage",
    "Row",
    "SearchSyntaxError",
    "Transaction",
    "connect",
    "data_version",
    "engine",
    "normalize",
    "text_match",
)
