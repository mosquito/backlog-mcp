"""Dump a database to JSON Lines and restore it into a database of either engine."""

import asyncio
import gzip
import io
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import new_database
from helpers import External, mutate

from backlog_mcp import backlog as scope
from backlog_mcp import cli
from backlog_mcp import server as operations
from backlog_mcp.auth import user_identity
from backlog_mcp.backlog import Backlog
from backlog_mcp.db import Database, backup, connect
from backlog_mcp.models import Relation, Status


@pytest.fixture(params=["sqlite", "postgres"])
def target(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[str]:
    """The setting of a second, new database; its engine may differ from the source."""
    if request.param == "postgres" and request.getfixturevalue("engine") == "sqlite":
        request.getfixturevalue("postgres_url")
    with new_database(request.param, tmp_path, request) as setting:
        yield setting


async def fill(backlog: Backlog) -> None:
    """Write one record of every kind, history and links included."""
    project, _ = await backlog.current()
    connection = await backlog.open()
    actor = backlog.actor
    await mutate(
        scope.register(connection, actor, user_identity("bob"), "Bob"), backlog.transaction
    )
    await mutate(
        scope.share(connection, actor, project.id, user_identity("bob"), "editor"),
        backlog.transaction,
    )
    first = await mutate(
        operations.add_task(
            connection, actor, project_id=project.id, title="Café", body="Ёлка", tags=["ui"]
        ),
        backlog.transaction,
    )
    second = await mutate(
        operations.add_task(connection, actor, project_id=project.id, title="Second"),
        backlog.transaction,
    )
    await mutate(
        operations.link_task(connection, actor, first.id, Relation.DEPENDS_ON, second.id),
        backlog.transaction,
    )
    await mutate(
        operations.update_task(connection, actor, first.id, status=Status.DOING),
        backlog.transaction,
    )
    await mutate(
        operations.add_comment(connection, actor, first.id, "A comment"), backlog.transaction
    )
    await mutate(
        operations.add_note(
            connection, actor, project_id=project.id, title="Note", body="vm-3", shared=True
        ),
        backlog.transaction,
    )


async def tables(setting: str) -> dict[str, list[dict[str, Any]]]:
    """Every dumped table of a database, as JSON values."""
    database = connect(setting)
    connection, transaction = await database.connect()
    try:
        await database.migrate(connection, transaction)
        found = {}
        for table in backup.TABLES:
            rows = [row async for row in database.table_rows(connection, table)]
            found[table] = json.loads(json.dumps(rows))
        return found
    finally:
        await connection.close()


async def dump(database: Database) -> list[str]:
    stream = io.StringIO()
    await backup.dump(database, stream.write)
    return stream.getvalue().splitlines(keepends=True)


async def test_restore_copies_every_table_and_runs_again(
    backlog: Backlog, db_setting: str, target: str
) -> None:
    await fill(backlog)
    await backlog.close()
    lines = await dump(connect(db_setting))
    assert json.loads(lines[0])["format"] == "backlog-mcp"
    inserted, skipped = await backup.restore(connect(target), lines)
    assert (inserted, skipped) == (len(lines) - 1, 0)
    assert await tables(target) == await tables(db_setting)
    # Rows that are already there are skipped, so a restore can run again.
    assert await backup.restore(connect(target), lines) == (0, len(lines) - 1)
    assert await tables(target) == await tables(db_setting)
    # New records in the restored database get new ids.
    restored = Backlog(connect(target), principal=backlog.principal, cwd=backlog.cwd)
    try:
        project, _ = await restored.current()
        added = await mutate(
            operations.add_task(
                await restored.open(), restored.actor, project_id=project.id, title="New"
            ),
            restored.transaction,
        )
        assert added.id == 3
    finally:
        await restored.close()


async def test_a_different_row_with_the_same_key_changes_nothing(
    backlog: Backlog, db_setting: str, external: External, target: str
) -> None:
    await fill(backlog)
    await backlog.close()
    lines = await dump(connect(db_setting))
    await backup.restore(connect(target), lines)
    before = await tables(target)
    changed = [
        line.replace('"title": "Second"', '"title": "Other"')
        if '"table": "tasks"' in line
        else line
        for line in lines
    ]
    with pytest.raises(backup.BackupError, match="another row with the key"):
        await backup.restore(connect(target), changed)
    assert await tables(target) == before


async def test_a_dump_needs_its_header(db_setting: str) -> None:
    with pytest.raises(backup.BackupError, match="header"):
        await backup.restore(connect(db_setting), ['{"table": "tasks", "row": {}}\n'])
    header = json.dumps({"format": "backlog-mcp", "version": 99})
    with pytest.raises(backup.BackupError, match="version 99"):
        await backup.restore(connect(db_setting), [header + "\n"])


async def test_command_line_dump_and_restore_with_gzip(
    backlog: Backlog,
    db_setting: str,
    target: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli.paths, "config_files", list)
    await fill(backlog)
    await backlog.close()
    archive = tmp_path / "backlog.jsonl.gz"
    assert (
        await asyncio.to_thread(
            cli.main, ["--database", db_setting, "mcp", "db", "dump", "-o", str(archive)]
        )
        == 0
    )
    with gzip.open(archive, "rt", encoding="utf-8") as stream:
        assert json.loads(stream.readline())["format"] == "backlog-mcp"
    assert (
        await asyncio.to_thread(
            cli.main, ["--database", target, "mcp", "db", "restore", "-i", str(archive)]
        )
        == 0
    )
    assert "skipped 0 rows" in " ".join(capsys.readouterr().err.split())
    # Plain JSON Lines through stdout, then stdin.
    assert await asyncio.to_thread(cli.main, ["--database", target, "mcp", "db", "dump"]) == 0
    printed = capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO(printed))
    assert await asyncio.to_thread(cli.main, ["--database", target, "mcp", "db", "restore"]) == 0
    assert "restored 0 rows" in " ".join(capsys.readouterr().err.split())
    assert await tables(target) == await tables(db_setting)
