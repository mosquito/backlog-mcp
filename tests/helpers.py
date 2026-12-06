"""Transaction boundaries, a second database client, and test servers in Docker."""

import sqlite3
import subprocess
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import pytest

from backlog_mcp.db import Transaction


async def mutate[T](operation: Awaitable[T], transaction: Transaction) -> T:
    async with transaction:
        return await operation


class External:
    """Another client of the test database. It commits each statement, as another process does.

    Use `?` placeholders and portable SQL. On PostgreSQL, a statement that is not a read also
    increments the change counter, as a write of another backlog node does.
    """

    def __init__(self, engine: str, setting: str) -> None:
        self.engine = engine
        self.setting = setting

    def exists(self) -> bool:
        """True when a command has created the database."""
        if self.engine == "sqlite":
            return Path(self.setting).exists()
        [(found,)] = self.execute("SELECT to_regclass('migrations') IS NOT NULL")
        return bool(found)

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        if self.engine == "sqlite":
            with closing(sqlite3.connect(self.setting)) as connection, connection:
                return connection.execute(sql, parameters).fetchall()
        import psycopg

        with psycopg.connect(self.setting) as connection:
            cursor = connection.execute(sql.replace("?", "%s"), parameters)  # type: ignore[arg-type]
            found = [tuple(row) for row in cursor.fetchall()] if cursor.description else []
            if not sql.lstrip().upper().startswith(("SELECT", "EXPLAIN")):
                # A backlog node increments the change counter with each write.
                connection.execute("UPDATE backlog_revision SET value = value + 1")
            return found


@contextmanager
def docker(
    *,
    image: str,
    publish: int,
    command: tuple[str, ...] = (),
    **options: str | tuple[str, ...],
) -> Iterator[int]:
    """Run a test container and yield its local TCP port. Skip the test when Docker fails."""
    name = f"backlog-test-{uuid.uuid4().hex}"

    def run(*args: str, timeout: int = 5) -> str:
        try:
            result = subprocess.run(
                ["docker", *args], capture_output=True, text=True, timeout=timeout, check=True
            )
        except (OSError, subprocess.SubprocessError) as exc:
            pytest.skip(f"Docker {args[0]} failed for {image}: {exc}")
        return result.stdout.strip()

    run("info", "--format", "{{.ServerVersion}}")
    flags = []
    for key, values in options.items():
        for value in (values,) if isinstance(values, str) else values:
            flags.append(f"--{key.replace('_', '-')}={value}")
    started = False
    try:
        run(
            "run",
            "--detach",
            "--rm",
            "--name",
            name,
            "--publish",
            f"127.0.0.1::{publish}",
            *flags,
            image,
            *command,
            timeout=120,
        )
        started = True
        address = run("port", name, f"{publish}/tcp")
        yield int(address.rsplit(":", 1)[1])
    finally:
        subprocess.run(
            ["docker", "rm", "--force", "--volumes", name],
            capture_output=True,
            timeout=10,
            check=started,
        )


def wait_for_service(probe: Callable[[], object], error: type[Exception], service: str) -> None:
    """Wait for a test server to accept a request. Skip the test after 15 seconds."""
    deadline = time.monotonic() + 15
    while True:
        try:
            probe()
            return
        except error as exc:
            if time.monotonic() >= deadline:
                pytest.skip(f"{service} did not become ready: {exc}")
        time.sleep(0.1)
