"""Dump a database to JSON Lines and restore the lines into a database.

The dump and the restore use the engine of each database, so a SQLite dump restores into
PostgreSQL and back. The table names come from `TABLES` only; the engines put them into
their statements.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

from backlog_mcp.db import Database
from backlog_mcp.version import VERSION

FORMAT = "backlog-mcp"
#: The version of the line format. Restore refuses other versions.
FORMAT_VERSION = 1
#: The application tables, parents before children. Protocol state, migrations and the
#: change counter are not data: the target database makes its own.
TABLES = (
    "principals",
    "group_members",
    "projects",
    "project_members",
    "project_roots",
    "tasks",
    "task_links",
    "task_edit_claims",
    "notes",
    "task_comments",
    "agent_tokens",
)
#: The primary key of each table: restore finds an existing row by it.
KEYS = {
    "principals": ("identity",),
    "agent_tokens": ("jti",),
    "group_members": ("group_identity", "principal"),
    "projects": ("id",),
    "project_members": ("project_id", "principal"),
    "project_roots": ("project_id", "principal", "computer", "root"),
    "tasks": ("id",),
    "task_links": ("task_id", "relation", "target_id"),
    "task_edit_claims": ("task_id",),
    "notes": ("id",),
    "task_comments": ("id",),
}
#: Columns that a trigger changes when a comment is inserted. Restore writes them again.
TASK_CHANGE = ("updated_at", "updated_principal", "updated_computer")


class BackupError(ValueError):
    """The dump cannot be restored into this database."""


async def dump(database: Database, write: Callable[[str], object]) -> int:
    """Write the header and every row as JSON Lines. Return the number of rows."""
    connection, transaction = await database.connect()
    count = 0
    try:
        await database.migrate(connection, transaction)
        write(header(database) + "\n")
        # One transaction gives one consistent snapshot of all tables.
        async with transaction:
            for table in TABLES:
                async for row in database.table_rows(connection, table):
                    write(json.dumps({"table": table, "row": row}, ensure_ascii=False) + "\n")
                    count += 1
    finally:
        await connection.close()
    return count


def header(database: Database) -> str:
    return json.dumps(
        {
            "format": FORMAT,
            "version": FORMAT_VERSION,
            "package": VERSION,
            "engine": type(database).__name__,
        }
    )


async def restore(database: Database, lines: Iterable[str]) -> tuple[int, int]:
    """Restore the rows of a dump. Return the numbers of inserted and skipped rows.

    A row that is already there with the same values is skipped, so a restore can run again.
    A row with the same key and other values is an error. All rows go in one transaction: an
    error leaves the database as it was.
    """
    records = iter(lines)
    check_header(next(records, ""))
    connection, transaction = await database.connect()
    inserted = skipped = 0
    try:
        await database.migrate(connection, transaction)
        async with transaction:
            columns = {table: await database.table_columns(connection, table) for table in TABLES}
            changes: list[dict[str, Any]] = []
            for number, line in enumerate(records, start=2):
                if not line.strip():
                    continue
                table, row = parse(line, number, columns)
                key = {name: row[name] for name in KEYS[table]}
                found = await database.find_row(connection, table, key)
                if found is None:
                    await database.insert_row(connection, table, row)
                    inserted += 1
                elif same(found, row):
                    skipped += 1
                else:
                    raise BackupError(
                        f"line {number}: table {table} has another row with the key {key}"
                    )
                if table == "tasks":
                    changes.append({"id": row["id"], **{name: row[name] for name in TASK_CHANGE}})
            # A comment insert changes its task through a trigger; put the dumped values back.
            for change in changes:
                await database.update_row(connection, "tasks", change)
            await database.restored(connection)
    finally:
        await connection.close()
    return inserted, skipped


def same(found: dict[str, Any], row: dict[str, Any]) -> bool:
    """True when the stored row has the dumped values; columns the dump lacks are ignored."""
    return all(found.get(name) == value for name, value in row.items())


def check_header(line: str) -> None:
    try:
        found = json.loads(line)
    except json.JSONDecodeError:
        found = None
    if not isinstance(found, dict) or found.get("format") != FORMAT:
        raise BackupError("not a backlog-mcp dump: the first line is not its header")
    if found.get("version") != FORMAT_VERSION:
        raise BackupError(f"unsupported dump version {found.get('version')!r}")


def parse(line: str, number: int, columns: dict[str, list[str]]) -> tuple[str, dict[str, Any]]:
    try:
        record = json.loads(line)
        table, row = record["table"], record["row"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise BackupError(f"line {number}: not a dump record") from error
    if table not in columns:
        raise BackupError(f"line {number}: unknown table {table!r}")
    unknown = set(row) - set(columns[table])
    if unknown:
        raise BackupError(f"line {number}: table {table} has no column {sorted(unknown)[0]!r}")
    missing = set(KEYS[table]) - set(row)
    if missing:
        raise BackupError(f"line {number}: the row has no key column {sorted(missing)[0]!r}")
    return table, row
