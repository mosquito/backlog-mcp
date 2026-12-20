"""The optional HTTP front end: the same MCP surface, plus the bundled console."""

from __future__ import annotations

import asyncio
import json
import logging
import signal
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Sequence
from typing import Any, Literal

from aiohttp import web
from aiohttp.typedefs import Middleware
from aiohttp_tiny_mcp import Authentication, Endpoint, Principal, Registry, Unauthorized
from aiohttp_tiny_mcp.auth.jwt import HMACJWTVerifier, PublicKeyJWTVerifier
from aiohttp_tiny_mcp.console import Console
from aiohttp_tiny_mcp.storage.namespaces import namespace
from yarl import URL

from . import agent_tokens, webui
from .auth import (
    VERIFIED,
    BasicAuthentication,
    JWTAuthentication,
    normalize_accounts,
    user_identity,
)
from .backlog import Backlog, register
from .db import ProtocolStorage
from .server import ACTIVE_REGISTRY, VERSION, persistent_registry, use

log = logging.getLogger(__name__)

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]

ENDPOINT_PATH = "/mcp"
CONSOLE_PATH = "/console"
PRINCIPAL = web.RequestKey("backlog_principal", Principal)
#: Agent token issue, list and revoke, outside MCP.
TOKENS_PATH = "/tokens"
STORAGE = web.AppKey("backlog_storage", ProtocolStorage)

CONSOLE_ABOUT = (
    "Projects and tasks of this backlog. Tools work on one project at a time; "
    "list and search tools reach every project with all_projects, and every computer with "
    "all_computers. Connect as another computer with ?computer=<name>&project=<slug>."
)


def bind(backlog: Backlog, configured: Registry | None = None) -> Middleware:
    """Middleware that points the handlers at this backlog, per request.

    `?computer=<name>` serves the request as that computer and `?project=<slug>` fixes its
    project, so one server answers for every computer of its user. Without a computer name,
    the request uses `unknown` instead of the server's computer name. An agent token fixes the
    computer: the request uses the computer of the token, and another `?computer=` gets 403.
    """

    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        connection = await backlog.open()
        computer = request.query.get("computer") or "unknown"
        project = request.query.get("project") or None
        try:
            identity = None
            if PRINCIPAL in request:
                principal = request[PRINCIPAL]
                identity = principal.namespace
                assert identity, "authenticated users must have a storage identity"
                if auth_type(request, principal) == "agent":
                    own = agent_tokens.computer_of(principal)
                    asked = request.query.get("computer") or own
                    if asked != own:
                        raise web.HTTPForbidden(
                            text=f"this agent token is for computer {own!r}, not {asked!r}"
                        )
                    computer = own
                async with backlog.transaction:
                    await register(
                        connection,
                        backlog.actor,
                        identity,
                        principal.subject or principal.client_id or identity,
                    )
            view = backlog.view(computer=computer, project=project, principal=identity)
            if identity is not None:
                view.auth_type = auth_type(request, principal)
            use(view)
            if configured is not None:
                ACTIVE_REGISTRY.set(configured)
        except PermissionError as error:
            # A group name is not an account.
            raise web.HTTPUnauthorized(text=str(error)) from error
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error)) from error
        response = await handler(request)
        if request.method == "GET" and response.status == 404:
            missing_session = False
            if isinstance(response, web.Response) and response.content_type == "application/json":
                try:
                    payload = json.loads(response.text or "{}")
                except ValueError:
                    payload = None
                if isinstance(payload, dict):
                    rpc_error = payload.get("error")
                    missing_session = (
                        isinstance(rpc_error, dict) and rpc_error.get("code") == -32001
                    )
            if missing_session:
                log.warning(
                    "MCP GET rejected: session not found or owned by another principal; "
                    "the client must initialize a new session"
                )
            else:
                log.warning("MCP GET returned 404 without a session-not-found error")
        return response

    return middleware


def auth_type(request: web.Request, principal: Principal) -> Literal["agent", "jwt", "basic"]:
    """The kind of credentials that authenticated this request."""
    for policy, result in request.get(VERIFIED, {}).items():
        if result is principal and isinstance(policy, JWTAuthentication):
            return "agent" if principal.client_id == agent_tokens.AGENT else "jwt"
    return "basic"


def token_routes(backlog: Backlog) -> list[web.RouteDef]:
    """Issue, list and revoke the agent tokens of the signed-in person.

    These routes are outside MCP. A request with an agent token is refused, so an agent
    cannot make or revoke tokens.
    """

    def caller(request: web.Request) -> str:
        principal: Principal | None = request.get(PRINCIPAL)
        if principal is None or not principal.namespace:
            raise web.HTTPUnauthorized(text="sign in to manage agent tokens")
        if auth_type(request, principal) == "agent":
            raise web.HTTPForbidden(text="an agent token cannot manage agent tokens")
        return principal.namespace

    async def listing(request: web.Request) -> web.Response:
        principal = caller(request)
        items = await agent_tokens.listing(await backlog.open(), principal)
        return web.json_response({"items": items})

    async def issue(request: web.Request) -> web.Response:
        principal = caller(request)
        usage = 'send {"computer": "...", "name": "...", "days": N}'
        try:
            body = await request.json()
        except ValueError as error:
            raise web.HTTPBadRequest(text=usage) from error
        # Check the JSON types: a conversion would turn null into "None" and 3650.9 into 3650.
        if not isinstance(body, dict):
            raise web.HTTPBadRequest(text=usage)
        computer, name, days = body.get("computer"), body.get("name"), body.get("days")
        if (
            not isinstance(computer, str)
            or not isinstance(name, str)
            or not isinstance(days, int)
            or isinstance(days, bool)
        ):
            raise web.HTTPBadRequest(text=usage)
        try:
            token, item = await agent_tokens.issue(
                backlog, await backlog.open(), principal, computer, name, days
            )
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error)) from error
        return web.json_response({"token": token, **item}, status=201)

    async def revoke(request: web.Request) -> web.Response:
        principal = caller(request)
        jti = request.match_info["jti"]
        if not await agent_tokens.revoke(backlog, await backlog.open(), principal, jti):
            raise web.HTTPNotFound(text=f"no active agent token {jti!r}")
        return web.json_response({"jti": jti, "revoked": True})

    return [
        web.get("", listing),
        web.post("", issue),
        web.delete("/{jti}", revoke),
    ]


def authentication(endpoint: Endpoint) -> Middleware:
    """Authenticate MCP requests before binding their application identity."""

    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        token = namespace.set(None)
        try:
            try:
                principal = await endpoint.verified(request)
            except Unauthorized as refusal:
                log.warning("refused %s %s from %s", request.method, request.path, request.remote)
                return endpoint.refuse(refusal)
            if principal is not None:
                request[PRINCIPAL] = principal
            return await handler(request)
        finally:
            namespace.reset(token)

    return middleware


def application(
    backlog: Backlog,
    *,
    basic: Sequence[str] = (),
    jwt_public_key: str = "",
    jwt_pre_shared_key: str = "",
    jwt_issuer: str = "",
    jwt_audience: str = "",
    console: bool = True,
    allowed_origins: Collection[URL] = (),
    trust_proxy: bool = False,
) -> web.Application:
    """The authenticated MCP subapp at `/mcp` and the public UI at `/ui`.

    Without Basic credentials or a JWT key, requests do not require authentication.
    Project memberships control data access. Sessions remain principal-scoped.

    The endpoint refuses a browser `Origin` that is not its own, against DNS rebinding.
    `allowed_origins` adds exact public origins for TLS termination without disabling this check.
    `trust_proxy` turns the check off entirely, so the proxy must validate the origin instead.
    """
    policies: list[Authentication] = []
    accounts: list[tuple[str, str]] = []
    if basic:
        for account in normalize_accounts(basic):
            user, hashed = account.removeprefix("bcrypt|").rsplit("|", 1)
            accounts.append((user, hashed))
        policies.append(BasicAuthentication(hashed_accounts=accounts))
    if jwt_pre_shared_key:
        policies.append(
            JWTAuthentication(
                HMACJWTVerifier(jwt_pre_shared_key, issuer=jwt_issuer, audience=jwt_audience)
            )
        )
    if jwt_public_key:
        policies.append(
            JWTAuthentication(
                PublicKeyJWTVerifier(jwt_public_key, issuer=jwt_issuer, audience=jwt_audience)
            )
        )
    if (jwt_issuer or jwt_audience) and not (jwt_public_key or jwt_pre_shared_key):
        raise ValueError("JWT issuer and audience require a JWT public key or pre-shared key")
    if policies:
        # Agent tokens need a person who signs in some other way to issue them. They join the
        # first Bearer policy, so the server sends one Bearer challenge.
        agents = agent_tokens.AgentTokenVerifier(backlog)
        bearer = next((p for p in policies if isinstance(p, JWTAuthentication)), None)
        if bearer is None:
            policies.append(JWTAuthentication(agents))
        else:
            bearer.verifiers.insert(0, agents)
    else:
        log.warning("no credentials given: every request is served without authentication")
    configured, storage = persistent_registry(backlog, policies)
    middlewares: list[Middleware] = [bind(backlog, configured)]
    endpoint = Endpoint(
        configured,
        # aiohttp-tiny-mcp currently accepts strings, not URL objects.
        allowed_origins={str(origin) for origin in allowed_origins},
        trust_proxy_origin_validation=trust_proxy,
    )
    if policies:
        middlewares.insert(0, authentication(endpoint))
    mcp = web.Application(middlewares=middlewares)
    mcp.add_routes(endpoint.routes("", metadata=False))
    app = web.Application()
    app[STORAGE] = storage
    # The routes are installed by hand, so the endpoint does not stop the registry itself.
    app.on_shutdown.append(endpoint.closing)
    app.add_routes(endpoint.metadata_routes())
    app.add_subapp(ENDPOINT_PATH, mcp)
    if policies:
        tokens = web.Application(middlewares=[authentication(endpoint), bind(backlog, configured)])
        tokens.add_routes(token_routes(backlog))
        app.add_subapp(TOKENS_PATH, tokens)

    async def index(request: web.Request) -> web.Response:
        raise web.HTTPFound("/ui/")

    app.router.add_get("/", index)
    app.add_subapp("/ui", webui.application())
    if console:
        page = Console(
            endpoint_path=ENDPOINT_PATH,
            title=f"backlog {VERSION}",
            description=CONSOLE_ABOUT,
            # The Add agent dialog then offers `tools=native` and `tools=code`.
            code_mode=configured.code_mode is not None,
        )

        async def console_index(request: web.Request) -> web.Response:
            raise web.HTTPFound(request.rel_url.with_path(CONSOLE_PATH, keep_query=True))

        app.router.add_get(f"{CONSOLE_PATH}/", console_index)
        app.add_routes(
            route for route in page.routes(CONSOLE_PATH) if route.path != f"{CONSOLE_PATH}/"
        )

    async def lifespan(app: web.Application) -> AsyncIterator[None]:
        connection = await backlog.open()
        try:
            for user, _password in accounts:
                try:
                    async with backlog.transaction:
                        await register(connection, backlog.actor, user_identity(user), user)
                except PermissionError as error:
                    # The server starts without this account. Its requests get 401.
                    log.error("Basic user is not registered: %s", error)
            log.info("database %s", backlog.database.location)
            async for _ in storage.cleanup_ctx(app):
                yield
        finally:
            await backlog.close()

    app.cleanup_ctx.append(lifespan)
    return app


async def serve(
    backlog: Backlog,
    *,
    address: str,
    port: int,
    shutdown_timeout: float = 8.0,
    **kw: Any,
) -> None:
    """Serve until interrupted, then clean up HTTP and database resources.

    aiohttp can spend ``shutdown_timeout`` in each of two request-draining phases, so the
    default remains well below half of the container's 30-second termination grace period.
    """
    runner = web.AppRunner(application(backlog, **kw), shutdown_timeout=shutdown_timeout)
    loop = asyncio.get_running_loop()
    stopped = asyncio.Event()
    registered: list[signal.Signals] = []
    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(signum, stopped.set)
                registered.append(signum)
            except NotImplementedError:
                pass
        await runner.setup()
        await web.TCPSite(runner, address, port).start()
        where = f"http://{address}:{port}"
        log.info("serving %s%s, console at %s%s", where, ENDPOINT_PATH, where, CONSOLE_PATH)
        await stopped.wait()
    finally:
        for signum in registered:
            loop.remove_signal_handler(signum)
        await runner.cleanup()


__all__ = [
    "CONSOLE_PATH",
    "ENDPOINT_PATH",
    "application",
    "authentication",
    "serve",
]
