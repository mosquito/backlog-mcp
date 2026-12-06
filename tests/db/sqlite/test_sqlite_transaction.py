"""The SQLite transaction: BEGIN IMMEDIATE, and the lock after a failure or a cancellation."""

import asyncio
from unittest.mock import AsyncMock

import aiosqlite
import pytest

from backlog_mcp.backlog import Backlog
from backlog_mcp.db.sqlite.transaction import Transaction

pytestmark = pytest.mark.engine("sqlite")


@pytest.mark.parametrize("stage", ["begin", "commit", "rollback"])
async def test_failure_releases_lock(stage: str) -> None:
    connection = AsyncMock()
    transaction = Transaction(connection, asyncio.Lock())
    error = RuntimeError(stage)
    connection.execute.side_effect = error if stage == "begin" else None
    if stage != "begin":
        getattr(connection, stage).side_effect = error
    with pytest.raises(RuntimeError, match=stage):
        async with transaction:
            if stage == "rollback":
                raise ValueError("body failed")
    assert not transaction.lock.locked()
    if stage == "commit":
        connection.rollback.assert_awaited_once()


async def test_cancelled_begin_rolls_back_before_unlocking(
    backlog: Backlog, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = await backlog.open()
    original = connection.execute
    started = asyncio.Event()

    async def begin(sql: str) -> aiosqlite.Cursor:
        cursor = await original(sql)
        try:
            started.set()
            await asyncio.Event().wait()
        except BaseException:
            await cursor.close()
            raise
        return cursor

    monkeypatch.setattr(connection, "execute", begin)
    pending = asyncio.create_task(backlog.transaction.__aenter__())
    await started.wait()
    assert connection.in_transaction
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert not connection.in_transaction
    assert not backlog.transaction.lock.locked()
    monkeypatch.setattr(connection, "execute", original)
    async with backlog.transaction:
        assert connection.in_transaction
