"""Project access through groups: a person in a group reaches the projects of the group."""

from pathlib import Path

import pytest
from aiohttp import encode_basic_auth
from aiohttp.test_utils import TestClient, TestServer
from helpers import mutate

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
    found = await embeddings.search(query, bob, await bob.open(), bob.transaction)
    assert [item.id for item in found.tasks] == [task.id]
    await mutate(
        scope.remove_group_member(connection, alice.actor, group, bob.principal),
        alice.transaction,
    )
    embeddings.invalidate(bob)
    found = await embeddings.search(query, bob, await bob.open(), bob.transaction)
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
