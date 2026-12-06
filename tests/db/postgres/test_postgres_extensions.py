"""A role that may not create the search extensions gets a clear start-up error."""

import uuid
from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import pytest

from backlog_mcp.db import connect

pytestmark = pytest.mark.engine("postgres")


@pytest.fixture
def restricted(engine: str, postgres_url: str) -> Iterator[str]:
    """A URL of a role without CREATE on a new, empty database."""
    import psycopg
    from psycopg import sql

    suffix = uuid.uuid4().hex[:12]
    role, database = f"restricted_{suffix}", f"restricted_{suffix}"
    with psycopg.connect(postgres_url, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'secret'").format(sql.Identifier(role))
        )
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        admin.execute(
            sql.SQL("REVOKE CREATE ON DATABASE {} FROM PUBLIC").format(sql.Identifier(database))
        )
    with psycopg.connect(
        urlunsplit(urlsplit(postgres_url)._replace(path=f"/{database}")), autocommit=True
    ) as admin:
        admin.execute(sql.SQL("GRANT ALL ON SCHEMA public TO {}").format(sql.Identifier(role)))
    parts = urlsplit(postgres_url)
    host = f"{parts.hostname}:{parts.port}" if parts.port else str(parts.hostname)
    try:
        yield urlunsplit((parts.scheme, f"{role}:secret@{host}", f"/{database}", "", ""))
    finally:
        with psycopg.connect(postgres_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database))
            )
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


async def test_missing_extension_privilege_says_what_to_run(restricted: str) -> None:
    database = connect(restricted)
    try:
        with pytest.raises(RuntimeError, match="CREATE EXTENSION pg_trgm; CREATE EXTENSION"):
            await database.open("alice")
    finally:
        await database.close()
