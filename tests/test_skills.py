"""Text skills through the library Skills extension: methods and resource reads."""

import json
from collections.abc import AsyncIterator
from hashlib import sha256
from typing import Any

import pytest
from aiohttp.test_utils import TestServer
from aiohttp_tiny_mcp import Client
from aiohttp_tiny_mcp.client.base import BaseClient, ClientError
from aiohttp_tiny_mcp.protocol.models import TextResourceContents
from aiohttp_tiny_mcp.testing import connect, pick

from backlog_mcp import skills
from backlog_mcp.backlog import Backlog
from backlog_mcp.httpd import ENDPOINT_PATH, application
from backlog_mcp.server import registry

VERSION = "2026-07-28"
TRIAGE = "skill://triage/SKILL.md"
CONVENTIONS = "skill://triage/references/conventions.md"


@pytest.fixture(params=["stdio", "http"])
async def skill_client(
    backlog: Backlog, request: pytest.FixtureRequest
) -> AsyncIterator[BaseClient]:
    """Both transports use the default adapters and the same registered extension."""
    match request.param:
        case "stdio":
            async with connect(registry, adapter=VERSION) as client:
                yield client
        case "http":
            async with (
                TestServer(application(backlog, console=False)) as server,
                Client(str(server.make_url(ENDPOINT_PATH)), pick(VERSION)) as client,
            ):
                await client.initialize()
                yield client


async def read(client: BaseClient, uri: str) -> TextResourceContents:
    result = await client.read_resource(uri)
    assert len(result.contents) == 1
    block = result.contents[0]
    assert isinstance(block, TextResourceContents)
    return block


def test_body_is_everything_below_the_frontmatter() -> None:
    sample = "---\nname: sample\ndescription: Tests.\n---\n\n# Sample\n"
    assert skills.body(sample) == "# Sample"
    assert skills.body("plain text\n") == "plain text"
    # An unterminated block leaves no instructions to follow.
    assert skills.body("---\nname: broken\n") == ""


def test_bundled_skills_load_with_the_library_loader() -> None:
    loaded = skills.load()
    assert loaded.name == skills.EXTENSION
    for name in ("autopilot", "planning", "triage"):
        text = (skills.ROOT / name / skills.MANIFEST).read_text(encoding="utf-8")
        assert skills.body(text)
        assert not skills.body(text).startswith("---")


async def test_discover_reports_the_skills_extension(skill_client: BaseClient) -> None:
    discovery = await skill_client.initialize()
    assert skills.EXTENSION in discovery["capabilities"]["extensions"]
    assert "resources" in discovery["capabilities"]


async def test_skills_list_names_every_skill_with_its_files(skill_client: BaseClient) -> None:
    result = await skill_client.request_method("skills/list")
    assert [item["frontmatter"]["name"] for item in result["skills"]] == [
        "autopilot",
        "planning",
        "triage",
    ]
    for item in result["skills"]:
        assert item["uri"].startswith(skills.SCHEME)
        assert item["frontmatter"]["description"]
        for file in item["resources"]:
            assert file["digest"].startswith("sha256:")
            assert file["size"] > 0


async def test_skills_get_returns_one_skill(skill_client: BaseClient) -> None:
    result = await skill_client.request_method("skills/get", {"uri": TRIAGE})
    skill = result["skill"]
    assert skill["uri"] == TRIAGE
    assert skill["frontmatter"]["name"] == "triage"
    assert [item["uri"] for item in skill["resources"]] == [TRIAGE, CONVENTIONS]
    listing = await skill_client.request_method("skills/list")
    assert skill in listing["skills"]


@pytest.mark.parametrize(
    ("method", "params", "code", "message"),
    [
        ("skills/get", {"uri": "skill://missing/SKILL.md"}, -32602, "unknown skill"),
        ("skills/get", {"uri": CONVENTIONS}, -32602, "unknown skill"),
        ("skills/list", {"cursor": "unknown"}, -32602, "invalid skill cursor"),
        ("skills/nothing", {}, -32601, "skills/nothing"),
    ],
)
async def test_extension_errors_are_protocol_errors(
    skill_client: BaseClient, method: str, params: dict[str, Any], code: int, message: str
) -> None:
    with pytest.raises(ClientError) as raised:
        await skill_client.request_method(method, params)
    assert raised.value.code == code
    assert message in str(raised.value)


async def test_the_files_of_a_skill_are_plain_resource_reads(client: BaseClient) -> None:
    """Every revision reads the list, the root of a skill and its files at the same URIs."""
    listing = json.loads((await read(client, skills.LIST_URI)).text)
    assert [item["frontmatter"]["name"] for item in listing["skills"]] == [
        "autopilot",
        "planning",
        "triage",
    ]
    triage = next(item for item in listing["skills"] if item["uri"] == TRIAGE)
    root = json.loads((await read(client, triage["root"])).text)
    assert root["uri"] == TRIAGE
    for file in root["resources"]:
        contents = await read(client, file["uri"])
        assert "sha256:" + sha256(contents.text.encode()).hexdigest() == file["digest"]
    instructions = await read(client, TRIAGE)
    assert instructions.mime_type == "text/markdown"
    assert instructions.text.startswith("---")
    assert "task_update" in instructions.text


async def test_reading_a_skill_file_that_is_not_there(client: BaseClient) -> None:
    with pytest.raises(ClientError):
        await client.read_resource("skill://triage/references/missing.md")
