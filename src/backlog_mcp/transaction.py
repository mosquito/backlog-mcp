"""A transaction and the lock shared by writers on its connection."""

import asyncio
from dataclasses import dataclass
from types import TracebackType
from typing import Self

from psycopg import AsyncConnection

from .connection import Connection


@dataclass
class Transaction:
    connection: Connection
    lock: asyncio.Lock

    async def __aenter__(self) -> Self:
        await self.lock.acquire()
        try:
            # Transaction control is an inline SQL exception; other queries belong in queries.sql.
            postgres = isinstance(self.connection, AsyncConnection)
            cursor = await self.connection.execute("BEGIN" if postgres else "BEGIN IMMEDIATE")
            await cursor.close()
            if postgres:
                # Match SQLite's writer serialization across server processes. This also
                # protects read/check/write operations such as claims and cycle detection.
                cursor = await self.connection.execute("SELECT pg_advisory_xact_lock(1112296275)")
                await cursor.close()
        except BaseException:
            try:
                # Cancellation can arrive after SQLite queued BEGIN on its worker thread.
                await self.connection.rollback()
            finally:
                self.lock.release()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            if exc_type is None:
                try:
                    await self.connection.commit()
                except BaseException:
                    await self.connection.rollback()
                    raise
            else:
                await self.connection.rollback()
        finally:
            self.lock.release()
