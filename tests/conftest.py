import asyncio
import os
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlsplit, urlunsplit

import jwt
import pytest
from aiohttp import encode_basic_auth
from aiohttp_tiny_mcp import Authentication
from aiohttp_tiny_mcp.auth.jwt import HMACJWTVerifier, JWTVerifier, PublicKeyJWTVerifier
from aiohttp_tiny_mcp.client.base import BaseClient
from aiohttp_tiny_mcp.protocol.selection import AdapterSet
from aiohttp_tiny_mcp.storage.hub import MemoryHub
from aiohttp_tiny_mcp.testing import connect
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from helpers import External, docker, wait_for_service

from backlog_mcp.auth import BasicAuthentication, JWTAuthentication
from backlog_mcp.backlog import Backlog
from backlog_mcp.db import Database
from backlog_mcp.db import connect as connect_database
from backlog_mcp.server import ACTIVE, registry

#: Every test that needs a database runs once per engine, unless an `engine` mark limits it.
ENGINES = ("sqlite", "postgres")


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "engine" not in metafunc.fixturenames:
        return
    marker = metafunc.definition.get_closest_marker("engine")
    engines = marker.args if marker else ENGINES
    unknown = set(engines) - set(ENGINES)
    assert not unknown, f"unknown engine mark: {sorted(unknown)}"
    metafunc.parametrize("engine", engines)


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    """A PostgreSQL server for the whole session.

    Use `POSTGRES_URL` when it is set; CI sets it, so a server that does not answer fails the
    tests there. Without it, start a container through Docker, or skip when Docker is missing.
    """
    if url := os.environ.get("POSTGRES_URL"):
        yield url
        return
    psycopg = pytest.importorskip("psycopg", reason="the postgres extra is not installed")
    with docker(
        image="postgres:17-alpine",
        publish=5432,
        env=("POSTGRES_USER=backlog", "POSTGRES_PASSWORD=backlog"),
        # Test data is thrown away, so the server need not wait for the disk.
        command=("postgres", "-c", "fsync=off", "-c", "full_page_writes=off"),
    ) as port:
        url = f"postgresql://backlog:backlog@127.0.0.1:{port}/backlog"
        wait_for_service(
            lambda: psycopg.connect(url, connect_timeout=2).close(), psycopg.Error, "PostgreSQL"
        )
        yield url


def database_url(server: str, name: str) -> str:
    return urlunsplit(urlsplit(server)._replace(path=f"/{name}"))


@pytest.fixture(scope="session")
def postgres_template(postgres_url: str) -> Iterator[str]:
    """A migrated database that each PostgreSQL test copies, so that no test migrates again.

    PostgreSQL copies a template only while nobody is connected to it.
    """
    import psycopg
    from psycopg import sql

    from backlog_mcp.db.postgres import PostgresDatabase

    name = f"backlog_template_{uuid.uuid4().hex[:16]}"
    with psycopg.connect(postgres_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))

    async def prepare() -> None:
        database = PostgresDatabase(database_url(postgres_url, name))
        connection, transaction = await database.connect()
        try:
            await database.migrate(connection, transaction)
        finally:
            await connection.close()

    asyncio.run(prepare())
    try:
        yield name
    finally:
        with psycopg.connect(postgres_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )


def drop_database(server: str, name: str) -> None:
    import psycopg
    from psycopg import sql

    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )


@pytest.fixture(scope="session")
def postgres_dropper() -> Iterator[ThreadPoolExecutor]:
    """Drop the test databases in the background, so that no test waits for it."""
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="drop-database") as dropper:
        yield dropper


@contextmanager
def new_database(engine: str, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[str]:
    """The setting of a new database of an engine. On PostgreSQL, a copy of the template."""
    if engine == "sqlite":
        yield str(tmp_path / f"backlog-{uuid.uuid4().hex[:8]}.sqlite3")
        return
    import psycopg
    from psycopg import sql

    server = request.getfixturevalue("postgres_url")
    template = request.getfixturevalue("postgres_template")
    dropper = request.getfixturevalue("postgres_dropper")
    name = f"backlog_test_{uuid.uuid4().hex[:16]}"
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(template)
            )
        )
    try:
        # POSTGRES_POOLER_URL sends the application through a pooler such as PgBouncer.
        # The fixtures create and drop the databases on the server itself.
        yield database_url(os.environ.get("POSTGRES_POOLER_URL") or server, name)
    finally:
        dropper.submit(drop_database, server, name)


@pytest.fixture
def db_setting(engine: str, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[str]:
    """The database setting of a database that belongs to this test only.

    On PostgreSQL, each test gets a new database on the session server.
    """
    with new_database(engine, tmp_path, request) as setting:
        yield setting


@pytest.fixture
async def db(db_setting: str) -> AsyncIterator[Database]:
    """The database of this test, not open yet. The fixture closes it after the test."""
    database = connect_database(db_setting)
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def external(engine: str, db_setting: str) -> External:
    return External(engine, db_setting)


@pytest.fixture
async def backlog(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Backlog]:
    # The global registry's notification condition must belong to this test's event loop.
    monkeypatch.setattr(registry, "hub", MemoryHub())
    root = tmp_path / "workspace"
    root.mkdir()
    # Keep checkout discovery inside the temporary directory.
    (root / ".git").mkdir()
    # A project root must exist: the tests register `../other` as a second project.
    (tmp_path / "other").mkdir()
    instance = Backlog(db, cwd=root, computer="here")
    token = ACTIVE.set(instance)
    try:
        yield instance
    finally:
        ACTIVE.reset(token)
        await instance.close()


@pytest.fixture(params=AdapterSet.default().versions)
async def client(backlog: Backlog, request: pytest.FixtureRequest) -> AsyncIterator[BaseClient]:
    """Exercise the application through each supported MCP protocol revision."""
    try:
        async with connect(registry, adapter=request.param) as connected:
            yield connected
    finally:
        # Stop the Code Mode workers that belong to the event loop of this test.
        await registry.aclose()


# Authentication fixtures share generated key material across the test session.
# Tokens are created per test so their expiry does not depend on suite duration.
TEST_PSK = "test-only-pre-shared-key-32-bytes!"


class KeyPair(NamedTuple):
    private: rsa.RSAPrivateKey
    public: str


@pytest.fixture(scope="session")
def key_pair() -> KeyPair:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    return KeyPair(private, public)


@pytest.fixture(scope="session")
def jwt_verifier(key_pair: KeyPair) -> JWTVerifier:
    return PublicKeyJWTVerifier(public_key=key_pair.public)


@pytest.fixture(scope="session")
def hmac_verifier() -> JWTVerifier:
    return HMACJWTVerifier(pre_shared_key=TEST_PSK)


@pytest.fixture(scope="session")
def basic_verifier() -> BasicAuthentication:
    return BasicAuthentication(("user", "password"))


@dataclass
class Credentials:
    verifier: Authentication
    options: dict[str, Any]
    token: str

    @property
    def scheme(self) -> str:
        return "Basic" if isinstance(self.verifier, BasicAuthentication) else "Bearer"

    @property
    def query_parameter(self) -> str:
        return "auth" if self.scheme == "Basic" else "token"

    @property
    def headers(self) -> dict[str, Any]:
        return {"Authorization": f"{self.scheme} {self.token}"}

    @property
    def query(self) -> dict[str, Any]:
        return {self.query_parameter: self.token}

    @property
    def cli(self) -> list[str]:
        if self.scheme == "Basic":
            user, _, password = self.options["basic"][0].partition(":")
            return ["--user", user, "--password", password]
        return ["--token", self.token]


@pytest.fixture(params=["basic", "hs256", "rs256"])
def credentials(
    request: pytest.FixtureRequest,
    key_pair: KeyPair,
    jwt_verifier: JWTVerifier,
    hmac_verifier: JWTVerifier,
    basic_verifier: BasicAuthentication,
) -> Credentials:
    claims = {"exp": int(time.time()) + 300, "sub": "user"}
    match request.param:
        case "basic":
            return Credentials(
                basic_verifier,
                {"basic": ["user:password"]},
                encode_basic_auth("user", "password").split()[1],
            )
        case "hs256":
            return Credentials(
                JWTAuthentication(hmac_verifier),
                {"jwt_pre_shared_key": TEST_PSK},
                jwt.encode(claims, TEST_PSK, algorithm="HS256"),
            )
        case _:
            return Credentials(
                JWTAuthentication(jwt_verifier),
                {"jwt_public_key": key_pair.public},
                jwt.encode(claims, key_pair.private, algorithm="RS256"),
            )


@pytest.fixture(params=[False, True], ids=["single-policy", "all-policies"])
def authentication_options(
    request: pytest.FixtureRequest, credentials: Credentials, key_pair: KeyPair
) -> dict[str, Any]:
    if request.param:
        return {
            "basic": ["user:password"],
            "jwt_pre_shared_key": TEST_PSK,
            "jwt_public_key": key_pair.public,
        }
    return credentials.options
