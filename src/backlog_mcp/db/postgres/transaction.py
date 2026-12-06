"""The PostgreSQL transaction, the writer lock of all nodes, and the change counter."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import TracebackType
from typing import TYPE_CHECKING, Any, Self

from backlog_mcp.db import Transaction as BaseTransaction

if TYPE_CHECKING:
    from psycopg import AsyncConnection

#: The advisory lock key of backlog writers. It is the SQLite application id of backlog.
WRITERS = 1112296275


@dataclass
class Revision:
    """What one connection knows about the change counter.

    `seen` is the last counter value that this node knows completely. A change by another
    node makes the stored value differ from `seen`; then `version` changes.
    """

    seen: int | None = None
    version: int = 0
    #: True after a write query in the open transaction.
    dirty: bool = False


@dataclass
class Transaction(BaseTransaction):
    """BEGIN, then the writer lock of all nodes, as BEGIN IMMEDIATE does on SQLite.

    A transaction that ran a write query increments the change counter before COMMIT.
    """

    connection: AsyncConnection[Any]
    lock: asyncio.Lock
    revision: Revision = field(default_factory=Revision)

    async def __aenter__(self) -> Self:
        await self.lock.acquire()
        try:
            # Transaction control is an inline SQL exception; other queries belong in queries.sql.
            await self.connection.execute("BEGIN")
            await self.connection.execute("SELECT pg_advisory_xact_lock(%s)", (WRITERS,))
        except BaseException:
            try:
                await self.connection.rollback()
            finally:
                self.lock.release()
            raise
        self.revision.dirty = False
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        from . import QUERIES

        try:
            if exc_type is None:
                try:
                    value = None
                    if self.revision.dirty:
                        value = await QUERIES.bump_revision(self.connection)
                    await self.connection.commit()
                except BaseException:
                    await self.connection.rollback()
                    raise
                if value is not None and self.revision.seen == value - 1:
                    # No other node wrote between the last read and this commit.
                    self.revision.seen = value
            else:
                await self.connection.rollback()
        finally:
            self.revision.dirty = False
            self.lock.release()
