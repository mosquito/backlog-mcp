"""Agent tokens: people issue, list and revoke them over HTTP; agents use them on /mcp."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from aiohttp import ClientSession, encode_basic_auth
from aiohttp.test_utils import TestServer
from aiohttp_tiny_mcp import Client
from aiohttp_tiny_mcp.testing import pick
from cryptography.hazmat.primitives import serialization
from helpers import External
from test_events import call

from backlog_mcp import agent_tokens, httpd
from backlog_mcp.backlog import Backlog
from backlog_mcp.db import connect

ACCOUNTS = ["alice:password", "bob:password"]


def basic(user: str) -> dict[str, str]:
    return {"Authorization": encode_basic_auth(user, "password")}


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def agent(server: TestServer, token: str, query: str = "") -> AsyncIterator[Client]:
    """An MCP client that signs in with an agent token."""
    async with (
        ClientSession(headers=bearer(token)) as session,
        Client(str(server.make_url("/mcp" + query)), pick("2026-07-28"), session=session) as client,
    ):
        await client.initialize()
        yield client


async def issue(
    server: TestServer, user: str, name: str = "laptop", days: int = 30, computer: str = "laptop"
) -> Any:
    async with ClientSession(headers=basic(user)) as session:
        response = await session.post(
            server.make_url("/tokens"), json={"computer": computer, "name": name, "days": days}
        )
        assert response.status == 201, await response.text()
        return await response.json()


async def mcp_status(server: TestServer, token: str, query: str = "") -> int:
    """The status of a bare MCP request with this token."""
    async with ClientSession(headers=bearer(token)) as session:
        response = await session.post(
            server.make_url("/mcp" + query),
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        return response.status


async def test_an_agent_token_works_as_its_owner_until_revoked(backlog: Backlog) -> None:
    async with TestServer(httpd.application(backlog, basic=ACCOUNTS)) as server:
        issued = await issue(server, "alice")
        token = issued.pop("token")
        assert issued["name"] == "laptop" and issued["state"] == "active"
        assert issued["computer"] == "laptop"
        async with agent(server, token) as client:
            identity = await call(client, "whoami")
            assert identity["principal"] == "alice@laptop"
            assert identity["auth_type"] == "agent"
        async with ClientSession(headers=basic("alice")) as session:
            listed = await (await session.get(server.make_url("/tokens"))).json()
            assert [item["jti"] for item in listed["items"]] == [issued["jti"]]
            assert all("token" not in item for item in listed["items"])
            # bob sees none of alice's tokens and cannot revoke them.
        async with ClientSession(headers=basic("bob")) as session:
            assert (await (await session.get(server.make_url("/tokens"))).json())["items"] == []
            response = await session.delete(server.make_url(f"/tokens/{issued['jti']}"))
            assert response.status == 404
        async with ClientSession(headers=basic("alice")) as session:
            response = await session.delete(server.make_url(f"/tokens/{issued['jti']}"))
            assert response.status == 200
            listed = await (await session.get(server.make_url("/tokens"))).json()
            assert listed["items"][0]["state"] == "revoked"
        assert await mcp_status(server, token) == 401


async def test_an_agent_token_cannot_manage_tokens(backlog: Backlog) -> None:
    async with TestServer(httpd.application(backlog, basic=ACCOUNTS)) as server:
        token = (await issue(server, "alice"))["token"]
        async with ClientSession(headers=bearer(token)) as session:
            assert (await session.get(server.make_url("/tokens"))).status == 403
            response = await session.post(
                server.make_url("/tokens"), json={"computer": "x", "name": "x", "days": 1}
            )
            assert response.status == 403
            assert (await session.delete(server.make_url("/tokens/any"))).status == 403
        async with ClientSession() as session:
            assert (await session.get(server.make_url("/tokens"))).status == 401
        async with ClientSession(headers=basic("alice")) as session:
            for body in (
                {"computer": "x", "name": "", "days": 1},
                {"computer": "x", "name": "x", "days": 0},
                {"computer": "x", "days": 1},
                {"name": "x", "days": 1},
                {"computer": "two words", "name": "x", "days": 1},
                {"computer": None, "name": "x", "days": 1},
                {"computer": "x", "name": None, "days": 1},
                {"computer": "x", "name": "x", "days": True},
                {"computer": "x", "name": "x", "days": 30.5},
                {"computer": "x", "name": "x", "days": "30"},
                ["computer", "x"],
            ):
                response = await session.post(server.make_url("/tokens"), json=body)
                assert response.status == 400, body


async def test_expired_and_unknown_tokens_are_refused(backlog: Backlog, external: External) -> None:
    async with TestServer(httpd.application(backlog, basic=ACCOUNTS)) as server:
        expired = await issue(server, "alice", "old")
        unknown = await issue(server, "alice", "gone")
        assert await mcp_status(server, expired["token"]) == 200
        external.execute("UPDATE agent_tokens SET expires_at = 1 WHERE jti = ?", [expired["jti"]])
        external.execute("DELETE FROM agent_tokens WHERE jti = ?", [unknown["jti"]])
        assert await mcp_status(server, expired["token"]) == 401
        assert await mcp_status(server, unknown["token"]) == 401
        assert await mcp_status(server, "not.a.token") == 401


async def test_tokens_survive_a_restart(backlog: Backlog, db_setting: str) -> None:
    async with TestServer(httpd.application(backlog, basic=ACCOUNTS)) as server:
        token = (await issue(server, "alice"))["token"]
    await backlog.close()
    again = Backlog(connect(db_setting), principal=backlog.principal, cwd=backlog.cwd)
    try:
        async with TestServer(httpd.application(again, basic=ACCOUNTS)) as server:
            assert await mcp_status(server, token) == 200
    finally:
        await again.close()


async def test_no_token_routes_without_authentication(backlog: Backlog) -> None:
    async with TestServer(httpd.application(backlog)) as server, ClientSession() as session:
        assert (await session.get(server.make_url("/tokens"))).status == 404


async def test_an_agent_token_acts_as_its_computer(backlog: Backlog, external: External) -> None:
    async with TestServer(httpd.application(backlog, basic=ACCOUNTS)) as server:
        issued = await issue(server, "alice", computer="laptop")
        token = issued["token"]
        # The computer of the token applies; the same name or an empty one is accepted.
        for query in ("", "?computer=", "?computer=laptop"):
            async with agent(server, token, query) as client:
                assert (await call(client, "whoami"))["principal"] == "alice@laptop"
        # Another computer is refused.
        assert await mcp_status(server, token, "?computer=desktop") == 403
        # The stored row decides: a token whose row names another computer is refused.
        external.execute(
            "UPDATE agent_tokens SET computer = ? WHERE jti = ?", ["desktop", issued["jti"]]
        )
        assert await mcp_status(server, token) == 401


async def test_a_key_that_is_not_committed_is_not_cached(
    backlog: Backlog, external: External, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second request must not cache the key of a first request that then rolls back."""
    saved = agent_tokens.QUERIES.save_agent_signing_key
    inserted, release = asyncio.Event(), asyncio.Event()

    async def save_then_fail(*args: Any, **kwargs: Any) -> None:
        await saved(*args, **kwargs)
        monkeypatch.setattr(agent_tokens.QUERIES, "save_agent_signing_key", saved)
        inserted.set()
        await release.wait()
        raise RuntimeError("the first transaction fails after its insert")

    monkeypatch.setattr(agent_tokens.QUERIES, "save_agent_signing_key", save_then_fail)
    connection = await backlog.open()
    first = asyncio.create_task(agent_tokens.keys(backlog, connection))
    await inserted.wait()
    second = asyncio.create_task(agent_tokens.keys(backlog, connection))
    await asyncio.sleep(0.05)
    release.set()
    with pytest.raises(RuntimeError):
        await first
    cached = await second
    stored = external.execute("SELECT private_key FROM agent_signing_key")
    assert len(stored) == 1
    assert (
        cached.private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii")
        == stored[0][0]
    )
