"""Code Mode: one `code_mode` call runs a Python program that combines backlog operations."""

import json
from collections.abc import Mapping
from typing import Any

import pytest
from aiohttp.test_utils import TestServer
from aiohttp_tiny_mcp import elicit_accept
from aiohttp_tiny_mcp.client.base import BaseClient
from aiohttp_tiny_mcp.protocol.models import CallToolResult, TextContent
from test_events import call
from test_tenants import account

from backlog_mcp import httpd
from backlog_mcp.backlog import Backlog
from backlog_mcp.server import (
    CODE_MODE_MAX_CALLS,
    CODE_MODE_TIMEOUT,
    code_mode,
    limit_code_mode,
    registry,
)

GUIDE = "code-mode://guide"

COMBINE = """
import asyncio
import tools

await tools.project_save(root=".")
first, second = await asyncio.gather(
    tools.task_add(title="First"), tools.task_add(title="Second", status="done")
)
stats = await tools.stats()
{"titles": [first["title"], second["title"]], "open": stats["open"], "total": stats["total"]}
"""

READ_GUIDE = """
import resources

guide = await resources.read("backlog://guide/workflow")
{"text": guide["contents"][0]["text"]}
"""

PEEK = """
import tools

try:
    found = await tools.task_get(task=TASK)
    outcome = {"title": found["title"]}
except ToolError as error:
    outcome = {"refused": str(error)}
listed = await tools.task_list(all_computers=True)
search = await tools.search(query=["Confidential"], all_computers=True)
{"outcome": outcome, "listed": await listed.next(), "found": await search.next()}
"""

DELETE_PROJECT = """
import tools

try:
    outcome = {"deleted": await tools.project_delete(project=PROJECT)}
except ToolError as error:
    outcome = {"refused": str(error)}
outcome
"""


async def run(client: BaseClient, code: str) -> Any:
    """Run a program and give its JSON result. Older revisions carry the result as text."""
    result = await client.call_tool("code_mode", {"code": code})
    assert isinstance(result, CallToolResult) and not result.is_error, result
    if result.structured_content is not None:
        return result.structured_content
    assert isinstance(result.content[0], TextContent)
    return json.loads(result.content[0].text)


async def test_a_program_combines_tools(client: BaseClient) -> None:
    assert "code_mode" in {tool.name for tool in await client.list_tools()}
    assert await run(client, COMBINE) == {"titles": ["First", "Second"], "open": 1, "total": 2}
    # The writes of the program persist for direct calls.
    assert (await call(client, "stats"))["total"] == 2


async def test_a_program_makes_more_calls_than_the_library_default(client: BaseClient) -> None:
    """The library stops a program after 1024 calls; the default of this server is higher."""
    program = "import tools\nseen = [await tools.whoami() for _ in range(1100)]\nlen(seen)"
    assert await run(client, program) == 1100
    budget = await run(client, "import sandbox\nsandbox.budget()")
    assert (budget["max_calls"], budget["timeout"]) == (CODE_MODE_MAX_CALLS, CODE_MODE_TIMEOUT)


async def test_the_limits_can_be_set(client: BaseClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert registry.code_mode is not None
    monkeypatch.setattr(code_mode, "limits", code_mode.limits)
    monkeypatch.setattr(registry.code_mode, "timeout", registry.code_mode.timeout)
    limit_code_mode(timeout=5, max_calls=3)
    assert registry.code_mode.timeout == 5.0
    budget = await run(client, "import sandbox\nsandbox.budget()")
    assert (budget["max_calls"], budget["timeout"]) == (3, 5.0)
    program = "import tools\nseen = [await tools.whoami() for _ in range(4)]\nlen(seen)"
    result = await client.call_tool("code_mode", {"code": program})
    assert isinstance(result, CallToolResult) and result.is_error
    for timeout, calls in ((0, 3), (5, 0), (float("inf"), 3)):
        with pytest.raises(ValueError):
            limit_code_mode(timeout=timeout, max_calls=calls)
    assert code_mode.limits.max_calls == 3


async def test_a_program_reads_resources(client: BaseClient) -> None:
    assert GUIDE in {str(resource.uri) for resource in await client.list_resources()}
    result = await run(client, READ_GUIDE)
    assert "project_board" in result["text"]


FETCH_ALL = """
import tools

for number in range(7):
    await tools.task_add(title="Paged " + str(number))
cursor = await tools.task_list(limit=3)
first = await cursor.next()
rest = await cursor.fetch_all()
{"first": [task["title"] for task in first], "rest": [task["title"] for task in rest]}
"""


async def test_a_program_reads_the_remaining_pages_as_one_list(client: BaseClient) -> None:
    result = await run(client, FETCH_ALL)
    assert result["first"] == [f"Paged {number}" for number in range(3)]
    assert result["rest"] == [f"Paged {number}" for number in range(3, 7)]


async def test_a_program_cannot_call_itself(client: BaseClient) -> None:
    names = await run(client, "import sandbox\nsandbox.tools()")
    assert "task_add" in names and "code_mode" not in names


async def test_a_failed_program_is_a_tool_error(client: BaseClient) -> None:
    result = await client.call_tool("code_mode", {"code": "import tools\nawait tools.missing()"})
    assert isinstance(result, CallToolResult) and result.is_error


@pytest.mark.parametrize("adapter", ["2025-06-18", "2026-07-28"])
async def test_a_program_runs_with_the_identity_of_its_caller(
    backlog: Backlog, adapter: str
) -> None:
    app = httpd.application(backlog, basic=["alice:password", "bob:password"])
    async with TestServer(app) as server, account(server, "alice", adapter=adapter) as alice:
        private = await call(alice, "project_save", root="", name="Alice private")
        task = await call(alice, "task_add", project=private["slug"], title="ConfidentialTask")
        program = PEEK.replace("TASK", str(task["id"]))
        assert (await run(alice, program))["outcome"] == {"title": "ConfidentialTask"}
        async with account(server, "bob", adapter=adapter) as bob:
            seen = await run(bob, program)
        assert "refused" in seen["outcome"]
        assert seen["listed"] == [] and seen["found"] == []


@pytest.mark.parametrize("adapter", ["2025-06-18", "2025-11-25", "2026-07-28"])
@pytest.mark.parametrize("answer", [True, False])
async def test_a_program_asks_the_user_to_confirm(
    backlog: Backlog, adapter: str, answer: bool
) -> None:
    """The question of a tool reaches the user; the answer resumes the program."""

    async def reply(request: Any) -> Mapping[str, Any]:
        return elicit_accept({"ok": answer})

    app = httpd.application(backlog, basic=["alice:password"])
    async with (
        TestServer(app) as server,
        account(server, "alice", adapter=adapter, on_ask=reply) as alice,
    ):
        project = await call(alice, "project_save", root="", name="Doomed")
        await call(alice, "task_add", project=project["slug"], title="Task")
        outcome = await run(alice, DELETE_PROJECT.replace("PROJECT", repr(project["slug"])))
        assert outcome["deleted"]["deleted"] is answer, outcome
        remaining = (await call(alice, "project_list", all_computers=True))["count"]
        assert remaining == (0 if answer else 1)


async def test_a_program_fails_when_the_client_cannot_ask(backlog: Backlog) -> None:
    """A client without elicitation gets the refusal of the tool; the data stays."""
    app = httpd.application(backlog, basic=["alice:password"])
    async with TestServer(app) as server, account(server, "alice", adapter="2025-06-18") as alice:
        project = await call(alice, "project_save", root="", name="Keep me")
        outcome = await run(alice, DELETE_PROJECT.replace("PROJECT", repr(project["slug"])))
        assert "cannot ask" in outcome["refused"], outcome
        assert (await call(alice, "project_list", all_computers=True))["count"] == 1


async def test_another_node_resumes_a_stopped_program(backlog: Backlog) -> None:
    """The stopped program waits in the database, so a second server can take the answer."""
    code = DELETE_PROJECT.replace("PROJECT", "'doomed'")
    first = httpd.application(backlog, basic=["alice:password"])
    second = httpd.application(backlog, basic=["alice:password"])
    async with TestServer(first) as one, TestServer(second) as two:
        async with account(one, "alice") as alice:
            project = await call(alice, "project_save", root="", name="Doomed")
            assert project["slug"] == "doomed"
            asked = await alice.call_tool("code_mode", {"code": code})
        assert isinstance(asked, dict) and asked["resultType"] == "input_required", asked
        answers = {key: elicit_accept({"ok": True}) for key in asked["inputRequests"]}
        async with account(two, "alice") as alice:
            result = await alice.call_tool(
                "code_mode",
                {"code": code},
                input_responses=answers,
                request_state=asked["requestState"],
            )
            assert isinstance(result, CallToolResult) and not result.is_error, result
            assert result.structured_content["deleted"]["deleted"] is True
            assert (await call(alice, "project_list", all_computers=True))["count"] == 0
