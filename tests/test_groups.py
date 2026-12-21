"""Project access through groups: a person in a group reaches the projects of the group."""

from pathlib import Path
from typing import Any

import pytest
from aiohttp import encode_basic_auth
from aiohttp.test_utils import TestClient, TestServer
from helpers import mutate
from searching import search
from test_events import call
from test_tenants import account, yes

from backlog_mcp import backlog as scope
from backlog_mcp import embeddings, httpd
from backlog_mcp import server as operations
from backlog_mcp.auth import user_identity
from backlog_mcp.backlog import Backlog
from backlog_mcp.db import connect
from backlog_mcp.models import Relation


async def people(backlog: Backlog) -> tuple[Backlog, Backlog, Backlog]:
    """alice, bob and carol, all signed in once."""
    views = []
    for user in ("alice", "bob", "carol"):
        await mutate(
            scope.register(await backlog.open(), backlog.actor, user_identity(user), user),
            backlog.transaction,
        )
        views.append(backlog.view(principal=user_identity(user), computer="here"))
    return views[0], views[1], views[2]


async def team_project(alice: Backlog, bob: Backlog) -> tuple[int, str]:
    """alice's project shared with the group `team` as editor; bob is a reader of the group."""
    connection = await alice.open()
    group = await mutate(scope.create_group(connection, alice.actor, "team"), alice.transaction)
    await mutate(
        scope.save_group_member(connection, alice.actor, group, bob.principal, "reader"),
        alice.transaction,
    )
    project = await mutate(
        scope.add_project(
            connection, alice.actor, slug="shared", name="Shared", root="", computer="here"
        ),
        alice.transaction,
    )
    await mutate(
        scope.share(connection, alice.actor, project.id, group, "editor"), alice.transaction
    )
    return project.id, group


async def test_a_group_member_reaches_the_projects_of_the_group(backlog: Backlog) -> None:
    alice, bob, carol = await people(backlog)
    project_id, group = await team_project(alice, bob)
    connection = await alice.open()
    other = await mutate(
        scope.add_project(
            connection, alice.actor, slug="private", name="Private", root="", computer="here"
        ),
        alice.transaction,
    )
    task = await mutate(
        operations.add_task(connection, alice.actor, project_id=project_id, title="needle"),
        alice.transaction,
    )
    second = await mutate(
        operations.add_task(connection, alice.actor, project_id=project_id, title="second"),
        alice.transaction,
    )
    await mutate(
        operations.link_task(connection, alice.actor, task.id, Relation.DEPENDS_ON, second.id),
        alice.transaction,
    )
    note = await mutate(
        operations.add_note(
            connection, alice.actor, project_id=project_id, title="needle", shared=True
        ),
        alice.transaction,
    )
    comment = await mutate(
        operations.add_comment(connection, alice.actor, task.id, "needle in a comment"),
        alice.transaction,
    )
    hidden = await mutate(
        operations.add_task(connection, alice.actor, project_id=other.id, title="needle"),
        alice.transaction,
    )
    here = await bob.open()
    # Listing, direct ids and counts.
    assert [p.id for p in await scope.read_projects(here, bob.actor)] == [project_id]
    assert await scope.read_project(here, bob.actor, project_id) is not None
    assert (await operations.read_task(here, bob.actor, task.id)) is not None
    assert await operations.read_task(here, bob.actor, hidden.id) is None
    assert await operations.read_note(here, bob.actor, note.id) is not None
    assert await operations.read_comment(here, bob.actor, comment.id) is not None
    assert await operations.count_tasks(here, bob.actor) == 2
    # Text search and links.
    found = await operations.search_tasks(here, bob.actor, '"needle"', raw=True)
    assert [item.id for item in found] == [task.id]
    links = await operations.task_links(here, bob.actor, task.id)
    assert [link.task for link in links] == [second.id]
    # Board, with the dependency visible through the group.
    counts, ready, _ = await operations.board(here, bob.actor, project_id)
    assert counts["total"] == 2 and [item.id for item in ready.items] == [second.id]
    # The role is the role of the group in the project: editor.
    assert await scope.require(here, bob.actor, project_id, role="editor") == "editor"
    await mutate(
        operations.add_task(here, bob.actor, project_id=project_id, title="from bob"),
        bob.transaction,
    )
    # Notifications go to people, not to the group.
    recipients = await operations.notification_recipients(here, bob.actor, project_id)
    assert set(recipients) == {alice.principal, bob.principal}
    assert group not in recipients
    # carol is outside the group.
    assert await scope.read_projects(await carol.open(), carol.actor) == []


async def test_the_highest_role_wins_and_removal_ends_access(backlog: Backlog) -> None:
    alice, bob, carol = await people(backlog)
    project_id, group = await team_project(alice, bob)
    connection = await alice.open()
    # A direct reader share and an editor group share: editor wins.
    await mutate(
        scope.share(connection, alice.actor, project_id, bob.principal, "reader"),
        alice.transaction,
    )
    assert await scope.require(connection, bob.actor, project_id) == "editor"
    # Out of the group, the direct share stays.
    assert await mutate(
        scope.remove_group_member(connection, alice.actor, group, bob.principal),
        alice.transaction,
    )
    assert await scope.require(connection, bob.actor, project_id) == "reader"
    # carol reaches the project only through the group; out of it, she loses it.
    await mutate(
        scope.save_group_member(connection, alice.actor, group, carol.principal, "reader"),
        alice.transaction,
    )
    assert await scope.read_project(connection, carol.actor, project_id) is not None
    await mutate(
        scope.remove_group_member(connection, alice.actor, group, carol.principal),
        alice.transaction,
    )
    assert await scope.read_project(connection, carol.actor, project_id) is None
    with pytest.raises(LookupError):
        await scope.require(connection, carol.actor, project_id)


async def test_vector_search_follows_group_membership(backlog: Backlog) -> None:
    alice, bob, _ = await people(backlog)
    project_id, group = await team_project(alice, bob)
    connection = await alice.open()
    task = await mutate(
        operations.add_task(
            connection, alice.actor, project_id=project_id, title="Rotate the signing keys"
        ),
        alice.transaction,
    )
    query = embeddings.Search(query=["rotate the signing keys"], all_computers=True)
    found = await search(query, bob, await bob.open(), bob.transaction)
    assert [item.id for item in found.tasks] == [task.id]
    await mutate(
        scope.remove_group_member(connection, alice.actor, group, bob.principal),
        alice.transaction,
    )
    embeddings.invalidate(bob)
    found = await search(query, bob, await bob.open(), bob.transaction)
    assert found.tasks == []


async def test_a_group_name_cannot_sign_in(backlog: Backlog, db_setting: str) -> None:
    alice, _, _ = await people(backlog)
    connection = await alice.open()
    group = await mutate(scope.create_group(connection, alice.actor, "team"), alice.transaction)
    with pytest.raises(PermissionError, match="group"):
        await mutate(scope.register(connection, alice.actor, group, "Team"), alice.transaction)
    second = connect(db_setting)
    try:
        with pytest.raises(PermissionError, match="group"):
            await second.open(group)
    finally:
        await second.close()


async def test_a_basic_user_with_a_group_name_gets_401(backlog: Backlog) -> None:
    alice, _, _ = await people(backlog)
    await mutate(scope.create_group(await alice.open(), alice.actor, "team"), alice.transaction)
    app = httpd.application(backlog, basic=["team:password"])
    async with TestClient(TestServer(app)) as client:
        response = await client.get(
            "/mcp", headers={"Authorization": encode_basic_auth("team", "password")}
        )
        assert response.status == 401


async def test_group_and_user_names_do_not_collide(backlog: Backlog) -> None:
    alice, bob, _ = await people(backlog)
    connection = await alice.open()
    with pytest.raises(ValueError, match="taken"):
        await mutate(scope.create_group(connection, alice.actor, "bob"), alice.transaction)
    group = await mutate(scope.create_group(connection, alice.actor, "team"), alice.transaction)
    with pytest.raises(ValueError, match="taken"):
        await mutate(scope.create_group(connection, bob.actor, "team"), bob.transaction)
    # Only owners change a group, and a group keeps one owner.
    with pytest.raises(LookupError):
        await scope.save_group_member(connection, bob.actor, group, bob.principal, "owner")
    with pytest.raises(ValueError, match="one owner"):
        await scope.remove_group_member(connection, alice.actor, group, alice.principal)


def test_groups_are_in_the_dump() -> None:
    from backlog_mcp.db import backup

    assert backup.TABLES.index("group_members") > backup.TABLES.index("principals")
    assert Path(backup.__file__).exists()


async def refused(client: Any, tool: str, **arguments: Any) -> str:
    """Call a tool that must fail; return the error text."""
    result = await client.call_tool(tool, arguments)
    assert result.is_error, result
    return str(result.content[0].text)


async def test_groups_over_mcp(backlog: Backlog) -> None:
    app = httpd.application(backlog, basic=["alice:password", "bob:password", "carol:password"])
    async with (
        TestServer(app) as server,
        account(server, "alice", on_ask=yes) as alice,
        account(server, "bob", on_ask=yes) as bob,
        account(server, "carol", on_ask=yes) as carol,
    ):
        created = await call(alice, "group_create", name="team")
        assert [(g["name"], g["role"]) for g in created["items"]] == [("team", "owner")]
        await call(alice, "group_member_save", group="team", principal="bob", role="editor")
        project = (await call(alice, "project_save", root="", name="Shared"))["full_name"]
        members = await call(alice, "project_share", project=project, principal="team")
        assert members["groups"] == [{"name": "team", "role": "reader"}]
        assert all(item["kind"] == "user" for item in members["items"])
        # bob reaches the project through the group, as a reader.
        listed = await call(bob, "project_list", all_computers=True)
        assert [item["full_name"] for item in listed["items"]] == [project]
        assert "editor" in await refused(bob, "task_add", project=project, title="No")
        # bob lists his groups with their members; carol has none.
        groups = (await call(bob, "group_list"))["items"]
        assert [(g["name"], g["role"]) for g in groups] == [("team", "editor")]
        assert {m["principal"] for m in groups[0]["members"]} == {"alice", "bob"}
        assert (await call(carol, "group_list"))["items"] == []
        # Only group owners change the group; only the project owner unshares.
        assert "owner" in await refused(bob, "group_member_save", group="team", principal="carol")
        assert "no group" in await refused(
            carol, "group_member_remove", group="team", principal="bob"
        )
        assert "owner" in await refused(bob, "project_unshare", project=project, principal="team")
        await call(alice, "project_unshare", project=project, principal="team")
        assert (await call(bob, "project_list", all_computers=True))["items"] == []
        # A member can leave; the last owner cannot.
        await call(bob, "group_member_remove", group="team", principal="bob")
        assert (await call(bob, "group_list"))["items"] == []
        assert "one owner" in await refused(
            alice, "group_member_remove", group="team", principal="alice"
        )
        assert "taken" in await refused(carol, "group_create", name="alice")


async def test_group_owned_projects_over_mcp(backlog: Backlog) -> None:
    app = httpd.application(backlog, basic=["alice:password", "bob:password", "carol:password"])
    async with (
        TestServer(app) as server,
        account(server, "alice", on_ask=yes) as alice,
        account(server, "bob", on_ask=yes) as bob,
        account(server, "carol", on_ask=yes) as carol,
    ):
        await call(alice, "group_create", name="team")
        await call(alice, "group_member_save", group="team", principal="bob", role="editor")
        await call(alice, "group_member_save", group="team", principal="carol", role="reader")
        # Only a group owner creates a project in the group.
        assert "owner" in await refused(bob, "project_save", root="", name="Nope", owner="team")
        created = await call(alice, "project_save", root="", name="Board", owner="team")
        assert created["full_name"] == "team/board"
        # Group roles apply: bob edits, carol reads.
        await call(bob, "task_add", project="team/board", title="From bob")
        assert "editor" in await refused(carol, "task_add", project="team/board", title="No")
        # Move an existing project with history into the group.
        mine = await call(alice, "project_save", root="", name="Mine")
        task = await call(alice, "task_add", project=mine["full_name"], title="Keep me")
        await call(alice, "task_comment_add", task=task["id"], body="A comment")
        note = await call(
            alice, "memory_save", project=mine["full_name"], title="Kept", body="x", shared=True
        )
        # bob does not see the private project, so he cannot move it.
        assert "no project" in await refused(
            bob, "project_save", project=mine["full_name"], owner="team"
        )
        moved = await call(alice, "project_save", project=mine["full_name"], owner="team")
        assert (moved["id"], moved["full_name"]) == (mine["id"], "team/mine")
        assert (await call(bob, "task_get", task=task["id"]))["project"] == "team/mine"
        assert (await call(bob, "memory_get", memory=note["id"]))["title"] == "Kept"
        assert len((await call(bob, "task_comment_list", task=task["id"]))["items"]) >= 1
        # The old full name disappears.
        assert "alice/mine" in await refused(alice, "project_board", project="alice/mine")
        # alice has no direct owner row now: out of the group, she loses the project.
        members = await call(alice, "project_members", project="team/mine")
        assert members["items"] == []
        # bob owns his project but only edits in the group: the move is refused.
        own = await call(bob, "project_save", root="", name="Bobs")
        assert "owner" in await refused(bob, "project_save", project=own["full_name"], owner="team")
        # A slug that the group already has is refused.
        await call(alice, "project_save", root="", name="Board")
        assert "already has" in await refused(
            alice, "project_save", project="alice/board", owner="team"
        )


async def test_group_deletion_over_mcp(backlog: Backlog) -> None:
    app = httpd.application(backlog, basic=["alice:password", "bob:password"])
    async with (
        TestServer(app) as server,
        account(server, "alice", on_ask=yes) as alice,
        account(server, "bob", on_ask=yes) as bob,
    ):
        await call(alice, "group_create", name="team")
        await call(alice, "group_member_save", group="team", principal="bob", role="owner")
        board = await call(alice, "project_save", root="", name="Board", owner="team")
        other = await call(alice, "project_save", root="", name="Other")
        await call(alice, "project_share", project=other["full_name"], principal="team")
        # Another member blocks the delete, even another owner.
        assert "other member" in await refused(alice, "group_delete", group="team")
        await call(bob, "group_member_remove", group="team", principal="bob")
        # A project of the group blocks the delete; the error names it.
        assert "team/board" in await refused(alice, "group_delete", group="team")
        # Move the project out of the group to alice.
        moved = await call(alice, "project_save", project="team/board", owner="alice")
        assert (moved["id"], moved["full_name"]) == (board["id"], "alice/board")
        members = await call(alice, "project_members", project="alice/board")
        assert [(m["handle"], m["role"]) for m in members["items"]] == [("alice", "owner")]
        # Only an owner deletes; a stranger does not see the group.
        assert "no group" in await refused(bob, "group_delete", group="team")
        left = await call(alice, "group_delete", group="team")
        assert left["items"] == []
        # The share of the deleted group is gone; the name is free again.
        assert (await call(alice, "project_members", project=other["full_name"]))["groups"] == []
        await call(bob, "group_create", name="team")


async def test_group_list_shows_the_projects_of_each_group(backlog: Backlog) -> None:
    app = httpd.application(backlog, basic=["alice:password", "bob:password"])
    async with (
        TestServer(app) as server,
        account(server, "alice", on_ask=yes) as alice,
        account(server, "bob", on_ask=yes) as bob,
    ):
        await call(alice, "group_create", name="team")
        await call(alice, "group_member_save", group="team", principal="bob", role="reader")
        await call(alice, "project_save", root="", name="Board", owner="team")
        shared = await call(alice, "project_save", root="", name="Roadmap")
        await call(
            alice, "project_share", project=shared["full_name"], principal="team", role="editor"
        )
        await call(alice, "project_save", root="", name="Private")
        groups = (await call(bob, "group_list"))["items"]
        assert [(project["full_name"], project["role"]) for project in groups[0]["projects"]] == [
            ("alice/roadmap", "editor"),
            ("team/board", "owner"),
        ]


async def test_a_project_owner_gives_a_project_to_another_user(backlog: Backlog) -> None:
    app = httpd.application(backlog, basic=["alice:password", "bob:password", "carol:password"])
    async with (
        TestServer(app) as server,
        account(server, "alice", on_ask=yes) as alice,
        account(server, "bob", on_ask=yes) as bob,
        account(server, "carol", on_ask=yes) as carol,
    ):
        project = await call(alice, "project_save", root="", name="Handover")
        task = await call(alice, "task_add", project=project["full_name"], title="Keep me")
        await call(alice, "project_share", project=project["full_name"], principal="carol")
        # A reader cannot give the project away; a new project cannot be made for someone else.
        assert "owner" in await refused(
            carol, "project_save", project=project["full_name"], owner="bob"
        )
        assert "new project" in await refused(
            alice, "project_save", root="", name="Gift", owner="bob"
        )
        assert "no user or group" in await refused(
            alice, "project_save", project=project["full_name"], owner="nobody"
        )
        moved = await call(alice, "project_save", project=project["full_name"], owner="bob")
        assert (moved["id"], moved["full_name"]) == (project["id"], "bob/handover")
        # bob owns it and sees the task; alice stays an editor; carol keeps her share.
        assert (await call(bob, "task_get", task=task["id"]))["project"] == "bob/handover"
        members = await call(bob, "project_members", project="bob/handover")
        assert sorted((m["handle"], m["role"]) for m in members["items"]) == [
            ("alice", "editor"),
            ("bob", "owner"),
            ("carol", "reader"),
        ]
        assert moved["role"] == "editor"
        # carol cannot remove alice; alice leaves by herself and loses the project.
        assert "owner" in await refused(
            carol, "project_unshare", project="bob/handover", principal="alice"
        )
        left = await call(alice, "project_unshare", project="bob/handover", principal="alice")
        assert left["items"] == []
        assert (await call(alice, "project_list", all_computers=True))["items"] == []
        # The owner cannot leave.
        assert "cannot be removed" in await refused(
            bob, "project_unshare", project="bob/handover", principal="bob"
        )
        # bob has the slug now: another project of that name cannot come to him.
        again = await call(alice, "project_save", root="", name="Handover")
        assert "already has" in await refused(
            alice, "project_save", project=again["full_name"], owner="bob"
        )


@pytest.mark.parametrize("adapter", ["2025-11-25", "2026-07-28"])
async def test_a_move_and_a_group_delete_ask_the_user(backlog: Backlog, adapter: str) -> None:
    from aiohttp_tiny_mcp import elicit_accept, elicit_decline

    questions: list[str] = []
    answer = {"ok": False}

    async def ask(request: Any) -> Any:
        questions.append(request["params"]["message"])
        return elicit_accept(answer) if answer is not None else elicit_decline()

    app = httpd.application(backlog, basic=["alice:password", "bob:password"])
    async with (
        TestServer(app) as server,
        account(server, "alice", adapter=adapter, on_ask=ask) as alice,
        account(server, "bob", on_ask=yes) as bob,
    ):
        await call(alice, "group_create", name="team")
        project = await call(alice, "project_save", root="", name="Board")
        # A new project in a group and an edit without an owner change do not ask.
        await call(alice, "project_save", root="", name="Fresh", owner="team")
        await call(alice, "project_save", project="alice/board", owner="alice", name="Board 2")
        assert questions == []
        # No: nothing changes, and the result shows the current project.
        kept = await call(alice, "project_save", project="alice/board", owner="team")
        assert kept["full_name"] == "alice/board"
        assert questions == [
            "Move project 'alice/board' from alice to team? Its full name "
            "changes, and the old name stops resolving."
        ]
        await call(alice, "group_create", name="crew")
        kept = await call(alice, "group_delete", group="crew")
        assert [group["name"] for group in kept["items"]] == ["crew", "team"]
        assert questions[-1] == "Delete group 'crew'? This cannot be undone."
        # A move or a delete that the server refuses does not ask.
        await call(bob, "project_save", root="", name="Board")
        asked = len(questions)
        assert "owns projects" in await refused(alice, "group_delete", group="team")
        assert "already has" in await refused(
            alice, "project_save", project="alice/board", owner="bob"
        )
        assert len(questions) == asked
        # Yes: the project moves.
        answer["ok"] = True
        moved = await call(alice, "project_save", project="alice/board", owner="team")
        assert (moved["id"], moved["full_name"]) == (project["id"], "team/board")


async def test_a_client_that_cannot_ask_cannot_move_or_delete_a_group(backlog: Backlog) -> None:
    app = httpd.application(backlog, basic=["alice:password"])
    async with (
        TestServer(app) as server,
        account(server, "alice", adapter="2025-11-25") as alice,
    ):
        await call(alice, "group_create", name="team")
        await call(alice, "project_save", root="", name="Board")
        assert "cannot ask" in await refused(
            alice, "project_save", project="alice/board", owner="team"
        )
        assert "cannot ask" in await refused(alice, "group_delete", group="team")
        assert (await call(alice, "project_board", project="alice/board"))["project"][
            "full_name"
        ] == "alice/board"
        assert [group["name"] for group in (await call(alice, "group_list"))["items"]] == ["team"]
