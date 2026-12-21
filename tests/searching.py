"""Read one search page as a list for each kind of content.

The `search` tool returns the matches of all kinds in one ranked list. Most tests compare
the matches of one kind, so these helpers split the page and keep the order of each kind.
"""

from dataclasses import dataclass, field
from typing import Any

from aiohttp_tiny_mcp.client.base import BaseClient
from test_events import call

from backlog_mcp import embeddings
from backlog_mcp.backlog import Backlog
from backlog_mcp.db import Connection, Transaction

GROUPS = {"task": "tasks", "memory": "memory", "comment": "comments", "project": "projects"}


@dataclass
class Grouped:
    page: embeddings.Matches
    tasks: list[embeddings.TaskHit] = field(default_factory=list)
    memory: list[embeddings.NoteHit] = field(default_factory=list)
    comments: list[embeddings.CommentHit] = field(default_factory=list)
    projects: list[embeddings.ProjectHit] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.page.items)

    @property
    def queries(self) -> list[str]:
        return self.page.queries

    @property
    def project(self) -> str | None:
        return self.page.project


async def search(
    args: embeddings.Search, backlog: Backlog, connection: Connection, transaction: Transaction
) -> Grouped:
    """Run `embeddings.search` and split its page by kind."""
    page = await embeddings.search(args, backlog, connection, transaction)
    grouped = Grouped(page)
    for item in page.items:
        getattr(grouped, GROUPS[item.kind]).append(item)
    return grouped


async def search_call(client: BaseClient, **arguments: Any) -> dict[str, Any]:
    """Call the `search` tool and split its page by kind. `count` is the size of the page."""
    page = await call(client, "search", **arguments)
    grouped: dict[str, Any] = {name: [] for name in GROUPS.values()}
    for item in page["items"]:
        grouped[GROUPS[item["kind"]]].append(item)
    return {**page, **grouped, "count": len(page["items"])}
