"""Every example of the quoted text search specification, on each database engine."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from helpers import External, mutate
from searching import search

from backlog_mcp import backlog as scope
from backlog_mcp import embeddings
from backlog_mcp import server as operations
from backlog_mcp.backlog import Backlog

SPEC = json.loads(Path(__file__).with_name("search_spec.json").read_text(encoding="utf-8"))
#: The result list of each kind in `embeddings.Matches`.
RESULTS = {"tasks": "tasks", "memory": "memory", "comments": "comments", "projects": "projects"}


async def build(backlog: Backlog, external: External) -> dict[str, dict[int, str]]:
    """Write the sample corpus; return the key of each record id, by kind."""
    project, _ = await backlog.current()
    connection = await backlog.open()
    names: dict[str, dict[int, str]] = {kind: {} for kind in RESULTS}
    for key, record in SPEC["tasks"].items():
        task = await mutate(
            operations.add_task(
                connection,
                backlog.actor,
                project_id=project.id,
                title=record["title"],
                body=record["body"],
                tags=[tag for tag in record["tags"].split(",") if tag],
            ),
            backlog.transaction,
        )
        names["tasks"][task.id] = key
        external.execute(
            "UPDATE tasks SET updated_at = ? WHERE id = ?", (record["updated_at"], task.id)
        )
    tasks = {key: id for id, key in names["tasks"].items()}
    for key, record in SPEC["memory"].items():
        note = await mutate(
            operations.add_note(
                connection,
                backlog.actor,
                project_id=project.id,
                title=record["title"],
                body=record["body"],
                tags=record["tags"].split(","),
            ),
            backlog.transaction,
        )
        names["memory"][note.id] = key
    for key, record in SPEC["comments"].items():
        comment = await mutate(
            operations.add_comment(
                connection, backlog.actor, tasks[record["task"]], record["body"]
            ),
            backlog.transaction,
        )
        names["comments"][comment.id] = key
    for key, record in SPEC["projects"].items():
        added = await mutate(
            scope.add_project(
                connection,
                backlog.actor,
                slug=record["slug"],
                name=record["name"],
                description=record["description"],
                root="",
                computer=backlog.computer,
            ),
            backlog.transaction,
        )
        names["projects"][added.id] = key
    return names


def test_tasks_are_numbered_in_the_listed_order() -> None:
    assert list(SPEC["tasks"])[2] == "cafe"


@pytest.mark.parametrize("case", SPEC["cases"], ids=[case["rule"] for case in SPEC["cases"]])
async def test_specification(backlog: Backlog, external: External, case: dict[str, Any]) -> None:
    names = await build(backlog, external)
    request = embeddings.Search(
        query=[case["query"]], kinds=case["kinds"], all_projects=True, limit=50
    )
    connection = await backlog.open()
    if "error" in case:
        with pytest.raises(ValueError, match=re.escape(case["error"])):
            await search(request, backlog, connection, backlog.transaction)
        return
    result = await search(request, backlog, connection, backlog.transaction)
    (kind,) = case["kinds"]
    found = [names[kind].get(item.id, f"#{item.id}") for item in getattr(result, RESULTS[kind])]
    assert all(item.match == "fts" for item in getattr(result, RESULTS[kind]))
    assert sorted(found) == sorted(case["expect"]), found
    if "first" in case:
        assert found[0] == case["first"], found
