"""Database driver types and PostgreSQL rows with SQLite's lookup interface."""

from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

import aiosqlite
from psycopg import AsyncCursor, ProgrammingError
from psycopg import IntegrityError as PostgresIntegrityError
from psycopg.conninfo import conninfo_to_dict


def is_postgres(location: Path | str) -> bool:
    """Recognize PostgreSQL URLs and libpq keyword connection strings."""
    if isinstance(location, Path):
        return False
    if location.startswith(("postgresql://", "postgres://")):
        return True
    if "=" not in location or "\0" in location:
        return False
    try:
        return bool(conninfo_to_dict(location))
    except ProgrammingError:
        return False


class PostgresRow(dict[str, Any]):
    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


def postgres_row(cursor: AsyncCursor[Any]) -> Callable[[Sequence[Any]], PostgresRow]:
    columns = [column.name for column in cursor.description or ()]
    return lambda values: PostgresRow(zip(columns, values, strict=True))


type Row = aiosqlite.Row | PostgresRow


class Connection(Protocol):
    """The small driver interface shared by application queries and transactions."""

    def execute(
        self, sql: str, parameters: Sequence[Any] = ()
    ) -> Awaitable[aiosqlite.Cursor | AsyncCursor[PostgresRow]]: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...

    async def close(self) -> None: ...


# Driver errors that callers translate into domain errors.
INTEGRITY_ERRORS = (aiosqlite.IntegrityError, PostgresIntegrityError)
