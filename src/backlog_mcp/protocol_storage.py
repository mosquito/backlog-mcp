"""Protocol state on the application's connection and transaction lock."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from aiohttp_tiny_mcp.storage.hub import START, Cursor, Event, Hub
from aiohttp_tiny_mcp.storage.sessions import SessionRecord, SessionStore
from aiohttp_tiny_mcp.storage.sqlite import SCHEMA

from .backlog import Backlog
from .connection import Connection
from .queries import queries


@dataclass
class ProtocolStorage:
    """Borrow the connection; only Backlog owns its lifetime."""

    backlog: Backlog
    connection: Connection | None = field(default=None, init=False)
    opening: asyncio.Lock = field(default_factory=asyncio.Lock)
    event_ttl_seconds: float = 3600.0
    sweep_seconds: float = 60.0

    async def open(self) -> Connection:
        async with self.opening:
            connection = await self.backlog.open()
            if self.connection is not connection:
                if not self.backlog.database.postgres:
                    async with self.backlog.transaction:
                        # PostgreSQL protocol tables belong to its initial migration.
                        # SQLite retains the dependency's existing protocol schema.
                        for statement in SCHEMA.split(";"):
                            if statement.strip():
                                cursor = await connection.execute(statement)
                                await cursor.close()
                self.connection = connection
            return connection

    async def close(self) -> None:
        async with self.opening:
            self.connection = None

    async def sweep(self) -> None:
        connection = await self.open()
        async with self.backlog.transaction:
            await queries(connection).mcp_sweep_sessions(connection, now=int(time.time()))
            await queries(connection).mcp_sweep_events(
                connection, before=int(time.time() - self.event_ttl_seconds)
            )

    async def sweeping(self, *, every: float | None = None) -> None:
        while True:
            await asyncio.sleep(every if every is not None else self.sweep_seconds)
            try:
                await self.sweep()
            except Exception:
                logging.getLogger(__name__).exception("Failed to sweep expired MCP state")

    async def cleanup_ctx(self, app: Any) -> AsyncIterator[None]:
        await self.open()
        sweeper = asyncio.create_task(self.sweeping())
        try:
            yield
        finally:
            sweeper.cancel()
            with suppress(asyncio.CancelledError):
                await sweeper
            await self.close()


@dataclass
class ProtocolSessions(SessionStore):
    storage: ProtocolStorage

    async def create(self, session_id: str, data: Mapping[str, Any], *, ttl_seconds: int) -> bool:
        connection = await self.storage.open()
        async with self.storage.backlog.transaction:
            return bool(
                await queries(connection).mcp_create_session(
                    connection,
                    session_id=session_id,
                    data=json.dumps(data),
                    now=int(time.time()),
                    ttl=ttl_seconds,
                )
            )

    async def get(self, session_id: str) -> SessionRecord | None:
        connection = await self.storage.open()
        async with self.storage.backlog.transaction.lock:
            row = await queries(connection).mcp_session(
                connection, session_id=session_id, now=int(time.time())
            )
        return SessionRecord(data=json.loads(row["data"]), version=row["version"]) if row else None

    async def save(
        self,
        session_id: str,
        data: Mapping[str, Any],
        *,
        expected_version: int,
        ttl_seconds: int,
    ) -> bool:
        connection = await self.storage.open()
        async with self.storage.backlog.transaction:
            return bool(
                await queries(connection).mcp_save_session(
                    connection,
                    session_id=session_id,
                    data=json.dumps(data),
                    expected=expected_version,
                    now=int(time.time()),
                    ttl=ttl_seconds,
                )
            )

    async def touch(self, session_id: str, *, ttl_seconds: int) -> bool:
        connection = await self.storage.open()
        async with self.storage.backlog.transaction:
            return bool(
                await queries(connection).mcp_touch_session(
                    connection,
                    session_id=session_id,
                    now=int(time.time()),
                    ttl=ttl_seconds,
                )
            )

    async def delete(self, session_id: str) -> None:
        connection = await self.storage.open()
        async with self.storage.backlog.transaction:
            await queries(connection).mcp_delete_session(connection, session_id=session_id)


@dataclass
class ProtocolHub(Hub):
    storage: ProtocolStorage
    look_again: float = 0.25

    async def publish(self, topic: str, message: Mapping[str, Any]) -> Cursor:
        connection = await self.storage.open()
        async with self.storage.backlog.transaction:
            event_id = await queries(connection).mcp_publish(
                connection, topic=topic, message=json.dumps(message), now=int(time.time())
            )
        return str(event_id)

    async def position(self, topic: str) -> Cursor:
        connection = await self.storage.open()
        async with self.storage.backlog.transaction.lock:
            event_id = await queries(connection).mcp_position(connection, topic=topic)
        return str(event_id) if event_id is not None else START

    async def after(self, topic: str, cursor: Cursor) -> list[Event]:
        connection = await self.storage.open()
        async with self.storage.backlog.transaction.lock:
            rows = queries(connection).mcp_after(connection, topic=topic, cursor=int(cursor or 0))
            return [Event(str(row["id"]), json.loads(row["message"])) async for row in rows]

    async def poll(self, topic: str, cursor: Cursor, *, timeout: float) -> Sequence[Event]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if found := await self.after(topic, cursor):
                return found
            if (left := deadline - loop.time()) <= 0:
                return []
            await asyncio.sleep(min(self.look_again, left))

    async def delete(self, topic: str) -> None:
        connection = await self.storage.open()
        async with self.storage.backlog.transaction:
            await queries(connection).mcp_delete_topic(connection, topic=topic)
