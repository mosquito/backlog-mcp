"""Code Mode: one `code_mode` call runs a Python program that combines backlog operations."""

import json
from typing import Any

import pytest
from aiohttp.test_utils import TestServer
from aiohttp_tiny_mcp.client.base import BaseClient
from aiohttp_tiny_mcp.protocol.models import CallToolResult, TextContent
from test_events import call
from test_tenants import account

from backlog_mcp import httpd
from backlog_mcp.backlog import Backlog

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
    found = await tools.task_get(id=TASK)
    outcome = {"title": found["title"]}
except ToolError as error:
    outcome = {"refused": str(error)}
listed = await tools.task_list(all_computers=True)
search = await tools.search(query=["Confidential"], all_computers=True)
{"outcome": outcome, "listed": listed["items"], "found": search["tasks"]}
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


async def test_a_program_reads_resources(client: BaseClient) -> None:
    assert GUIDE in {str(resource.uri) for resource in await client.list_resources()}
    result = await run(client, READ_GUIDE)
    assert "project_board" in result["text"]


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


@pytest.mark.parametrize("adapter", ["2025-06-18", "2026-07-28"])
async def test_a_program_cannot_confirm_a_destructive_operation(
    backlog: Backlog, adapter: str
) -> None:
    """A tool that asks the user to confirm is refused in a program; the data stays."""
    app = httpd.application(backlog, basic=["alice:password"])
    async with TestServer(app) as server, account(server, "alice", adapter=adapter) as alice:
        project = await call(alice, "project_save", root="", name="Keep me")
        await call(alice, "task_add", project=project["slug"], title="Kept")
        outcome = await run(alice, DELETE_PROJECT.replace("PROJECT", repr(project["slug"])))
        assert "refused" in outcome, outcome
        assert (await call(alice, "project_list", all_computers=True))["count"] == 1
