"""Protocol state on the application connection and transaction lock."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, cast

import aiosqlite
from aiohttp_tiny_mcp.storage.hub import Cursor, Event
from aiohttp_tiny_mcp.storage.sessions import SessionRecord
from aiohttp_tiny_mcp.storage.snapshots import Snapshot
from aiohttp_tiny_mcp.storage.sqlite import SCHEMA, SqliteHub, SqliteSessionStore, SqliteStorage

from backlog_mcp.db import Connection, Transaction

if TYPE_CHECKING:
    from . import SqliteDatabase


class ProtocolStorage(SqliteStorage):
    """Borrow the connection; only the database owns its lifetime."""

    def __init__(self, database: SqliteDatabase, open: Callable[[], Awaitable[Connection]]) -> None:
        super().__init__(database.path)
        self.database = database
        self.opener = open

    @property
    def transaction(self) -> Transaction:
        assert self.database.transaction is not None, "database is not open"
        return self.database.transaction

    async def open(self) -> aiosqlite.Connection:
        async with self.opening:
            connection = cast(aiosqlite.Connection, await self.opener())
            if self.connection is not connection:
                async with self.transaction:
                    # The dependency owns this schema. Do not use executescript:
                    # it would commit the transaction before running the schema.
                    for statement in SCHEMA.split(";"):
                        if statement.strip():
                            async with connection.execute(statement):
                                pass
                self.connection = connection
            return connection

    async def close(self) -> None:
        async with self.opening:
            self.connection = None

    async def sweep(self) -> None:
        await self.open()
        async with self.transaction:
            await super().sweep()


class ProtocolSessions(SqliteSessionStore):
    storage: ProtocolStorage

    async def create_snapshot(self, key: str, record: Snapshot, ttl: int) -> bool:
        await self.storage.open()
        async with self.storage.transaction:
            return await super().create_snapshot(key, record, ttl)

    async def get_snapshot(self, key: str) -> Snapshot | None:
        await self.storage.open()
        async with self.storage.transaction.lock:
            return await super().get_snapshot(key)

    async def delete_snapshot(self, key: str) -> None:
        await self.storage.open()
        async with self.storage.transaction:
            await super().delete_snapshot(key)

    async def create(self, session_id: str, data: Mapping[str, Any], *, ttl_seconds: int) -> bool:
        await self.storage.open()
        async with self.storage.transaction:
            return await super().create(session_id, data, ttl_seconds=ttl_seconds)

    async def get(self, session_id: str) -> SessionRecord | None:
        await self.storage.open()
        async with self.storage.transaction.lock:
            return await super().get(session_id)

    async def save(
        self,
        session_id: str,
        data: Mapping[str, Any],
        *,
        expected_version: int,
        ttl_seconds: int,
    ) -> bool:
        await self.storage.open()
        async with self.storage.transaction:
            return await super().save(
                session_id, data, expected_version=expected_version, ttl_seconds=ttl_seconds
            )

    async def touch(self, session_id: str, *, ttl_seconds: int) -> bool:
        await self.storage.open()
        async with self.storage.transaction:
            return await super().touch(session_id, ttl_seconds=ttl_seconds)

    async def delete(self, session_id: str) -> None:
        await self.storage.open()
        async with self.storage.transaction:
            await super().delete(session_id)


class ProtocolHub(SqliteHub):
    storage: ProtocolStorage

    async def publish(self, topic: str, message: Mapping[str, Any]) -> Cursor:
        await self.storage.open()
        async with self.storage.transaction:
            return await super().publish(topic, message)

    async def position(self, topic: str) -> Cursor:
        await self.storage.open()
        async with self.storage.transaction.lock:
            return await super().position(topic)

    async def after(self, topic: str, cursor: Cursor) -> list[Event]:
        await self.storage.open()
        async with self.storage.transaction.lock:
            return await super().after(topic, cursor)

    async def delete(self, topic: str) -> None:
        await self.storage.open()
        async with self.storage.transaction:
            await super().delete(topic)
