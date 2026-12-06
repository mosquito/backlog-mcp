"""Agent tokens: people issue, list and revoke them over HTTP; agents use them on /mcp."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from aiohttp import ClientSession, encode_basic_auth
from aiohttp.test_utils import TestServer
from aiohttp_tiny_mcp import Client
from aiohttp_tiny_mcp.testing import pick
from helpers import External
from test_events import call

from backlog_mcp import httpd
from backlog_mcp.backlog import Backlog
from backlog_mcp.db import connect

ACCOUNTS = ["alice:password", "bob:password"]


def basic(user: str) -> dict[str, str]:
    return {"Authorization": encode_basic_auth(user, "password")}


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def agent(server: TestServer, token: str) -> AsyncIterator[Client]:
    """An MCP client that signs in with an agent token."""
    async with (
        ClientSession(headers=bearer(token)) as session,
        Client(
            str(server.make_url("/mcp?computer=agent")), pick("2026-07-28"), session=session
        ) as client,
    ):
        await client.initialize()
        yield client


async def issue(server: TestServer, user: str, name: str = "laptop", days: int = 30) -> Any:
    async with ClientSession(headers=basic(user)) as session:
        response = await session.post(server.make_url("/tokens"), json={"name": name, "days": days})
        assert response.status == 201, await response.text()
        return await response.json()


async def mcp_status(server: TestServer, token: str) -> int:
    """The status of a bare MCP request with this token."""
    async with ClientSession(headers=bearer(token)) as session:
        response = await session.post(
            server.make_url("/mcp"),
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        return response.status


async def test_an_agent_token_works_as_its_owner_until_revoked(backlog: Backlog) -> None:
    async with TestServer(httpd.application(backlog, basic=ACCOUNTS)) as server:
        issued = await issue(server, "alice")
        token = issued.pop("token")
        assert issued["name"] == "laptop" and issued["state"] == "active"
        async with agent(server, token) as client:
            identity = await call(client, "whoami")
            assert identity["principal"].startswith("alice@")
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
            response = await session.post(server.make_url("/tokens"), json={"name": "x", "days": 1})
            assert response.status == 403
            assert (await session.delete(server.make_url("/tokens/any"))).status == 403
        async with ClientSession() as session:
            assert (await session.get(server.make_url("/tokens"))).status == 401
        async with ClientSession(headers=basic("alice")) as session:
            for body in ({"name": "", "days": 1}, {"name": "x", "days": 0}, {"days": 1}):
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
