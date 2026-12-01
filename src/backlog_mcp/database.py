"""Connection lifetime and schema initialization."""

import asyncio
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import aiosqlite
from psycopg import AsyncConnection

from .connection import Connection, is_postgres, postgres_row
from .migrate import migrate
from .names import owner_name
from .queries import queries
from .transaction import Transaction

# Connection settings are an inline SQL exception; other queries belong in queries.sql.
PRAGMAS = {
    "busy_timeout": 5000,
    "foreign_keys": "ON",
    "journal_mode": "WAL",
}


@dataclass(eq=False)
class Database:
    path: Path | str
    connection: Connection | None = field(default=None, init=False)
    transaction: Transaction | None = field(default=None, init=False)
    opening: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    def __post_init__(self) -> None:
        if not self.postgres:
            self.path = Path(self.path)

    @property
    def postgres(self) -> bool:
        return is_postgres(self.path)

    @property
    def label(self) -> str:
        # PostgreSQL connection strings can contain passwords. Keep them out of startup logs.
        return "PostgreSQL" if self.postgres else str(self.path)

    @property
    def in_memory(self) -> bool:
        return str(self.path) == ":memory:"

    async def open(self, principal: str) -> Connection:
        async with self.opening:
            if self.connection is not None:
                return self.connection
            connection: Connection
            if self.postgres:
                connection = await AsyncConnection.connect(
                    str(self.path), autocommit=True, row_factory=postgres_row, connect_timeout=10
                )
            else:
                if not self.in_memory:
                    Path(self.path).parent.mkdir(parents=True, exist_ok=True)
                connection = await aiosqlite.connect(str(self.path))
                connection.row_factory = aiosqlite.Row
            transaction = Transaction(connection, asyncio.Lock())
            try:
                for name, value in ({} if self.postgres else PRAGMAS).items():
                    # WAL can return BUSY immediately during concurrent startup.
                    for attempt in range(5):
                        try:
                            cursor = await connection.execute(f"PRAGMA {name} = {value}")
                            await cursor.close()
                            break
                        except sqlite3.OperationalError as error:
                            if (
                                name != "journal_mode"
                                or error.sqlite_errorcode != sqlite3.SQLITE_BUSY
                                or attempt == 4
                            ):
                                raise
                            await asyncio.sleep(0.05)
                await migrate(connection, transaction=transaction)
                async with transaction:
                    await queries(connection).register_principal(
                        connection,
                        identity=principal,
                        handle=owner_name(principal),
                        name=owner_name(principal),
                    )
            except BaseException:
                await connection.close()
                raise
            self.connection = connection
            self.transaction = transaction
            return connection

    async def close(self) -> None:
        from .embeddings import stop

        await stop(self)
        if self.connection is not None:
            await self.connection.close()
            self.connection = None
            self.transaction = None
