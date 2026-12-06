"""A person removes their own binding of a project on their own computer."""

from pathlib import Path
from typing import Any

from aiohttp.test_utils import TestServer
from helpers import mutate
from test_events import call
from test_tenants import account

from backlog_mcp import backlog as scope
from backlog_mcp import httpd
from backlog_mcp.backlog import Backlog


async def refused(client: Any, tool: str, **arguments: Any) -> str:
    result = await client.call_tool(tool, arguments)
    assert result.is_error, result
    return str(result.content[0].text)


def roots(project: dict[str, Any]) -> list[str]:
    return sorted(project["roots"])


async def test_unbind_removes_only_the_own_binding_on_this_computer(
    backlog: Backlog, tmp_path: Path
) -> None:
    mine, theirs = tmp_path / "shared", tmp_path / "shared-bob"
    mine.mkdir()
    theirs.mkdir()
    app = httpd.application(backlog, basic=["alice:password", "bob:password"])
    async with (
        TestServer(app) as server,
        account(server, "alice") as alice,
        account(server, "bob") as bob,
    ):
        project = await call(alice, "project_save", root="", name="Shared")
        name = project["full_name"]
        await call(alice, "project_save", project=name, root=str(mine))
        await call(alice, "project_share", project=name, principal="bob", role="editor")
        await call(bob, "project_save", project=name, root=str(theirs))
        # The binding of alice on another computer.
        view = backlog.view(principal="alice", computer="laptop")
        await mutate(
            scope.add_root(
                await view.open(), view.actor, project["id"], computer="laptop", root="/w"
            ),
            view.transaction,
        )
        # A binding that does not exist, one of bob, one on another computer: clean errors.
        assert "no binding" in await refused(alice, "project_unbind", project=name, root="/nope")
        assert "no binding" in await refused(
            alice, "project_unbind", project=name, root=str(theirs)
        )
        assert "no binding" in await refused(alice, "project_unbind", project=name, root="/w")
        # The own binding goes; the project and the other bindings stay.
        left = await call(alice, "project_unbind", project=name, root=str(mine))
        assert left["id"] == project["id"]
        members = await call(alice, "project_members", project=name)
        assert sorted(members["roots"]) == [
            "alice@here:",
            "alice@laptop:/w",
            f"bob@here:{theirs}",
        ]
        # The empty binding, then nothing of alice on this computer: the project stays.
        await call(alice, "project_unbind", project=name, root="")
        listed = await call(alice, "project_list", all_computers=True)
        assert [item["full_name"] for item in listed["items"]] == [name]
        assert "no binding" in await refused(alice, "project_unbind", project=name, root="")
