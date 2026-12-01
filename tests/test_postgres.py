"""Database contracts shared by SQLite and a real, isolated PostgreSQL schema.

Set BACKLOG_TEST_POSTGRES to a disposable PostgreSQL URL to run both backends.
"""

import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path
from shutil import copyfile
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import numpy as np
import pytest
from aiohttp.test_utils import TestServer
from aiohttp_tiny_mcp import Client
from aiohttp_tiny_mcp.testing import connect, pick
from helpers import mutate
from psycopg import AsyncConnection, sql
from psycopg.conninfo import make_conninfo
from psycopg.errors import UndefinedTable

from backlog_mcp import backlog as scope
from backlog_mcp import cli, embeddings, server
from backlog_mcp.backlog import Backlog
from backlog_mcp.httpd import STORAGE, application
from backlog_mcp.migrate import POSTGRES_MIGRATIONS, migrate
from backlog_mcp.models import Priority, Relation, Status
from backlog_mcp.protocol_storage import ProtocolHub, ProtocolSessions, ProtocolStorage
from backlog_mcp.records import AssignmentConflict
from backlog_mcp.server import ACTIVE, registry


@pytest.fixture(params=["sqlite", "postgres"])
async def store(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Backlog]:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / ".git").mkdir()
    if request.param == "sqlite":
        instance = Backlog(tmp_path / "backlog.sqlite3", cwd=root, computer="here")
        token = ACTIVE.set(instance)
        try:
            yield instance
        finally:
            ACTIVE.reset(token)
            await instance.close()
        return
    dsn = os.environ.get("BACKLOG_TEST_POSTGRES")
    if not dsn:
        pytest.skip("set BACKLOG_TEST_POSTGRES to run PostgreSQL integration tests")
    schema = "backlog_test_" + uuid4().hex
    async with await AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        if dsn.startswith(("postgresql://", "postgres://")):
            parts = urlsplit(dsn)
            parameters = dict(parse_qsl(parts.query))
            parameters["options"] = f"-csearch_path={schema}"
            target = urlunsplit(parts._replace(query=urlencode(parameters)))
        else:
            target = make_conninfo(dsn, options=f"-csearch_path={schema}")
        instance = Backlog(target, cwd=root, computer="here")
        token = ACTIVE.set(instance)
        try:
            yield instance
        finally:
            ACTIVE.reset(token)
            await instance.close()
            await admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


async def test_mcp_task_round_trip(store: Backlog) -> None:
    async with connect(registry, adapter="2025-06-18") as client:
        result = await client.call_tool("task_add", {"title": "PostgreSQL task"})
        assert not result.is_error, result
        result = await client.call_tool("task_list", {})
        assert not result.is_error, result
        assert "PostgreSQL task" in str(result)


async def test_projects_and_partial_updates(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    saved = await mutate(
        scope.update_project(
            connection, store.actor, project.id, preferred_language="nl", archived=True
        ),
        store.transaction,
    )
    assert saved.preferred_language == "nl" and saved.archived
    assert await scope.read_projects(connection, store.actor) == []
    assert len(await scope.read_projects(connection, store.actor, archived=True)) == 1
    saved = await mutate(
        scope.update_project(
            connection, store.actor, project.id, preferred_language=None, archived=False
        ),
        store.transaction,
    )
    assert saved.preferred_language is None and not saved.archived
    assert (
        await scope.project_for_path(connection, store.actor, store.cwd / "child", computer="here")
    ).id == project.id
    assert (
        await scope.project_by_slug(connection, store.actor, project.full_name)
    ).id == project.id
    assert await scope.computers(connection, store.actor) == ["here"]
    assert await scope.slugs(connection, store.actor, owned=True) == [project.slug]
    assert await mutate(
        scope.delete_project(connection, store.actor, project.id), store.transaction
    )
    assert await scope.read_project(connection, store.actor, project.id) is None


async def test_task_filters_history_and_nullable_updates(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    task = await mutate(
        server.add_task(connection, store.actor, project_id=project.id, title="First", tags=["db"]),
        store.transaction,
    )
    updated = await mutate(
        server.update_task(
            connection,
            store.actor,
            task.id,
            title="Changed",
            status=Status.DONE,
            priority=Priority.HIGH,
        ),
        store.transaction,
    )
    assert updated.title == "Changed" and updated.closed_at is not None
    assert [c.kind for c in await server.read_comments(connection, store.actor)] == ["status"]
    reopened = await mutate(
        server.update_task(connection, store.actor, task.id, status=Status.TODO), store.transaction
    )
    assert reopened.closed_at is None
    assert await server.count_tasks(connection, store.actor, status=[Status.TODO], tag="db") == 1
    assert await server.count_tasks(connection, store.actor, status=[Status.DONE]) == 0
    assert len(await server.read_tasks(connection, store.actor, computer="here", limit=-1)) == 1
    assert await server.read_tags(connection, store.actor) == ["db"]
    assert await server.group(connection, store.actor, "status") == {"todo": 1}
    assert await server.group(connection, store.actor, "priority") == {"1": 1}
    comment = await mutate(
        server.add_comment(connection, store.actor, task.id, "A comment"), store.transaction
    )
    assert (await server.read_comment(connection, store.actor, comment.id)).body == "A comment"
    assert await server.count_comments(connection, store.actor, task.id) == 3


async def test_memory_permissions_visibility_and_null_filters(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    stranger = store.view(principal="reader")
    async with store.transaction:
        await scope.register(connection, store.actor, "reader", "Reader")
        await scope.share(connection, store.actor, project.id, "reader", "reader")
        private = await server.add_note(
            connection, store.actor, project_id=project.id, title="Rule", body="Personal"
        )
        shared = await server.add_note(
            connection, store.actor, project_id=project.id, title="Rule", body="Shared", shared=True
        )
    assert await server.read_note(connection, stranger.actor, private.id) is None
    assert (await server.read_note(connection, stranger.actor, shared.id)).body == "Shared"
    assert await server.count_notes(connection, store.actor, shared=False) == 1
    assert await server.count_notes(connection, stranger.actor) == 1
    assert (
        await server.note_by_title(
            connection, store.actor, "Rule", project_id=project.id, shared=False
        )
    ).id == private.id
    changed = await mutate(
        server.update_note(
            connection, store.actor, shared.id, title="Shared rule", global_scope=True
        ),
        store.transaction,
    )
    assert changed.global_scope
    appended = await mutate(
        server.append_note(connection, store.actor, shared.id, "More"), store.transaction
    )
    assert appended.body == "Shared\n\nMore"
    with pytest.raises(PermissionError):
        await mutate(
            server.add_task(connection, stranger.actor, project_id=project.id, title="Forbidden"),
            store.transaction,
        )
    assert await mutate(server.delete_note(connection, store.actor, private.id), store.transaction)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ('"login token"', {"login token"}),
        ('"login" "token"', {"login token", "login legacy token"}),
        ('"log"*', {"login token", "login legacy token"}),
        ('"login" NOT "legacy"', {"login token"}),
        ('("login" OR "password") AND "token"', {"login token", "login legacy token"}),
        ('"absent"', set()),
        ('""', set()),
        ('"login" OR ""', {"login token", "login legacy token"}),
        ('"login" AND ""', set()),
        ('"login" NOT ""', {"login token", "login legacy token"}),
        ('"token" NOT "login" "legacy"', {"login token"}),
    ],
)
async def test_text_search(store: Backlog, query: str, expected: set[str]) -> None:
    project, _ = await store.current()
    connection = await store.open()
    async with store.transaction:
        for title in ("login token", "login legacy token", "password reset"):
            await server.add_task(connection, store.actor, project_id=project.id, title=title)
    found = await server.search_tasks(connection, store.actor, query, raw=True)
    assert {task.title for task in found} == expected


async def test_all_search_kinds_and_filters(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    async with store.transaction:
        task = await server.add_task(
            connection,
            store.actor,
            project_id=project.id,
            title="Needle task",
            body="needle body",
            tags=["db"],
        )
        await server.add_comment(connection, store.actor, task.id, "needle comment")
        await server.add_note(
            connection, store.actor, project_id=project.id, title="Needle note", body="needle body"
        )
    tasks = await server.search_tasks(
        connection, store.actor, "need", project_id=project.id, tag="db", status=[Status.TODO]
    )
    assert [item.id for item in tasks] == [task.id]
    assert "[needle]" in tasks[0].snippet.lower()
    assert len(await server.search_notes(connection, store.actor, "need")) == 1
    assert len(await server.read_comments(connection, store.actor, query="need")) == 1
    assert len(await server.search_projects(connection, store.actor, project.slug)) == 1
    assert await server.search_tasks(connection, store.actor, "need", computer="elsewhere") == []
    assert (
        await server.search_notes(connection, store.view(principal="stranger").actor, "need") == []
    )


async def test_transactions_and_reopening(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    observer = Backlog(store.database.path, principal=store.principal)
    try:
        other = await observer.open()
        async with store.transaction:
            task = await server.add_task(
                connection, store.actor, project_id=project.id, title="Committed"
            )
            assert await server.read_task(other, store.actor, task.id) is None
        assert (await server.read_task(other, store.actor, task.id)).title == "Committed"
        with pytest.raises(ValueError, match="rollback"):
            async with store.transaction:
                await server.update_task(connection, store.actor, task.id, title="Discarded")
                await server.add_comment(connection, store.actor, task.id, "Discarded")
                raise ValueError("rollback")
        assert (await server.read_task(other, store.actor, task.id)).title == "Committed"
        assert await server.read_comments(other, store.actor, task_id=task.id) == []
        await store.close()
        reopened = await store.open()
        assert (await server.read_task(reopened, store.actor, task.id)).title == "Committed"
    finally:
        await observer.close()


async def test_concurrent_claims_across_connections(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    async with store.transaction:
        task = await server.add_task(connection, store.actor, project_id=project.id, title="Claim")
    observer = Backlog(store.database.path, principal=store.principal, computer="here")
    try:
        other = await observer.open()

        async def claim(backlog: Backlog, marker: str) -> str:
            current = await backlog.open()
            async with backlog.transaction:
                saved, _ = await server.claim_task(
                    current,
                    backlog.actor,
                    task.id,
                    expected=None,
                    assigned=f"{backlog.principal}@here:{marker}",
                )
                await asyncio.sleep(0.01)
                return saved.assigned

        results = await asyncio.gather(
            claim(store, "one"), claim(observer, "two"), return_exceptions=True
        )
        assert sum(isinstance(result, AssignmentConflict) for result in results) == 1
        saved = await server.read_task(other, store.actor, task.id)
        assert await server.count_assigned(other, store.actor, f"{store.principal}@here:") == 1
        assert [
            item.id
            for item in await server.assigned_tasks(other, store.actor, f"{store.principal}@here:")
        ] == [task.id]
        async with store.transaction:
            await server.claim_task(
                connection, store.actor, task.id, expected=saved.assigned, assigned=None
            )
        assert (await server.read_task(other, store.actor, task.id)).assigned is None
    finally:
        await observer.close()


async def test_links_cycles_and_board(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    async with store.transaction:
        first = await server.add_task(connection, store.actor, project_id=project.id, title="First")
        second = await server.add_task(
            connection, store.actor, project_id=project.id, title="Second"
        )
        assert await server.link_task(
            connection, store.actor, first.id, Relation.DEPENDS_ON, second.id
        )
    links = await server.task_links(connection, store.actor, first.id)
    assert len(links) == 1
    with pytest.raises(ValueError, match="cycle"):
        async with store.transaction:
            await server.link_task(
                connection, store.actor, second.id, Relation.DEPENDS_ON, first.id
            )
    counts, ready, _ = await server.board(connection, store.actor, project.id)
    assert counts["blocked"] == 1 and ready.count == 1
    async with store.transaction:
        assert await server.unlink_task(
            connection, store.actor, first.id, Relation.DEPENDS_ON, second.id
        )


async def test_protocol_sessions_events_expiration_and_cas(store: Backlog) -> None:
    storage = ProtocolStorage(store)
    sessions, hub = ProtocolSessions(storage), ProtocolHub(storage)
    assert await sessions.create("live", {"value": 1}, ttl_seconds=3600)
    assert not await sessions.create("live", {"value": 2}, ttl_seconds=3600)
    assert await sessions.save("live", {"value": 3}, expected_version=1, ttl_seconds=3600)
    assert not await sessions.save("live", {}, expected_version=1, ttl_seconds=3600)
    assert (await sessions.get("live")).data == {"value": 3}
    assert await sessions.touch("live", ttl_seconds=3600)
    assert await sessions.create("expired", {}, ttl_seconds=-1)
    assert await sessions.get("expired") is None
    assert await sessions.create("expired", {}, ttl_seconds=3600)
    first = await hub.publish("topic", {"value": 1})
    second = await hub.publish("topic", {"value": 2})
    assert await hub.position("topic") == second
    assert [event.id for event in await hub.after("topic", first)] == [second]
    assert await hub.after("different", "0") == []
    await sessions.touch("live", ttl_seconds=-1)
    await storage.sweep()
    assert await sessions.get("live") is None
    await sessions.delete("expired")
    assert await sessions.get("expired") is None
    await hub.delete("topic")
    assert await hub.after("topic", "0") == []
    await storage.close()


async def test_cache_revision_observes_external_commits(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    before = await embeddings.data_version(connection)
    observer = Backlog(store.database.path, principal=store.principal)
    try:
        other = await observer.open()
        async with observer.transaction:
            await server.add_task(other, store.actor, project_id=project.id, title="External write")
        assert await embeddings.data_version(connection) != before
    finally:
        await observer.close()


async def test_postgres_migration_checksums_and_rollback(store: Backlog, tmp_path: Path) -> None:
    if not store.database.postgres:
        pytest.skip("PostgreSQL migration contract")
    connection = await store.open()
    for path in POSTGRES_MIGRATIONS.glob("*.sql"):
        copyfile(path, tmp_path / path.name)
    failing = tmp_path / "0002-failure.sql"
    failing.write_text("CREATE TABLE rolled_back(id INTEGER); INSERT INTO missing VALUES (1);")
    with pytest.raises(UndefinedTable):
        await migrate(connection, tmp_path, transaction=store.transaction)
    cursor = await connection.execute("SELECT to_regclass('rolled_back')")
    assert (await cursor.fetchone())[0] is None
    failing.unlink()
    initial = tmp_path / "0001-initial.sql"
    initial.write_text(initial.read_text() + "\n-- changed\n")
    with pytest.raises(ValueError, match="SHA-256 changed"):
        await migrate(connection, tmp_path, transaction=store.transaction)


async def test_concurrent_startup_applies_schema_once(store: Backlog) -> None:
    others = [Backlog(store.database.path, principal=store.principal) for _ in range(3)]
    try:
        connections = await asyncio.gather(store.open(), *(other.open() for other in others))
        for connection in connections:
            cursor = await connection.execute("SELECT filename FROM migrations")
            filenames = [row[0] for row in await cursor.fetchall()]
            assert len(filenames) == (1 if store.database.postgres else 4)
    finally:
        await asyncio.gather(*(other.close() for other in others))


async def test_cancelled_transaction_rolls_back_and_unlocks(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    started = asyncio.Event()

    async def writer() -> None:
        async with store.transaction:
            await server.add_task(connection, store.actor, project_id=project.id, title="Cancelled")
            started.set()
            await asyncio.Event().wait()

    pending = asyncio.create_task(writer())
    await asyncio.wait_for(started.wait(), 5)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    async with asyncio.timeout(5), store.transaction:
        await server.add_task(connection, store.actor, project_id=project.id, title="Survivor")
    assert [task.title for task in await server.read_tasks(connection, store.actor)] == ["Survivor"]


async def test_cancelled_writer_waiting_for_other_connection(store: Backlog) -> None:
    await store.open()
    observer = Backlog(store.database.path, principal=store.principal)
    try:
        await observer.open()
        async with store.transaction:
            pending = asyncio.create_task(observer.transaction.__aenter__())
            await asyncio.sleep(0.05)
            assert not pending.done()
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
        async with asyncio.timeout(5), observer.transaction:
            pass
        assert not observer.transaction.lock.locked()
    finally:
        await observer.close()


async def test_protocol_writes_survive_application_rollback(store: Backlog) -> None:
    storage = ProtocolStorage(store)
    sessions, hub = ProtocolSessions(storage), ProtocolHub(storage)
    await storage.open()
    pending = []
    try:
        with pytest.raises(ValueError, match="rollback"):
            async with store.transaction:
                pending = [
                    asyncio.create_task(sessions.create("session", {}, ttl_seconds=3600)),
                    asyncio.create_task(hub.publish("topic", {"saved": True})),
                    asyncio.create_task(storage.sweep()),
                ]
                await asyncio.sleep(0.02)
                assert all(not task.done() for task in pending)
                raise ValueError("rollback")
        await asyncio.wait_for(asyncio.gather(*pending), 5)
        assert await sessions.get("session") is not None
        assert len(await hub.after("topic", "0")) == 1
    finally:
        for task in pending:
            if not task.done():
                task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await storage.close()


async def test_http_task_round_trip_and_persistent_events(store: Backlog) -> None:
    project, _ = await store.current()

    async with (
        TestServer(application(store, console=False)) as http,
        Client(
            str(http.make_url("/mcp").with_query(computer="here", project=project.full_name)),
            pick("2025-06-18"),
        ) as client,
    ):
        await client.initialize()
        created = await client.call_tool("task_add", {"title": "HTTP task"})
        assert not created.is_error, created
        listed = await client.call_tool("task_list", {})
        assert not listed.is_error and "HTTP task" in str(listed)
        assert await http.app[STORAGE].open() is store.database.connection
        cursor = await store.database.connection.execute("SELECT COUNT(*) FROM mcp_events")
        assert (await cursor.fetchone())[0] > 0
    assert store.database.connection is None


@pytest.mark.parametrize("source", ["flag", "env", "connection-file"])
async def test_cli_uses_selected_database(
    store: Backlog, source: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if source == "connection-file" and not store.database.postgres:
        pytest.skip("PostgreSQL connection file contract")
    monkeypatch.setattr(cli.paths, "config_files", list)
    monkeypatch.setattr(
        cli.Command,
        "registration",
        lambda self, computer, root, projects: cli.Registration(name="CLI"),
    )
    arguments = ["--default-user", "local", "--root", str(store.cwd), "task", "add", "CLI task"]
    if source == "connection-file":
        connection_file = store.cwd / "database-url"
        connection_file.write_text(str(store.database.path) + "\n", encoding="utf-8")
        connection_file.chmod(0o600)
        config = store.cwd / "config.toml"
        config.write_text(f'db_connection_string_file = "{connection_file}"\n', encoding="utf-8")
        arguments = ["--config", str(config), *arguments]
    elif source == "env":
        monkeypatch.setenv("BACKLOG_MCP_DATABASE", str(store.database.path))
    else:
        arguments = ["--database", str(store.database.path), *arguments]
    try:
        assert await asyncio.to_thread(cli.main, arguments) == 0
        connection = await store.open()
        assert [task.title for task in await server.read_tasks(connection, store.actor)] == [
            "CLI task"
        ]
    finally:
        if source == "connection-file":
            connection_file.unlink(missing_ok=True)


async def test_postgres_rejects_unrelated_schema(store: Backlog) -> None:
    if not store.database.postgres:
        pytest.skip("PostgreSQL schema identity contract")
    async with await AsyncConnection.connect(
        str(store.database.path), autocommit=True
    ) as connection:
        await connection.execute("CREATE TABLE unrelated(id INTEGER)")
        await connection.execute("INSERT INTO unrelated VALUES (42)")
        with pytest.raises(ValueError, match="Unsupported database schema"):
            await store.open()
        assert store.database.connection is None
        cursor = await connection.execute("SELECT id FROM unrelated")
        assert await cursor.fetchone() == (42,)


@pytest.mark.parametrize(
    "query",
    ['"unterminated', '"login" OR', '("login"', '"login")', 'title:"login"', 'NEAR("login")'],
)
async def test_invalid_or_sqlite_only_search_reports_error(store: Backlog, query: str) -> None:
    if not store.database.postgres:
        pytest.skip("PostgreSQL search validation contract")
    await store.current()
    connection = await store.open()
    with pytest.raises(ValueError, match="PostgreSQL text search"):
        await server.search_tasks(connection, store.actor, query, raw=True)
    assert await server.count_tasks(connection, store.actor) == 0


async def test_semantic_index_refreshes_after_external_write(
    store: Backlog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        embeddings.encoder,
        "encode",
        lambda texts: np.ones((len(texts), embeddings.DIMENSIONS), dtype=np.float32),
    )
    project, _ = await store.current()
    connection = await store.open()
    async with store.transaction:
        first = await server.add_task(connection, store.actor, project_id=project.id, title="First")
        await server.add_comment(connection, store.actor, first.id, "Comment")
        await server.add_note(connection, store.actor, project_id=project.id, title="Rule")
    arguments = embeddings.Search(query=["meaning"], all_computers=True, min_score=-1)
    result = await embeddings.search(arguments, store, connection, store.transaction)
    assert [task.id for task in result.tasks] == [first.id]
    assert len(result.comments) == len(result.memory) == len(result.projects) == 1
    observer = Backlog(store.database.path, principal=store.principal)
    try:
        other = await observer.open()
        async with observer.transaction:
            second = await server.add_task(
                other, store.actor, project_id=project.id, title="External"
            )
        await embeddings.indexers[store.database].refresh()
        result = await embeddings.search(arguments, store, connection, store.transaction)
        assert {task.id for task in result.tasks} == {first.id, second.id}
    finally:
        await observer.close()


async def test_phrase_does_not_cross_field_boundaries(store: Backlog) -> None:
    project, _ = await store.current()
    connection = await store.open()
    async with store.transaction:
        task = await server.add_task(
            connection, store.actor, project_id=project.id, title="login", body="token"
        )
    assert await server.search_tasks(connection, store.actor, '"login token"', raw=True) == []
    assert [
        item.id
        for item in await server.search_tasks(connection, store.actor, '"login" "token"', raw=True)
    ] == [task.id]
