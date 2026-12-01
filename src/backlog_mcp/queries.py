"""Load the application's SQL definitions once."""

from pathlib import Path
from typing import Any

import aiosql
import aiosqlite
from aiosql.adapters.apyformat import AsyncPyFormatAdapter

from .connection import Connection

DIRECTORY = Path(__file__).parent
PROTOCOL = (DIRECTORY / "protocol.sql").read_text()
QUERIES = aiosql.from_str((DIRECTORY / "queries.sql").read_text() + "\n" + PROTOCOL, "aiosqlite")
POSTGRES_QUERIES = aiosql.from_str(
    (DIRECTORY / "postgres" / "queries.sql").read_text() + "\n" + PROTOCOL, AsyncPyFormatAdapter
)


def queries(connection: Connection) -> Any:
    return QUERIES if isinstance(connection, aiosqlite.Connection) else POSTGRES_QUERIES
