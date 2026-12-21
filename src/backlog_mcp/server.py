"""The MCP surface: tools, resources, prompts and completion over one backlog."""

from __future__ import annotations

import contextlib
import json
import logging
import time
from collections.abc import Iterable, Sequence
from contextvars import ContextVar
from dataclasses import replace
from importlib.resources import files
from typing import Any, Literal

from aiohttp_tiny_mcp import (
    Authentication,
    Exchange,
    Extension,
    Hint,
    Icons,
    NeedInput,
    Registry,
    Text,
    elicit,
)
from aiohttp_tiny_mcp.monty import CodeMode, Limits
from aiohttp_tiny_mcp.monty.runtime import Runtime
from aiohttp_tiny_mcp.protocol.models import CompleteParams, TextResourceContents
from aiohttp_tiny_mcp.storage.hub import NOTIFICATIONS, topic
from pydantic import BaseModel, Field, field_serializer

from . import backlog as scope
from . import embeddings, guidance, skills
from .backlog import (
    Backlog,
    Reach,
    UnknownProject,
    attach_roots,
    computers,
    members,
    project_contents,
    read_project,
    read_projects,
    require,
    share,
    slugs,
    unshare,
)
from .computer import hostname
from .db import QUERIES, Connection, ProtocolStorage, Transaction, text_match
from .models import (
    CLOSED_STATUSES,
    EVENT_KEY,
    OPEN_STATUSES,
    PRIORITIES,
    RANKS,
    Action,
    Actor,
    AnyNotes,
    AnyTasks,
    BoardCounts,
    BoardProject,
    BoardSection,
    BoardTask,
    CommentOut,
    Comments,
    Deleted,
    Event,
    Identity,
    Kind,
    LinkChange,
    NoteListItem,
    NoteOut,
    NullableAssignment,
    NullableString,
    Priority,
    ProjectBoard,
    ProjectDeleted,
    ProjectOut,
    ProjectRoot,
    ProjectRootOut,
    Projects,
    Relation,
    Stats,
    Status,
    TaskDetails,
    TaskLinkOut,
    TaskListItem,
    TaskOut,
    Tasks,
    check_assignment,
    relation,
)
from .names import owner_name, principal_label, principal_user
from .paging import page_cursor, page_offset
from .records import (
    NOTE_LIMIT,
    AssignmentConflict,
    Comment,
    Note,
    Project,
    Task,
    Unset,
    assignment_pattern,
    check_note,
    join_tags,
    split_tags,
    to_note,
    to_project,
    to_task,
)
from .textsearch import Document, Node, parse, positive, rank, snippet, words
from .version import VERSION

log = logging.getLogger(__name__)

INSTRUCTIONS = """Backlog is a task tracker and memory for agents.
Start with project_board(project), then read backlog://guide/workflow.
Read all global_memory returned by project_board before work; it is required context.
First list memory_list(project=<returned full_name>) with compact results.
Read relevant entries with memory_get, including entries shared with this project.
Search other projects by topic only when needed; do not load unrelated memory.
Read backlog://guide for the topic index. Use resources/read, or mcp_resources_read(uri=...)
when connected with resources=tool. Discover resource addresses with resources/list and
resources/templates/list, or mcp_resources_list in tool mode.
When the code_mode tool is listed, always use it for batch operations: read or change several
tasks, memory entries or links in one code_mode program, not in a chain of separate calls. One
program reads the board, the memory entries and the tasks of a step, or writes several tasks
and their links, and returns only the fields that you need. Call a tool directly only when one
call is enough. Read code-mode://guide first. A tool inside a program can ask the user to
confirm; the answer resumes the program.
""".strip()

#: The backlog the handlers work on. A context variable, so tests can run several at once.
ACTIVE: ContextVar[Backlog] = ContextVar("backlog")

#: The server identity that clients show beside the server name.
ICONS = (Icons.INBOX,)
WEBSITE = "https://github.com/mosquito/backlog-mcp"

# Return the whole catalogue for clients that do not follow nextCursor.
registry = Registry("backlog", VERSION, instructions=INSTRUCTIONS, icons=ICONS, website_url=WEBSITE)


async def active(ex: Exchange) -> Backlog:
    return ACTIVE.get()


async def active_connection(ex: Exchange) -> Connection:
    return await ACTIVE.get().open()


async def active_transaction(ex: Exchange) -> Transaction:
    backlog = ACTIVE.get()
    await backlog.open()
    return backlog.transaction


registry.provide(Backlog, active)
registry.provide(Connection, active_connection)
registry.provide(Transaction, active_transaction)
registry.extension(embeddings.extension)
#: The default limits of one program. The library defaults are 60 seconds, 1024 calls and
#: 64 MiB; a program that changes tens of thousands of tasks needs more.
CODE_MODE_TIMEOUT = 600.0
CODE_MODE_MAX_CALLS = 100_000
#: The memory of the interpreter. Results of 20000 parallel calls did not fit in 32 MiB.
CODE_MODE_MEMORY = 256 * 1024 * 1024
#: One `code_mode` call runs a Python program that combines the operations of its caller.
code_mode = CodeMode(
    timeout=CODE_MODE_TIMEOUT, max_calls=CODE_MODE_MAX_CALLS, memory_limit=CODE_MODE_MEMORY
)
registry.extension(code_mode)

#: The extension that carries the change notifications; see `changed`.
EVENTS = "backlog-mcp/events"
TASK_CHANGED = "notifications/backlog/task"
NOTE_CHANGED = "notifications/backlog/memory"
PROJECT_CHANGED = "notifications/backlog/project"
#: Task and note events use owner-qualified project topics.
#: Project events go to every authorized listener.
events = Extension(
    EVENTS,
    notifications={TASK_CHANGED: "project", NOTE_CHANGED: "project", PROJECT_CHANGED: None},
)
registry.extension(events)
METHODS = {Kind.TASK: TASK_CHANGED, Kind.NOTE: NOTE_CHANGED, Kind.PROJECT: PROJECT_CHANGED}


ACTIVE_REGISTRY: ContextVar[Registry] = ContextVar("backlog_registry", default=registry)


def persistent_registry(
    backlog: Backlog, policies: Sequence[Authentication] = ()
) -> tuple[Registry, ProtocolStorage]:
    """Use the application database for protocol sessions and notification events."""
    storage, hub, sessions = backlog.database.protocol(backlog.open)
    configured = Registry(
        "backlog",
        VERSION,
        instructions=registry.instructions,
        hub=hub,
        session_store=sessions,
        auth=policies or None,
        page_size=registry.page_size,
        icons=ICONS,
        website_url=WEBSITE,
    )
    configured.tools = registry.tools
    configured.resources_fixed = registry.resources_fixed
    configured.resources_templated = registry.resources_templated
    configured.prompts = registry.prompts
    configured.completer = registry.completer
    configured.providers = registry.providers
    configured.extensions = registry.extensions
    # A suspended program waits in the session store, so each node can resume it.
    attached = registry.code_mode
    assert attached is not None, "the CodeMode extension is installed above"
    limits = code_mode.limits
    configured.code_mode = Runtime(
        limits.max_processes,
        limits.timeout,
        attached.addresses,
        configured.request_state,
        pool=code_mode.pool,
        pool_owner=code_mode.pool_owner,
    )
    return configured, storage


def limit_code_mode(*, timeout: float, max_calls: int) -> None:
    """Set the time and call limits of each later program.

    Call it before `persistent_registry`. Values of 0 or less raise `ValueError`.
    """
    changed = {**code_mode.limits.model_dump(), "timeout": float(timeout), "max_calls": max_calls}
    code_mode.limits = Limits.model_validate(changed)
    assert registry.code_mode is not None, "the CodeMode extension is installed above"
    registry.code_mode.timeout = code_mode.limits.timeout


def use(backlog: Backlog) -> None:
    """Bind the backlog every handler resolves. Call it before serving."""
    ACTIVE.set(backlog)


def bound() -> Backlog:
    """The backlog `use` bound. Raises `LookupError` when nothing is bound yet."""
    return ACTIVE.get()


def project_out(project: Project, *, computer: str, principal: str) -> ProjectOut:
    """The project as the tools return it; `computer` is the one this session works from."""
    return ProjectOut(
        id=project.id,
        slug=project.slug,
        full_name=project.full_name,
        owner=project.owner,
        role=project.role,
        name=project.name,
        roots=[
            ProjectRootOut(principal=principal, computer=root.computer, root=root.root)
            for root in project.roots
            if root.root
        ],
        here=any(root.computer == computer and root.root for root in project.roots),
        description=project.description,
        preferred_language=project.preferred_language,
        archived=project.archived,
        open_tasks=project.open_tasks,
        total_tasks=project.total_tasks,
        created_by=project.created_by,
        updated_by=project.updated_by,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def task_out(task: Task) -> TaskOut:
    return TaskOut(
        id=task.id,
        project=task.project,
        title=task.title,
        body=task.body,
        status=task.status,
        assigned=task.assigned,
        priority=task.priority,
        tags=task.tags,
        created_by=task.created_by,
        updated_by=task.updated_by,
        created_at=task.created_at,
        updated_at=task.updated_at,
        closed_at=task.closed_at,
        snippet=task.snippet,
    )


def compact_snippet(body: str, limit: int = 150) -> str:
    """Return the first meaningful markdown paragraph, shortened at a word boundary."""
    paragraph: list[str] = []
    for line in body.splitlines():
        text = line.strip()
        if not text:
            if paragraph:
                break
            continue
        if not paragraph and text.startswith("#"):
            continue
        paragraph.append(text)
    text = " ".join(paragraph)
    if len(text) <= limit:
        return text
    shortened = text[: limit - 1].rsplit(maxsplit=1)[0]
    return f"{shortened or text[: limit - 1]}…"


def comment_out(comment: Comment) -> CommentOut:
    return CommentOut(
        id=comment.id,
        task_id=comment.task_id,
        task_assigned=comment.task_assigned,
        project=comment.project,
        body=comment.body,
        kind=comment.kind,
        principal=comment.principal,
        computer=comment.computer,
        created_at=comment.created_at,
    )


async def task_details(task: Task, backlog: Backlog) -> TaskDetails:
    connection = await backlog.open()
    comments = await read_comments(connection, backlog.actor, task_id=task.id)
    return TaskDetails(
        **task_out(task).model_dump(),
        comments=[comment_out(item) for item in comments],
        links=await task_links(connection, backlog.actor, task.id),
    )


def task_list_item(task: Task) -> TaskListItem:
    """The compact task shape used by listings."""
    return TaskListItem(
        id=task.id,
        project=task.project,
        title=task.title,
        status=task.status,
        assigned=task.assigned,
        priority=task.priority,
        tags=task.tags,
        created_by=task.created_by,
        updated_by=task.updated_by,
        created_at=task.created_at,
        updated_at=task.updated_at,
        closed_at=task.closed_at,
        snippet=compact_snippet(task.body),
    )


def note_out(note: Note) -> NoteOut:
    return NoteOut(
        id=note.id,
        project=note.project,
        title=note.title,
        body=note.body,
        tags=note.tags,
        shared=note.shared,
        global_scope=note.global_scope,
        created_by=note.created_by,
        updated_by=note.updated_by,
        created_at=note.created_at,
        updated_at=note.updated_at,
        snippet=note.snippet,
    )


def note_list_item(note: Note) -> NoteListItem:
    """The compact memory entry shape used by listings."""
    return NoteListItem(
        id=note.id,
        project=note.project,
        title=note.title,
        tags=note.tags,
        shared=note.shared,
        global_scope=note.global_scope,
        created_by=note.created_by,
        updated_by=note.updated_by,
        created_at=note.created_at,
        updated_at=note.updated_at,
        snippet=compact_snippet(note.body),
    )


async def stats_of(backlog: Backlog, reach: Reach) -> Stats:
    """Counts for one project, for one computer, or for everything."""
    connection = await backlog.open()
    project_id, computer = reach.project_id, reach.computer
    by_priority = await group(
        connection, backlog.actor, "priority", project_id=project_id, computer=computer
    )
    by_status = await group(
        connection, backlog.actor, "status", project_id=project_id, computer=computer
    )
    return Stats(
        project=reach.slug,
        computer=backlog.computer,
        principal=backlog.principal,
        this_computer=backlog.computer,
        total=sum(by_status.values()),
        open=sum(by_status.get(status.value, 0) for status in OPEN_STATUSES),
        closed=sum(by_status.get(status.value, 0) for status in CLOSED_STATUSES),
        by_status=by_status,
        by_priority={
            PRIORITIES[int(rank)].value: count
            for rank, count in by_priority.items()
            if int(rank) in PRIORITIES
        },
        tags=await read_tags(connection, backlog.actor, project_id=project_id, computer=computer),
        memory=await count_notes(
            connection, backlog.actor, project_id=project_id, computer=computer
        ),
    )


def statuses(wanted: list[Status] | None, *, default_open: bool = True) -> list[Status] | None:
    """The statuses to filter by. Listings show open tasks unless asked otherwise."""
    if wanted:
        return wanted
    return list(OPEN_STATUSES) if default_open else None


async def stale(uris: list[str], event: Event) -> None:
    """Tell subscribed clients which resources a write invalidated, and what the write did.

    The event travels in `_meta` of each notification, so a subscriber does not have to read
    the resource again to learn what happened.
    """
    meta = {EVENT_KEY: event.model_dump(mode="json", exclude_none=True)}
    for uri in uris:
        await ACTIVE_REGISTRY.get().hub.publish(
            topic(NOTIFICATIONS),
            {
                "jsonrpc": "2.0",
                "method": "notifications/resources/updated",
                "params": {"uri": uri, "_meta": meta},
            },
        )


async def publish_change(event: Event) -> None:
    """One write: the resources it touched went stale, and every listener hears the event.

    Subscribers by URI get `resources/updated` with the event in `_meta`; listeners of the
    `backlog-mcp/events` extension get the event as `notifications/backlog/<kind>`, task and
    memory entry events only for the projects they named.
    """
    match event.kind:
        case Kind.TASK:
            uris = ["backlog://tasks", "backlog://projects", "backlog://project"]
            uris.append(f"backlog://tasks/{event.id}")
        case Kind.NOTE:
            uris = ["backlog://memory", f"backlog://memory/{event.id}"]
        case Kind.PROJECT:
            uris = ["backlog://tasks", "backlog://projects", "backlog://project"]
            if event.action is Action.DELETED:
                #: The notes of the project went with it.
                uris.append("backlog://memory")
    await stale(uris, event)
    await ACTIVE_REGISTRY.get().broadcast(
        METHODS[event.kind], event.model_dump(mode="json", exclude_none=True)
    )


async def changed(event: Event, *, recipients: list[str] | None = None) -> None:
    """Publish only to the current members of the affected project."""
    from aiohttp_tiny_mcp.storage.namespaces import namespace

    backlog = bound()
    connection = await backlog.open()
    event.principal = backlog.principal
    if recipients is None:
        recipients = [backlog.principal]
        if event.project_id is not None:
            with contextlib.suppress(LookupError):
                recipients = [
                    member["principal"]
                    for member in await members(connection, backlog.actor, event.project_id)
                ]
    for identity in recipients:
        anonymous_default = ACTIVE_REGISTRY.get().auth is None and identity == backlog.principal
        token = namespace.set(None if anonymous_default else identity)
        try:
            await publish_change(event)
        finally:
            namespace.reset(token)


async def linked_tasks(
    backlog: Backlog, *, task_id: int | None = None, project_id: int | None = None
) -> list[Task]:
    """Find resource dependents for notification routing, never for a public response."""
    connection = await backlog.open()
    return await read_linked_tasks(
        connection, backlog.actor, task_id=task_id, project_id=project_id
    )


async def invalidate_linked_tasks(tasks: list[Task], backlog: Backlog) -> None:
    """Invalidate neighbor resources without claiming the neighbor was edited.

    Each recipient receives only metadata from their own accessible task. A link may cross
    project boundaries, so the source event must not be copied into the neighbor's namespace.
    """
    connection = await backlog.open()
    from aiohttp_tiny_mcp.storage.namespaces import namespace

    for task in tasks:
        recipients = await notification_recipients(connection, backlog.actor, task.project_id)
        event = task_event(task, Action.UPDATED, computer=backlog.computer)
        for identity in recipients:
            anonymous = ACTIVE_REGISTRY.get().auth is None and identity == backlog.principal
            token = namespace.set(None if anonymous else identity)
            try:
                await stale([f"backlog://tasks/{task.id}"], event)
            finally:
                namespace.reset(token)


def task_event(task: Task, action: Action, *, computer: str) -> Event:
    return Event(
        kind=Kind.TASK,
        action=action,
        id=task.id,
        project=task.project,
        project_id=task.project_id,
        title=task.title,
        status=task.status,
        priority=task.priority,
        computer=computer,
        principal=bound().principal,
    )


def note_event(note: Note, action: Action, *, computer: str) -> Event:
    return Event(
        kind=Kind.NOTE,
        action=action,
        id=note.id,
        project=note.project,
        project_id=note.project_id,
        title=note.title,
        computer=computer,
        principal=bound().principal,
    )


def project_event(project: Project, action: Action, *, computer: str) -> Event:
    return Event(
        kind=Kind.PROJECT,
        action=action,
        id=project.id,
        project=project.full_name,
        project_id=project.id,
        title=project.name,
        computer=computer,
        principal=bound().principal,
    )


async def note_of(
    backlog: Backlog, note_id: int | None, title: str | None, project: str | None
) -> Note:
    """The memory entry an id or a title names, or `LookupError`.

    A title resolves in the selected project first, then in visible global entries.
    """
    connection = await backlog.open()
    if note_id is not None:
        found = await read_note(connection, backlog.actor, note_id)
        if found is None:
            raise LookupError(f"no note #{note_id}")
        return found
    if not title:
        raise ValueError("name the note by id or by title")
    owner = await backlog.resolve(project)
    found = await note_by_title(
        connection, backlog.actor, title, project_id=owner.id, include_global=True
    )
    if found is None:
        raise LookupError(f"no note {title!r} in {owner.full_name}")
    return found


class Nothing(BaseModel):
    pass


class ProjectRef(BaseModel):
    project: str | None = Field(
        default=None,
        description=(
            "Project owner/slug, unique short slug, #id, or path. Defaults to connection "
            "project scope; required if unscoped."
        ),
    )


class ShareProject(ProjectRef):
    principal: str = Field(
        description=(
            "A group name, user@computer, or a username without @; computer does not affect access."
        )
    )
    role: Literal["reader", "editor"] = "reader"


class UnshareProject(ProjectRef):
    principal: str = Field(description="A group name, user@computer, or a username without @.")


class Members(Actor):
    items: list[dict[str, str]] = Field(description="People who are direct members.")
    groups: list[dict[str, str]] = Field(
        default_factory=list,
        description="Groups that are members; each person in a group has the group's role.",
    )
    roots: list[ProjectRoot] = Field(default_factory=list)

    @field_serializer("items", when_used="json")
    def principal_labels(self, values: list[dict[str, str]]) -> list[dict[str, str]]:
        return [{**item, "principal": principal_label(item["principal"])} for item in values]


@registry.tool(icons=[Icons.USERS])
async def project_members(args: ProjectRef, backlog: Backlog, connection: Connection) -> Members:
    """List project members, roles and their computer/path bindings. Members only.
    Read backlog://guide/projects for rules."""
    project = await backlog.resolve(args.project)
    return await member_details(backlog, connection, project.id)


async def member_details(backlog: Backlog, connection: Connection, project_id: int) -> Members:
    found = await members(connection, backlog.actor, project_id)
    return Members(
        items=[item for item in found if item.get("kind") != "group"],
        groups=[
            {"name": item["name"], "role": item["role"]}
            for item in found
            if item.get("kind") == "group"
        ],
        roots=[
            ProjectRootOut(**dict(row))
            async for row in QUERIES.member_roots(connection, project_id=project_id)
        ],
        principal=backlog.principal,
        computer=backlog.computer,
    )


@registry.tool(icons=[Icons.USERS])
async def project_share(
    args: ShareProject, backlog: Backlog, connection: Connection, transaction: Transaction
) -> Members:
    """Grant read or edit access to a registered principal. Only the owner can share.
    Read backlog://guide/projects for rules."""
    from .auth import user_identity

    project = await backlog.resolve(args.project)
    principal = user_identity(principal_user(args.principal))
    async with transaction:
        await share(connection, backlog.actor, project.id, principal, args.role)
    embeddings.invalidate(backlog)
    await changed(project_event(project, Action.UPDATED, computer=backlog.computer))
    return await member_details(backlog, connection, project.id)


@registry.tool(icons=[Icons.USERS])
async def project_unshare(
    args: UnshareProject, backlog: Backlog, connection: Connection, transaction: Transaction
) -> Members:
    """Remove the direct access of a user or a group. The owner removes anyone; a member can
    remove their own access to leave the project.
    Read backlog://guide/projects for rules."""
    from .auth import user_identity

    project = await backlog.resolve(args.project)
    principal = user_identity(principal_user(args.principal))
    async with transaction:
        if not await unshare(connection, backlog.actor, project.id, principal):
            raise LookupError(f"{args.principal!r} is not a direct member of the project")
    embeddings.invalidate(backlog)
    await changed(project_event(project, Action.UPDATED, computer=backlog.computer))
    if await read_project(connection, backlog.actor, project.id) is None:
        # The caller left the project and sees its members no more.
        return Members(items=[], principal=backlog.principal, computer=backlog.computer)
    return await member_details(backlog, connection, project.id)


class GroupMember(BaseModel):
    principal: str
    name: str
    role: str


class GroupProject(BaseModel):
    full_name: str
    name: str
    role: str = Field(description="owner for a project of the group, else the shared role.")
    archived: bool = False


class Group(BaseModel):
    name: str = Field(description="The group name; projects of the group are named name/slug.")
    role: str = Field(description="Your role in the group.")
    members: list[GroupMember] = Field(default_factory=list)
    projects: list[GroupProject] = Field(
        default_factory=list,
        description="Projects that the group owns or that are shared with it.",
    )


class Groups(Actor):
    items: list[Group]


class CreateGroup(BaseModel):
    name: str = Field(description="A new name, not used by any user or group.")


class SaveGroupMember(BaseModel):
    group: str = Field(description="Group name.")
    principal: str = Field(description="A username, or user@computer.")
    role: Literal["owner", "editor", "reader"] = "reader"


class DeleteGroup(BaseModel):
    group: str = Field(description="Group name.")


class RemoveGroupMember(BaseModel):
    group: str = Field(description="Group name.")
    principal: str = Field(description="A username, or user@computer. Your own name leaves.")


async def group_list_result(backlog: Backlog, connection: Connection) -> Groups:
    return Groups(
        items=[
            Group(
                name=item["name"],
                role=item["role"],
                members=[GroupMember(**member) for member in item["members"]],
                projects=[
                    GroupProject(
                        full_name=project["full_name"],
                        name=project["name"],
                        role=project["role"],
                        archived=bool(project["archived"]),
                    )
                    for project in item["projects"]
                ],
            )
            for item in await scope.groups(connection, backlog.actor)
        ],
        principal=backlog.principal,
        computer=backlog.computer,
    )


@registry.tool(icons=[Icons.USERS])
async def group_list(args: Nothing, backlog: Backlog, connection: Connection) -> Groups:
    """List the groups you belong to, with their members and roles.
    Read backlog://guide/projects for rules."""
    return await group_list_result(backlog, connection)


@registry.tool(icons=[Icons.USERS])
async def group_create(
    args: CreateGroup, backlog: Backlog, connection: Connection, transaction: Transaction
) -> Groups:
    """Create a group; you become its owner. Read backlog://guide/projects for rules."""
    async with transaction:
        await scope.create_group(connection, backlog.actor, args.name)
    return await group_list_result(backlog, connection)


@registry.tool(icons=[Icons.USERS])
async def group_member_save(
    args: SaveGroupMember, backlog: Backlog, connection: Connection, transaction: Transaction
) -> Groups:
    """Add a person to a group or change their role. Only group owners can do it.
    Read backlog://guide/projects for rules."""
    from .auth import user_identity

    async with transaction:
        await scope.save_group_member(
            connection,
            backlog.actor,
            user_identity(args.group),
            user_identity(principal_user(args.principal)),
            args.role,
        )
    embeddings.invalidate(backlog)
    return await group_list_result(backlog, connection)


@registry.tool(
    title="Delete a group",
    annotations=Hint.DESTRUCTIVE | ~Hint.OPEN_WORLD,
    icons=[Icons.TRASH_CAN],
)
async def group_delete(
    args: DeleteGroup,
    ex: Exchange,
    backlog: Backlog,
    connection: Connection,
    transaction: Transaction,
) -> Groups:
    """Delete a group. Only its owner can do it, when the owner is its only member and the group
    owns no projects. The group loses its access to other projects.

    Call it only when the user asked to delete this group. The tool always asks the user to
    confirm; when the user declines, the group stays. A client that cannot ask is refused; the
    terminal command `backlog groups delete` asks there instead.
    Read backlog://guide/projects for rules."""
    from .auth import user_identity

    group = user_identity(args.group)
    await scope.check_group_deletion(connection, backlog.actor, group)
    if not confirmed(
        ex,
        f"delete-group:{group}",
        f"Delete group {args.group!r}? This cannot be undone.",
        f"this client cannot ask the user, so it cannot delete group {args.group!r}; "
        "use a client with elicitation, or `backlog groups delete`",
    ):
        return await group_list_result(backlog, connection)
    async with transaction:
        await scope.delete_group(connection, backlog.actor, group)
    embeddings.invalidate(backlog)
    return await group_list_result(backlog, connection)


@registry.tool(icons=[Icons.USERS])
async def group_member_remove(
    args: RemoveGroupMember, backlog: Backlog, connection: Connection, transaction: Transaction
) -> Groups:
    """Remove a person from a group. Owners remove anyone; a member can leave.
    Read backlog://guide/projects for rules."""
    from .auth import user_identity

    async with transaction:
        removed = await scope.remove_group_member(
            connection,
            backlog.actor,
            user_identity(args.group),
            user_identity(principal_user(args.principal)),
        )
    if not removed:
        raise LookupError(f"{args.principal!r} is not in group {args.group!r}")
    embeddings.invalidate(backlog)
    return await group_list_result(backlog, connection)


class ListProjects(BaseModel):
    archived: bool = Field(default=False, description="Include archived projects.")
    computer: str | None = Field(
        default=None, description="Projects of this other computer instead of this one."
    )
    all_computers: bool = Field(default=False, description="Projects of every computer.")
    limit: int = Field(default=100, ge=1, le=500, description="Most projects in one page.")
    cursor: str | None = Field(
        default=None, description="The nextCursor of the previous page. Omit for the first page."
    )


class SaveProject(BaseModel):
    project: str | None = Field(
        default=None,
        description=(
            "Project to update. Defaults to the one for `root`, else connection project scope."
        ),
    )
    root: str | None = Field(
        default=None, description="Directory to register. Defaults to the working directory."
    )
    name: str | None = None
    description: Text | None = None
    preferred_language: str | None = Field(
        default=None,
        description=(
            "Language to use for project work and task text. "
            "Omit to keep the current value; null clears it. New projects default to null."
        ),
    )
    archived: bool | None = Field(
        default=None, description="Archive the project, or bring it back with false."
    )
    owner: str | None = Field(
        default=None,
        description=(
            "A username or a group that you own. A new project belongs to you or to the group. "
            "An existing project that you own moves to the group or to the user, without the "
            "receiving user's consent; its full name becomes owner/slug and the old name stops "
            "resolving. A move asks you to confirm first."
        ),
    )


class UnbindProject(ProjectRef):
    root: str = Field(
        description=(
            'The directory of your binding on this computer to remove; "" for the binding '
            "without a path."
        )
    )


class DeleteProject(BaseModel):
    project: str = Field(
        description="Project owner/slug, unique short slug, #id, or explicit path."
    )


class AddTask(BaseModel):
    title: str = Field(description="Clear title stating what outcome is to be achieved.")
    body: Text = Field(
        default="",
        description=(
            "Reason, constraints and acceptance criteria. Express dependencies, parents "
            "and causes with task_link."
        ),
    )
    status: Status = Field(
        default=Status.TODO,
        description="Initial status (todo, doing, blocked, done, cancelled).",
    )
    priority: Priority = Field(
        default=Priority.NORMAL,
        description="Priority ranking (urgent, high, normal, low).",
    )
    tags: list[str] = Field(default_factory=list, description="Tags for grouping and filtering.")
    project: str | None = Field(
        default=None,
        description=(
            "Defaults to connection project scope (?project= in HTTP, --project on "
            "stdio); required if unscoped."
        ),
    )


class ListTasks(BaseModel):
    project: str | None = Field(
        default=None,
        description=(
            "Defaults to connection project scope (?project= in HTTP, --project on "
            "stdio); required if unscoped."
        ),
    )
    all_projects: bool = Field(
        default=False, description="List tasks from every project of this computer."
    )
    computer: str | None = Field(
        default=None, description="Every project of the named computer instead."
    )
    all_computers: bool = Field(default=False, description="Every project of every computer.")
    status: list[Status] | None = Field(
        default=None, description="Statuses to include. Defaults to the open ones."
    )
    tag: str | None = None
    priority: Priority | None = None
    order: Literal["backlog", "recent"] = Field(
        default="backlog", description="`backlog` is by priority, `recent` is by last change."
    )
    limit: int = Field(default=50, ge=1, le=500, description="Most tasks in one page.")
    cursor: str | None = Field(
        default=None, description="The nextCursor of the previous page. Omit for the first page."
    )
    full: bool = Field(
        default=False,
        description="Include complete task bodies. Defaults to compact task metadata and snippets.",
    )


class TaskId(BaseModel):
    id: int


class ClaimTask(BaseModel):
    model_config = {"extra": "forbid"}

    task: int = Field(description="Task id to claim, release or reassign.")
    expected: NullableAssignment = Field(
        description="Expected current assignment; null requires an unassigned task."
    )
    assigned: NullableAssignment = Field(
        description="New username@computer:marker of the current principal; null releases."
    )
    temporary: bool = Field(
        default=False,
        description="Begin an exclusive edit claim; remember the previous assignment.",
    )
    restore: bool = Field(
        default=False,
        description="Restore the assignment saved by an edit claim. assigned must be null.",
    )


class AssignedTasks(BaseModel):
    prefix: NullableString = Field(
        default=None,
        description="Literal prefix; null or omitted selects the current username@computer:.",
    )
    limit: int = Field(default=50, ge=1, le=500, description="Most tasks in one page.")
    cursor: str | None = Field(
        default=None, description="The nextCursor of the previous page. Omit for the first page."
    )


class UnlinkTask(BaseModel):
    task: int = Field(description="Source task id.")
    relation: Relation = Field(description="Relation from task to target.")
    target: int = Field(description="Target task id.")


class LinkTask(UnlinkTask):
    reason: str | None = Field(
        default=None, description="Explanation. Omit to preserve it; an empty string clears it."
    )


class AddComment(BaseModel):
    task_id: int
    body: Text = Field(
        min_length=1, description="New Markdown comment. Does not change the task description."
    )


class ListComments(BaseModel):
    task_id: int


class UpdateTask(BaseModel):
    id: int = Field(description="Task id to update.")
    title: str | None = Field(default=None, description="Updated task title.")
    body: Text | None = Field(
        default=None,
        description=(
            "Replaces the agreed task definition; an empty string clears it. "
            "Edit only on an explicit user request or to reflect explicitly agreed requirements "
            "that make the current body incorrect or outdated. Add a separate comment explaining "
            "the reason. Use task_comment_add for review feedback, suggestions, progress, "
            "findings, and unapproved requirement changes; do not put them in body edits."
        ),
    )
    status: Status | None = Field(
        default=None,
        description="Transition: `doing` when active, `done` when finished, `blocked` if stuck.",
    )
    priority: Priority | None = Field(default=None, description="Updated priority ranking.")
    tags: list[str] | None = Field(default=None, description="Replaces the whole tag list.")
    expected_assigned: NullableAssignment = Field(
        default=None,
        description="Compare assignment atomically before writing. Required for an edit claim.",
    )
    release_edit: bool = Field(
        default=False,
        description="Restore the previous assignment atomically after saving an edit claim.",
    )


class MoveTask(BaseModel):
    id: int
    project: str = Field(
        description="Destination project: owner/slug, unique short slug, #id, or explicit path."
    )


class SaveNote(BaseModel):
    global_scope: bool | None = Field(
        default=None,
        description="Make the entry visible in all projects without changing its audience.",
    )
    model_config = {"title": "SaveMemory"}

    create_only: bool = Field(
        default=False,
        description="Create a new memory entry; fail if its title already exists. No id allowed.",
    )
    title: str | None = Field(
        default=None,
        description="Title for one lasting fact, preference, or convention. Optional with `id`.",
    )
    body: Text | None = Field(
        default=None,
        max_length=NOTE_LIMIT,
        description=(
            "Lasting user context or constraint unavailable elsewhere; no code snapshots. "
            "Replaces the whole body. "
            f"At most {NOTE_LIMIT} characters."
        ),
    )
    tags: list[str] | None = Field(default=None, description="Replaces the whole tag list.")
    shared: bool | None = Field(
        default=None,
        description=(
            "True shares with project members. False restricts access to the entry author. "
            "Title saves default to personal. ID updates keep visibility when omitted."
        ),
    )
    id: int | None = Field(
        default=None, description="Change this memory entry, whatever its title."
    )
    project: str | None = Field(
        default=None,
        description=(
            "Defaults to connection project scope (?project= in HTTP, --project on "
            "stdio); required if unscoped."
        ),
    )


class AppendNote(BaseModel):
    model_config = {"title": "AppendMemory"}

    text: Text = Field(
        max_length=NOTE_LIMIT,
        description=(
            "One related fact, preference, or constraint from the user. "
            f"The whole memory entry must stay within {NOTE_LIMIT} characters."
        ),
    )
    id: int | None = Field(default=None, description="The memory entry to extend.")
    title: str | None = Field(default=None, description="Its title instead, in `project`.")
    project: str | None = Field(
        default=None,
        description=(
            "Defaults to connection project scope (?project= in HTTP, --project on "
            "stdio); required if unscoped."
        ),
    )


class NoteId(BaseModel):
    model_config = {"title": "MemoryId"}

    id: int


class ReadNote(BaseModel):
    model_config = {"title": "ReadMemory"}

    id: int | None = Field(
        default=None,
        description="Memory entry id.",
    )
    title: str | None = Field(default=None, description="Its title instead, in `project`.")
    project: str | None = Field(
        default=None,
        description=(
            "Defaults to connection project scope (?project= in HTTP, --project on "
            "stdio); required if unscoped."
        ),
    )


class ListNotes(BaseModel):
    model_config = {"title": "ListMemory"}

    project: str | None = Field(
        default=None,
        description=(
            "Defaults to connection project scope (?project= in HTTP, --project on "
            "stdio); required if unscoped."
        ),
    )
    all_projects: bool = Field(
        default=False, description="List memory entries from every project of this computer."
    )
    computer: str | None = Field(
        default=None, description="Every project of the named computer instead."
    )
    all_computers: bool = Field(default=False, description="Every project of every computer.")
    tag: str | None = None
    shared: bool | None = Field(
        default=None,
        description=(
            "False lists your personal entries. True lists entries shared with the project. "
            "Null lists both within the selected scope, including visible global entries."
        ),
    )
    limit: int = Field(default=50, ge=1, le=500, description="Most entries in one page.")
    cursor: str | None = Field(
        default=None, description="The nextCursor of the previous page. Omit for the first page."
    )
    full: bool = Field(
        default=False,
        description=(
            "Include complete memory entry bodies. Defaults to compact memory entry "
            "metadata and snippets."
        ),
    )


class StatsOf(BaseModel):
    project: str | None = Field(
        default=None,
        description=(
            "Defaults to connection project scope (?project= in HTTP, --project on "
            "stdio); required if unscoped."
        ),
    )
    all_projects: bool = Field(
        default=False, description="Count every project of this computer together."
    )
    computer: str | None = Field(
        default=None, description="Every project of the named computer instead."
    )
    all_computers: bool = Field(default=False, description="Every project of every computer.")


@registry.tool(
    title="Current identity", annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD, icons=[Icons.USER]
)
async def whoami(args: Nothing, backlog: Backlog, connection: Connection) -> Identity:
    """Report principal as user@computer, authentication type and owner handle without selecting a
    project.
    Read backlog://guide/projects for rules."""
    return Identity(
        principal=backlog.principal,
        handle=owner_name(backlog.principal),
        auth_type=backlog.auth_type,
        computer=backlog.computer,
        assigned_tasks=await count_assigned(
            connection,
            backlog.actor,
            principal_label(backlog.principal, backlog.computer) + ":",
        ),
    )


class ReadBoard(BaseModel):
    project: str = Field(
        min_length=1,
        description="Existing project: owner/slug, unique slug, #id or registered path.",
    )


@registry.tool(
    title="Project board", annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD, icons=[Icons.CHART_LINE]
)
async def project_board(args: ReadBoard, backlog: Backlog, connection: Connection) -> ProjectBoard:
    """Start here for project context, counts and ready/claimed tasks.
    Read every entry in global_memory before work: all visible global entries are included in full.
    Verify principal and roots, then call memory_list(project=<returned full_name>).
    Read relevant entries with memory_get and follow preferred_language.
    Read task_get before claiming; the board is not a reservation.
    This read never creates a project or changes connection scope.
    When code_mode is listed, one program can read the board, the memory entries and the tasks.
    See backlog://guide/workflow."""
    project = await backlog.lookup(args.project)
    shown = project_out(project, computer=backlog.computer, principal=backlog.principal)
    counts, ready, claimed = await board(connection, backlog.actor, project.id)
    return ProjectBoard(
        principal=backlog.principal,
        computer=backlog.computer,
        project=BoardProject(**shown.model_dump()),
        tasks=BoardCounts(**counts),
        global_memory=[
            note_out(to_note(row))
            async for row in QUERIES.global_notes(connection, principal=backlog.principal)
        ],
        memory=await count_notes(connection, backlog.actor, project_id=project.id),
        ready=ready,
        claimed=claimed,
    )


@registry.tool(
    title="List projects", annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD, icons=[Icons.FOLDER]
)
async def project_list(args: ListProjects, backlog: Backlog, connection: Connection) -> Projects:
    """List registered projects with open and total task counts.

    `computer` lists another computer's projects, `all_computers` every project there is.
    Read backlog://guide/projects for rules."""
    reach = await backlog.reach(
        all_projects=True, computer=args.computer, all_computers=args.all_computers
    )
    found = await read_projects(
        connection, backlog.actor, archived=args.archived, computer=reach.computer
    )
    offset = page_offset(args.cursor)
    shown = found[offset : offset + args.limit]
    return Projects(
        principal=backlog.principal,
        computer=backlog.computer,
        items=[
            project_out(item, computer=backlog.computer, principal=backlog.principal)
            for item in shown
        ],
        next_cursor=page_cursor(offset, len(shown), more=offset + len(shown) < len(found)),
        count=len(found),
    )


@registry.tool(
    title="Register or update a project", annotations=Hint.IDEMPOTENT, icons=[Icons.FLOPPY_DISK]
)
async def project_save(
    args: SaveProject,
    ex: Exchange,
    backlog: Backlog,
    connection: Connection,
    transaction: Transaction,
) -> ProjectOut:
    """Register a project or update its name, description, language, or archive status.

    `preferred_language` sets the language for project work and task text. Omit it to keep
    the current value, or send null to clear it. New projects default to null.

    An `owner` that differs from the current owner moves the project. Do it only when the user
    asked for this move. The tool asks the user to confirm before it writes anything; when the
    user declines, nothing changes and the result shows the project as it is. A client that
    cannot ask cannot move a project; the terminal command `backlog projects move` asks there.
    Read backlog://guide/projects for rules."""
    if args.owner is not None:
        from .auth import user_identity

        current = await backlog.existing(connection, args.project, args.root)
        target = user_identity(args.owner)
        if current is not None and current.owner != target:
            await scope.check_move(connection, backlog.actor, current.id, target)
            moved = f"{current.full_name!r} from {owner_name(current.owner)} to {args.owner}"
            if not confirmed(
                ex,
                f"move-project:{current.id}:{target}",
                f"Move project {moved}? Its full name changes, and the old name stops resolving.",
                f"this client cannot ask the user, so it cannot move project {moved}; "
                "use a client with elicitation, or `backlog projects move`",
            ):
                return project_out(current, computer=backlog.computer, principal=backlog.principal)
    project = await backlog.save(
        connection,
        transaction,
        reference=args.project,
        root=args.root,
        name=args.name,
        description=args.description,
        archived=args.archived,
        preferred_language=(
            args.preferred_language
            if "preferred_language" in args.model_fields_set
            else Unset.VALUE
        ),
        owner=args.owner,
    )
    if args.owner is not None:
        embeddings.invalidate(backlog)
    await changed(project_event(project, Action.UPDATED, computer=backlog.computer))
    return project_out(project, computer=backlog.computer, principal=backlog.principal)


@registry.tool(icons=[Icons.XMARK])
async def project_unbind(
    args: UnbindProject, backlog: Backlog, connection: Connection, transaction: Transaction
) -> ProjectOut:
    """Remove your binding of a project to a directory on this computer. The project, its tasks
    and memory, and the bindings of other people and computers stay.
    Read backlog://guide/projects for rules."""
    project = await backlog.resolve(args.project)
    root = str(backlog.absolute(args.root)) if args.root else ""
    async with transaction:
        updated = await scope.remove_root(
            connection, backlog.actor, project.id, computer=backlog.computer, root=root
        )
    await changed(project_event(updated, Action.UPDATED, computer=backlog.computer))
    return project_out(updated, computer=backlog.computer, principal=backlog.principal)


@registry.tool(
    title="Delete a project",
    annotations=Hint.DESTRUCTIVE | ~Hint.OPEN_WORLD,
    icons=[Icons.TRASH_CAN],
)
async def project_delete(
    args: DeleteProject,
    ex: Exchange,
    backlog: Backlog,
    connection: Connection,
    transaction: Transaction,
) -> ProjectDeleted:
    """Delete a project with every task and memory entry on its board, and free its directories.

    DESTRUCTIVE and irreversible. Call it only when the user asked to delete this project in so
    many words. Never call it on your own initiative, and never to tidy up: archive with
    `project_save(archived=true)`, which keeps the history. The tool always asks the user to
    confirm. A client that cannot ask is refused; the terminal command `backlog projects delete`
    asks there instead.
    Read backlog://guide/projects for rules."""
    project = await backlog.lookup(args.project)
    await require(connection, backlog.actor, project.id, role="owner")
    contents = await project_contents(connection, backlog.actor, project.id)
    found = ProjectDeleted(
        principal=backlog.principal,
        computer=backlog.computer,
        id=project.id,
        slug=project.slug,
        full_name=project.full_name,
        name=project.name,
        tasks=contents.tasks,
        memory=contents.notes,
        shared_notes=contents.shared_notes,
        deleted=False,
    )
    held = (
        f"{project.full_name!r} with {contents.tasks} task(s) and {contents.notes} note(s), "
        f"{contents.shared_notes} of them shared"
    )
    key = f"delete-project:{project.id}"
    answer = ex.answers.get(key)
    if answer is None:
        if not ex.can_ask:
            raise PermissionError(
                f"this client cannot ask the user, so it cannot delete project {held}; "
                "use a client with elicitation, or `backlog projects delete`"
            )
        raise NeedInput(
            {
                key: elicit(
                    f"Delete project {held}? This cannot be undone.",
                    {"type": "object", "properties": {"ok": {"type": "boolean"}}},
                )
            }
        )
    if not answer.get("ok"):
        found.detail = "cancelled"
        return found
    recipients = await notification_recipients(connection, backlog.actor, project.id)
    neighbors = await linked_tasks(backlog, project_id=project.id)
    await backlog.delete(project, connection, transaction)
    await invalidate_linked_tasks(
        [task for task in neighbors if task.project_id != project.id], backlog
    )
    await changed(
        project_event(project, Action.DELETED, computer=backlog.computer), recipients=recipients
    )
    found.deleted = True
    return found


@registry.tool(title="Add a task", icons=[Icons.PLUS])
async def task_add(
    args: AddTask, backlog: Backlog, connection: Connection, transaction: Transaction
) -> TaskOut:
    """Create a task for work that spans more than one step or session. Search for an existing task
    first. See backlog://guide/tasks."""
    project = await backlog.resolve(args.project)
    async with transaction:
        task = await add_task(
            connection,
            backlog.actor,
            project_id=project.id,
            title=args.title,
            body=args.body,
            status=args.status,
            priority=args.priority,
            tags=args.tags,
        )
    embeddings.enqueue(backlog, task)
    await changed(task_event(task, Action.ADDED, computer=backlog.computer))
    return task_out(task)


@registry.tool(
    title="List tasks", annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD, icons=[Icons.LAYER_GROUP]
)
async def task_list(args: ListTasks, backlog: Backlog, connection: Connection) -> AnyTasks:
    """List tasks with filters. To pick the next task, use project_board. Defaults to open tasks
    ordered by priority. To read or change many of them, prefer one code_mode program when that
    tool is listed. See backlog://guide/tasks."""
    reach = await backlog.reach(
        args.project,
        all_projects=args.all_projects,
        computer=args.computer,
        all_computers=args.all_computers,
    )
    offset = page_offset(args.cursor)
    found = await read_tasks(
        connection,
        backlog.actor,
        project_id=reach.project_id,
        computer=reach.computer,
        status=statuses(args.status),
        tag=args.tag,
        priority=args.priority,
        order=args.order,
        limit=args.limit,
        offset=offset,
    )
    total = await count_tasks(
        connection,
        backlog.actor,
        project_id=reach.project_id,
        computer=reach.computer,
        status=statuses(args.status),
        tag=args.tag,
        priority=args.priority,
    )
    return AnyTasks(
        items=[task_out(item) if args.full else task_list_item(item) for item in found],
        next_cursor=page_cursor(offset, len(found), more=offset + len(found) < total),
        count=total,
        project=reach.slug,
        computer=backlog.computer,
        principal=backlog.principal,
    )


@registry.tool(
    title="Read a task", annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD, icons=[Icons.FILE_LINES]
)
async def task_get(args: TaskId, backlog: Backlog, connection: Connection) -> TaskDetails:
    """Read a task with its direct links, comments and history.

    The body is only the description. Comments are chronological. Links use relation types
    relative to this task and include current target titles and statuses, without nested links.
    Links to tasks you cannot access are omitted.
    To read several tasks, prefer one code_mode program when that tool is listed.
    Read backlog://guide/tasks for rules."""
    task = await read_task(connection, backlog.actor, args.id)
    if task is None:
        raise LookupError(f"no task #{args.id}")
    return await task_details(task, backlog)


@registry.tool(
    title="List assigned tasks", annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD, icons=[Icons.INBOX]
)
async def task_assigned(args: AssignedTasks, backlog: Backlog, connection: Connection) -> Tasks:
    """Find assignments by literal prefix across all accessible projects and statuses.

    Null or omitted prefix selects the current principal. Use username@computer: for a
    principal or username@computer:marker for an agent marker prefix. Percent and underscore
    are literal characters, not wildcards. Matching is case-sensitive. Closed tasks remain
    assigned until explicitly released. Count includes the matches of all pages.
    Read backlog://guide/tasks for rules."""
    prefix = args.prefix
    if prefix is None:
        prefix = principal_label(backlog.principal, backlog.computer) + ":"
    offset = page_offset(args.cursor)
    tasks = await assigned_tasks(connection, backlog.actor, prefix, limit=args.limit, offset=offset)
    total = await count_assigned(connection, backlog.actor, prefix)
    return Tasks(
        principal=backlog.principal,
        computer=backlog.computer,
        items=[task_list_item(task) for task in tasks],
        next_cursor=page_cursor(offset, len(tasks), more=offset + len(tasks) < total),
        count=total,
    )


@registry.tool(title="Claim a task", icons=[Icons.LOCK])
async def task_claim(
    args: ClaimTask, backlog: Backlog, connection: Connection, transaction: Transaction
) -> TaskOut:
    """Atomically replace assigned only when it equals expected (CAS).
    Both nullable arguments are required; null expected requires an unassigned task.
    A mismatch is an error even if assigned already has the requested value.

    Assignment is advisory: it keeps two agents from starting the same task.
    Any editor may take a task over through CAS. Non-null assigned must use this principal
    and a URL-safe marker. Keep the marker across reconnects. On conflict, reread before
    retrying.
    Closing does not release assignment; release with assigned=null. See backlog://guide/tasks.

    temporary=true saves the previous assignment for exclusive UI editing. restore=true
    with assigned=null restores it; only that claimant may restore. Writes require the edit
    marker as expected_assigned. Ordinary CAS reassignment invalidates a temporary claim."""
    async with transaction:
        task, updated = await claim_task(
            connection,
            backlog.actor,
            args.task,
            expected=args.expected,
            assigned=args.assigned,
            temporary=args.temporary,
            restore=args.restore,
        )
        comments = (
            await read_comments(
                connection, backlog.actor, task_id=args.task, status=list(Status), limit=-1
            )
            if updated
            else []
        )
    if updated:
        embeddings.enqueue(backlog, *comments)
        await changed(task_event(task, Action.UPDATED, computer=backlog.computer))
    return task_out(task)


@registry.tool(title="Link tasks", annotations=Hint.IDEMPOTENT, icons=[Icons.LINK])
async def task_link(
    args: LinkTask, backlog: Backlog, connection: Connection, transaction: Transaction
) -> LinkChange:
    """Add a typed relation and its inverse atomically, or update their reason.

    Read links through task_get. Requires editor access to both tasks. Self-links and cycles
    in part_of or depends_on are rejected. Repeated calls are safe, including from the inverse
    direction. Links do not change task statuses. Closing or soft-deleting tasks keeps links.
    Read backlog://guide/tasks for rules."""
    async with transaction:
        updated = await link_task(
            connection, backlog.actor, args.task, args.relation, args.target, reason=args.reason
        )
    if updated:
        for task_id in (args.task, args.target):
            task = await read_task(connection, backlog.actor, task_id)
            assert task is not None
            await changed(task_event(task, Action.UPDATED, computer=backlog.computer))
    return LinkChange(task=args.task, relation=args.relation, target=args.target, changed=updated)


@registry.tool(title="Unlink tasks", annotations=Hint.IDEMPOTENT, icons=[Icons.XMARK])
async def task_unlink(
    args: UnlinkTask, backlog: Backlog, connection: Connection, transaction: Transaction
) -> LinkChange:
    """Remove a relation and its inverse atomically, from either direction.

    Requires editor access to both tasks. A missing link is a safe no-op. Other relation types
    between the same tasks are preserved.
    Read backlog://guide/tasks for rules."""
    async with transaction:
        updated = await unlink_task(
            connection, backlog.actor, args.task, args.relation, args.target
        )
    if updated:
        for task_id in (args.task, args.target):
            task = await read_task(connection, backlog.actor, task_id)
            assert task is not None
            await changed(task_event(task, Action.UPDATED, computer=backlog.computer))
    return LinkChange(task=args.task, relation=args.relation, target=args.target, changed=updated)


@registry.tool(title="Add a task comment", annotations=Hint.OPEN_WORLD, icons=[Icons.COMMENTS])
async def task_comment_add(
    args: AddComment, backlog: Backlog, connection: Connection, transaction: Transaction
) -> CommentOut:
    """Record progress, findings, blockers, or verification as a separate Markdown comment.

    Use this for progress, review feedback, research results, hypotheses, questions,
    suggestions, and proposed requirement changes. New findings do not authorize body edits.
    Keep proposals here until the user explicitly agrees. After an authorized body edit,
    add a separate comment explaining its reason. See backlog://guide/tasks.
    Follow the project's preferred_language. Repeated calls create separate comments.
    """
    async with transaction:
        comment = await add_comment(connection, backlog.actor, args.task_id, args.body)
    embeddings.enqueue(backlog, comment)
    task = await read_task(connection, backlog.actor, args.task_id)
    assert task is not None
    await changed(task_event(task, Action.UPDATED, computer=backlog.computer))
    return comment_out(comment)


@registry.tool(
    title="List task comments",
    annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD,
    icons=[Icons.COMMENTS],
)
async def task_comment_list(
    args: ListComments, backlog: Backlog, connection: Connection
) -> Comments:
    """Read comments and history in creation-time order, with id as a stable tie-breaker.
    Read backlog://guide/tasks for rules."""
    task = await read_task(connection, backlog.actor, args.task_id)
    if task is None:
        raise LookupError(f"no task #{args.task_id}")
    details = await task_details(task, backlog)
    return Comments(
        principal=backlog.principal,
        computer=backlog.computer,
        items=details.comments,
        task_id=task.id,
        count=len(details.comments),
    )


@registry.tool(title="Update a task", annotations=Hint.IDEMPOTENT, icons=[Icons.PEN])
async def task_update(
    args: UpdateTask, backlog: Backlog, connection: Connection, transaction: Transaction
) -> TaskOut:
    """Edit task fields. A supplied body replaces the description; an empty string clears it.

    The body is the agreed task definition. Edit it only on an explicit user request or
    to reflect explicitly agreed requirements that make it incorrect or outdated.
    Add a separate comment explaining every body edit and its authorization.
    Use task_comment_add for review feedback, suggestions, progress, findings, verification,
    and unapproved requirement changes. Do not put these in body edits.
    Status transitions create separate history entries.
    Mark active work doing and completed work done or cancelled.
    Closing stamps the closing time; reopening clears it. expected_assigned, when supplied,
    is compared under the writer lock. An active temporary edit claim requires that marker.
    release_edit=true restores its previous assignment in the same transaction.
    Waiting for another task is a depends_on link, not blocked status. Use blocked for external
    blockers and explain in a comment. Before closing, update project memory this task made
    obsolete. After closing, release through task_claim(assigned=null). See backlog://guide/tasks."""
    async with transaction:
        task = await update_task(
            connection,
            backlog.actor,
            args.id,
            title=args.title,
            body=args.body,
            status=args.status,
            priority=args.priority,
            tags=args.tags,
            expected_assigned=args.expected_assigned
            if "expected_assigned" in args.model_fields_set
            else Unset.VALUE,
        )
        if args.release_edit:
            if "expected_assigned" not in args.model_fields_set:
                raise ValueError("release_edit requires expected_assigned")
            task, _ = await claim_task(
                connection,
                backlog.actor,
                args.id,
                expected=args.expected_assigned,
                assigned=None,
                restore=True,
            )
        comments = await read_comments(
            connection, backlog.actor, task_id=args.id, status=list(Status), limit=-1
        )
    if task is None:
        raise LookupError(f"no task #{args.id}")
    embeddings.enqueue(backlog, task, *comments)
    await changed(task_event(task, Action.UPDATED, computer=backlog.computer))
    if args.title is not None or args.status is not None:
        await invalidate_linked_tasks(await linked_tasks(backlog, task_id=task.id), backlog)
    return task_out(task)


@registry.tool(title="Move a task", annotations=Hint.IDEMPOTENT, icons=[Icons.ARROWS_ROTATE])
async def task_move(
    args: MoveTask, backlog: Backlog, connection: Connection, transaction: Transaction
) -> TaskOut:
    """Move a task to another project board and record the move in its history.
    Read backlog://guide/tasks for rules."""
    project = await backlog.lookup(args.project)
    existing = await read_task(connection, backlog.actor, args.id)
    if existing is None:
        raise LookupError(f"no task #{args.id}")
    if existing.project_id == project.id:
        return task_out(existing)
    async with transaction:
        task = await update_task(connection, backlog.actor, args.id, project_id=project.id)
        comments = await read_comments(
            connection, backlog.actor, task_id=args.id, status=list(Status), limit=-1
        )
    assert task is not None
    embeddings.enqueue(backlog, task, *comments)
    await changed(task_event(task, Action.MOVED, computer=backlog.computer))
    await invalidate_linked_tasks(await linked_tasks(backlog, task_id=task.id), backlog)
    return task_out(task)


def confirmed(ex: Exchange, key: str, question: str, refusal: str) -> bool:
    """Return the user's answer to a yes-or-no `question`.

    Without an answer, this raises `NeedInput`, and the handler runs again with the answer.
    A client that cannot ask gets `PermissionError` with `refusal`.
    """
    answer = ex.answers.get(key)
    if answer is None:
        if not ex.can_ask:
            raise PermissionError(refusal)
        raise NeedInput(
            {key: elicit(question, {"type": "object", "properties": {"ok": {"type": "boolean"}}})}
        )
    return bool(answer.get("ok"))


async def confirm_cross_project_delete(
    record: Note, ex: Exchange, backlog: Backlog
) -> Deleted | None:
    """Ask when the memory entry belongs to another project, or when no project is chosen.

    A client that cannot ask is refused with `PermissionError`: nothing stands in for the
    user's answer.
    """
    current, _ = await backlog.scope()
    if current is not None and record.project_id == current.id:
        return None
    key = f"delete:{record.project_id}:{record.id}"
    if (answer := ex.answers.get(key)) is not None:
        if answer.get("ok"):
            return None
        return Deleted(
            principal=backlog.principal,
            computer=backlog.computer,
            id=record.id,
            title=record.title,
            deleted=False,
            detail="cancelled",
        )
    where = record.project
    if not ex.can_ask:
        raise PermissionError(
            f"this client cannot ask the user, so it cannot delete note #{record.id} from "
            f"{where!r}; use a client with elicitation, or `backlog memory delete`"
        )
    chosen = (
        f"The current project is {current.full_name!r}." if current else "No project is chosen."
    )
    raise NeedInput(
        {
            key: elicit(
                f"Delete note #{record.id} ({record.title!r}) from {where!r}? "
                f"{chosen} This cannot be undone.",
                {"type": "object", "properties": {"ok": {"type": "boolean"}}},
            )
        }
    )


@registry.tool(title="Delete a task", annotations=Hint.IDEMPOTENT, icons=[Icons.TRASH_CAN])
async def task_delete(
    args: TaskId, backlog: Backlog, connection: Connection, transaction: Transaction
) -> Deleted:
    """Delete a task. Marks its status as `deleted` without removing the record.

    Keeps history intact and allows recovery. Works across projects without confirmation.
    Read backlog://guide/tasks for rules."""
    task = await read_task(connection, backlog.actor, args.id)
    if task is None:
        raise LookupError(f"no task #{args.id}")
    if task.status != Status.DELETED:
        async with transaction:
            gone = await update_task(connection, backlog.actor, task.id, status=Status.DELETED)
            comments = await read_comments(
                connection, backlog.actor, task_id=task.id, status=list(Status), limit=-1
            )
        assert gone is not None
        embeddings.enqueue(backlog, gone, *comments)
        await changed(task_event(gone, Action.DELETED, computer=backlog.computer))
        await invalidate_linked_tasks(await linked_tasks(backlog, task_id=task.id), backlog)
    return Deleted(
        principal=backlog.principal,
        computer=backlog.computer,
        id=args.id,
        title=task.title,
        deleted=True,
    )


@registry.tool(title="Save a memory entry", annotations=Hint.IDEMPOTENT, icons=[Icons.FLOPPY_DISK])
async def memory_save(
    args: SaveNote, backlog: Backlog, connection: Connection, transaction: Transaction
) -> NoteOut:
    """Record a lasting agreement, preference or invariant the user stated.
    If the project, audience or global scope is unclear, ask the user before saving.
    Do not guess or use defaults to resolve uncertainty.
    Choose the audience by who needs the fact: "my dev server" is personal (shared=false),
    while "team dev servers catalog" is shared with project members (shared=true).
    Use global_scope=true only when the same audience needs it in every project.
    Check memory_list(project=...) and read relevant entries with memory_get.
    Update an existing entry by id instead of creating a near-duplicate.
    A correction rewrites the body with the current truth; do not append
    history.
    Do not store task status, progress or code snapshots; use tasks and comments.
    Body replaces the whole body, at most 1024 characters. See backlog://guide/memory."""
    if args.create_only and args.id is not None:
        raise ValueError("create_only cannot be used with id")
    if args.id is None:
        if not args.title:
            raise ValueError("a new note needs a title")
        project = await backlog.resolve(args.project)
        existing = await note_by_title(
            connection, backlog.actor, args.title, project_id=project.id, shared=bool(args.shared)
        )
        if existing is None:
            async with transaction:
                saved = await add_note(
                    connection,
                    backlog.actor,
                    project_id=project.id,
                    title=args.title,
                    body=args.body or "",
                    tags=args.tags or (),
                    shared=bool(args.shared),
                    global_scope=bool(args.global_scope),
                )
            embeddings.enqueue(backlog, saved)
            await changed(
                note_event(saved, Action.ADDED, computer=backlog.computer),
                recipients=None if saved.shared else [backlog.principal],
            )
            return note_out(saved)
        if args.create_only:
            raise ValueError("a note with this title already exists; choose another title")
        args.id = existing.id
    previous = await read_note(connection, backlog.actor, args.id)
    async with transaction:
        updated = await update_note(
            connection,
            backlog.actor,
            args.id,
            title=args.title,
            body=args.body,
            tags=args.tags,
            shared=args.shared,
            global_scope=args.global_scope,
        )
    if updated is None:
        raise LookupError(f"no note #{args.id}")
    embeddings.enqueue(backlog, updated)
    if previous and previous.shared and not updated.shared:
        await changed(note_event(previous, Action.DELETED, computer=backlog.computer))
    await changed(
        note_event(updated, Action.UPDATED, computer=backlog.computer),
        recipients=None if updated.shared else [backlog.principal],
    )
    return note_out(updated)


@registry.tool(title="Append to a memory entry", icons=[Icons.PLUS])
async def memory_append(
    args: AppendNote, backlog: Backlog, connection: Connection, transaction: Transaction
) -> NoteOut:
    """Add a new related fact to an entry. To correct or update existing content, use memory_save.
    See backlog://guide/memory."""
    found = await note_of(backlog, args.id, args.title, args.project)
    async with transaction:
        updated = await append_note(connection, backlog.actor, found.id, args.text)
    if updated is None:
        raise LookupError(f"no note #{found.id}")
    embeddings.enqueue(backlog, updated)
    await changed(
        note_event(updated, Action.UPDATED, computer=backlog.computer),
        recipients=None if updated.shared else [backlog.principal],
    )
    return note_out(updated)


class MemorySharing(BaseModel):
    id: int = Field(description="Memory entry id.")
    shared: bool = Field(
        description="Project members can read it; false limits it to the entry author."
    )
    global_scope: bool = Field(description="Use in all projects without changing who can read it.")


@registry.tool(title="Set memory sharing", annotations=Hint.IDEMPOTENT, icons=[Icons.USERS])
async def memory_sharing(
    args: MemorySharing,
    backlog: Backlog,
    connection: Connection,
    transaction: Transaction,
) -> NoteOut:
    """Set who can read an entry and whether it appears in all projects.
    If the project, audience or global scope is unclear, ask the user before changing it.
    Do not guess or use defaults to resolve uncertainty.
    shared=false means only the entry author; shared=true means source-project members.
    global_scope=true keeps that audience and makes the entry available in every project.
    Only the entry author can make a shared entry personal.
    See backlog://guide/memory."""
    saved: NoteOut = await memory_save(
        SaveNote(id=args.id, shared=args.shared, global_scope=args.global_scope),
        backlog,
        connection,
        transaction,
    )
    return saved


@registry.tool(
    title="Read a memory entry",
    annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD,
    icons=[Icons.FILE_LINES],
)
async def memory_get(args: ReadNote, backlog: Backlog) -> NoteOut:
    """Read one memory entry by id or title. IDs work across accessible projects; titles resolve
    within the selected project first, then visible global entries. Personal entries take
    precedence within each scope. Read entries relevant to the current work.
    To read several entries, prefer one code_mode program when that tool is listed.
    See backlog://guide/memory."""
    return note_out(await note_of(backlog, args.id, args.title, args.project))


@registry.tool(
    title="List memory entries",
    annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD,
    icons=[Icons.LAYER_GROUP],
)
async def memory_list(args: ListNotes, backlog: Backlog, connection: Connection) -> AnyNotes:
    """List memory entries. For initial context, use project=<full_name>.
    Keep the default compact result, then read relevant entries with memory_get.
    Includes your personal entries and entries shared with the selected project.
    Explicit global entries are also included and come first.
    Use shared only to filter visibility, not to select a project.
    To list and then read the relevant entries, prefer one code_mode program when that tool is
    listed. See backlog://guide/memory."""
    reach = await backlog.reach(
        args.project,
        all_projects=args.all_projects,
        computer=args.computer,
        all_computers=args.all_computers,
    )
    offset = page_offset(args.cursor)
    found = await read_notes(
        connection,
        backlog.actor,
        project_id=reach.project_id,
        computer=reach.computer,
        tag=args.tag,
        shared=args.shared,
        limit=args.limit,
        offset=offset,
    )
    total = await count_notes(
        connection,
        backlog.actor,
        project_id=reach.project_id,
        computer=reach.computer,
        tag=args.tag,
        shared=args.shared,
    )
    return AnyNotes(
        items=[note_out(item) if args.full else note_list_item(item) for item in found],
        next_cursor=page_cursor(offset, len(found), more=offset + len(found) < total),
        count=total,
        project=reach.slug,
        computer=backlog.computer,
        principal=backlog.principal,
    )


@registry.tool(
    title="Delete a memory entry",
    annotations=Hint.DESTRUCTIVE | ~Hint.OPEN_WORLD,
    icons=[Icons.TRASH_CAN],
)
async def memory_delete(
    args: NoteId,
    ex: Exchange,
    backlog: Backlog,
    connection: Connection,
    transaction: Transaction,
) -> Deleted:
    """Delete a memory entry permanently, only at the user's request. Entries within the
    connection's project scope are deleted immediately. Other entries require user confirmation;
    clients without elicitation are refused.
    Read backlog://guide/memory for rules."""
    found = await read_note(connection, backlog.actor, args.id)
    if found is None:
        raise LookupError(f"no note #{args.id}")
    if refusal := await confirm_cross_project_delete(found, ex, backlog):
        return refusal
    async with transaction:
        deleted = await delete_note(connection, backlog.actor, args.id)
    embeddings.enqueue(backlog, found, deleted=True)
    await changed(
        note_event(found, Action.DELETED, computer=backlog.computer),
        recipients=None if found.shared else [backlog.principal],
    )
    return Deleted(
        principal=backlog.principal,
        computer=backlog.computer,
        id=args.id,
        title=found.title,
        deleted=deleted,
    )


@registry.tool(
    title="Search the backlog",
    annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD,
    icons=[Icons.MAGNIFYING_GLASS],
)
async def search(
    args: embeddings.Search,
    backlog: Backlog,
    connection: Connection,
    transaction: Transaction,
) -> embeddings.Matches:
    """Find tasks, comments, memory and projects by text or meaning.
    Use it to look up past work or agreements on a topic; for project context, use
    project_board.
    Quoted expressions use full-text search, unquoted text uses vectors, mixed queries use both.
    Examples: `"refresh token"` matches a phrase; `"token"*` matches a prefix;
    `token reset` searches meaning. Pass a list in query for alternative formulations.
    To search and then read the matches, prefer one code_mode program when that tool is listed.
    See backlog://guide/search for full syntax and filters."""
    return await embeddings.search(args, backlog, connection, transaction)


@registry.tool(
    title="Backlog statistics",
    annotations=Hint.READ_ONLY | ~Hint.OPEN_WORLD,
    icons=[Icons.CHART_LINE],
)
async def stats(args: StatsOf, backlog: Backlog) -> Stats:
    """Aggregate counts across projects or computers. For one project, use project_board.
    Read backlog://guide/workflow for rules."""
    reach = await backlog.reach(
        args.project,
        all_projects=args.all_projects,
        computer=args.computer,
        all_computers=args.all_computers,
    )
    return await stats_of(backlog, reach)


def register_guide(topic: str | None) -> None:
    uri = "backlog://guide" + (f"/{topic}" if topic else "")

    @registry.resource(
        uri, name=f"guide_{topic or 'index'}", mime_type="text/markdown", icons=[Icons.CIRCLE_INFO]
    )
    async def content(args: Nothing) -> TextResourceContents:
        return TextResourceContents(uri=uri, mime_type="text/markdown", text=guidance.read(topic))


for guide_topic in (None, *guidance.TOPICS):
    register_guide(guide_topic)


@registry.resource("backlog://project", mime_type="application/json", icons=[Icons.FOLDER])
async def current_project(args: Nothing, backlog: Backlog) -> dict[str, Any]:
    """The project the tools work on, or `null` with origin `none` when there is none."""
    project, origin = await backlog.scope()
    shown = (
        project_out(project, computer=backlog.computer, principal=backlog.principal).model_dump(
            mode="json"
        )
        if project
        else None
    )
    return {"project": shown, "origin": origin.value, "computer": backlog.computer}


@registry.resource("backlog://projects", mime_type="application/json", icons=[Icons.FOLDER])
async def all_projects(
    args: Nothing, backlog: Backlog, connection: Connection
) -> list[dict[str, Any]]:
    """Every registered project of this computer."""
    found = await read_projects(connection, backlog.actor, computer=backlog.computer)
    return [
        project_out(item, computer=backlog.computer, principal=backlog.principal).model_dump(
            mode="json"
        )
        for item in found
    ]


@registry.resource("backlog://tasks", mime_type="application/json", icons=[Icons.LAYER_GROUP])
async def open_tasks(
    args: Nothing, backlog: Backlog, connection: Connection
) -> list[dict[str, Any]]:
    """Open tasks of the current project, most important first."""
    project = await backlog.resolve(None)
    found = await read_tasks(
        connection, backlog.actor, project_id=project.id, status=list(OPEN_STATUSES), limit=200
    )
    return [task_out(item).model_dump(mode="json") for item in found]


class TaskUri(BaseModel):
    id: str


@registry.resource(
    "backlog://tasks/{id}", name="task", mime_type="application/json", icons=[Icons.FILE_LINES]
)
async def one_task(args: TaskUri, backlog: Backlog, connection: Connection) -> dict[str, Any]:
    """One task by id."""
    if not args.id.isdigit():
        return {"error": f"invalid task id {args.id!r}"}
    task = await read_task(connection, backlog.actor, int(args.id))
    if task is None:
        return {"error": f"no task #{args.id}"}
    return (await task_details(task, backlog)).model_dump(mode="json")


@registry.resource("backlog://memory", mime_type="application/json", icons=[Icons.DATABASE])
async def known_notes(
    args: Nothing, backlog: Backlog, connection: Connection
) -> list[dict[str, Any]]:
    """Full memory entries in connection project scope: your personal and project-shared entries.
    For initial context, use memory_list(project=<full_name>) instead.
    See backlog://guide/memory."""
    project = await backlog.resolve(None)
    found = await read_notes(connection, backlog.actor, project_id=project.id, limit=200)
    return [note_out(item).model_dump(mode="json") for item in found]


@registry.resource(
    "backlog://memory/{id}", name="note", mime_type="application/json", icons=[Icons.FILE_LINES]
)
async def one_note(args: TaskUri, backlog: Backlog, connection: Connection) -> dict[str, Any]:
    """One memory entry by id."""
    if not args.id.isdigit():
        return {"error": f"invalid note id {args.id!r}"}
    found = await read_note(connection, backlog.actor, int(args.id))
    if found is None:
        return {"error": f"no note #{args.id}"}
    return note_out(found).model_dump(mode="json")


registry.extension(skills.extension)


@registry.prompt(title="Install Backlog rules into the global Agents config", icons=[Icons.GEAR])
async def install_backlog_rules(args: Nothing) -> str:
    """Install the Backlog workflow in global AGENTS.md and CLAUDE.md files."""
    rules = files("backlog_mcp").joinpath("global_rules.md").read_text(encoding="utf-8")
    return (
        "Install the following Backlog rules in the user's global agent configuration.\n\n"
        "Work on the user's local computer, not on the MCP server. For Codex, use "
        "AGENTS.md under CODEX_HOME when configured, otherwise ~/.codex/AGENTS.md. "
        "For Claude Code, use ~/.claude/CLAUDE.md. Respect an explicitly configured "
        "alternative global location. Do not put these rules in repository-local files.\n\n"
        "Read both existing files first. Create missing parent directories and files. "
        "Replace the complete section between <!-- BACKLOG_START --> and "
        "<!-- BACKLOG_END -->, including the markers, with the block below. "
        "If no marked section exists, append the block with a blank line before it. "
        "Preserve unrelated instructions. If markers are incomplete or duplicated, "
        "resolve the ambiguity before replacing any content. Do not duplicate the rules "
        "when this prompt is run again.\n\n"
        "Verify that both files contain exactly one identical Backlog block and that "
        "unrelated content is unchanged. Report the actual paths and any conflicting "
        "existing instructions. If local file access is unavailable, return the block "
        "and installation instructions without claiming that files were changed.\n\n"
        "Install this exact block:\n\n" + rules
    )


class Standup(BaseModel):
    project: str | None = None
    all_projects: bool = False
    computer: str | None = None
    all_computers: bool = False


@registry.prompt(icons=[Icons.CLOCK_ROTATE_LEFT])
async def standup(args: Standup, backlog: Backlog, connection: Connection) -> str:
    """Draft a standup update from what closed recently and what is still open."""
    reach = await backlog.reach(
        args.project,
        all_projects=args.all_projects,
        computer=args.computer,
        all_computers=args.all_computers,
    )
    done = await read_tasks(
        connection,
        backlog.actor,
        project_id=reach.project_id,
        computer=reach.computer,
        status=[Status.DONE],
        order="recent",
        limit=10,
    )
    open_ = await read_tasks(
        connection,
        backlog.actor,
        project_id=reach.project_id,
        computer=reach.computer,
        status=list(OPEN_STATUSES),
        limit=15,
    )
    lines = [f"- done: {item.title}" for item in done]
    lines += [f"- {item.status.value} ({item.priority.value}): {item.title}" for item in open_]
    return (
        f"Backlog for {reach.label}:\n\n"
        + ("\n".join(lines) or "- nothing recorded yet")
        + "\n\nWrite a short standup update: done, next, blockers."
    )


class Groom(BaseModel):
    project: str | None = None
    limit: int = Field(default=30, ge=1, le=200)


@registry.prompt(icons=[Icons.BROOM])
async def groom(args: Groom, backlog: Backlog, connection: Connection) -> str:
    """Ask for a review of the open backlog: order, duplicates and missing detail."""
    project = await backlog.resolve(args.project)
    found = await read_tasks(
        connection,
        backlog.actor,
        project_id=project.id,
        status=list(OPEN_STATUSES),
        limit=args.limit,
    )
    lines = [
        f"- #{item.id} [{item.priority.value}/{item.status.value}] {item.title}"
        + (f" (tags: {', '.join(item.tags)})" if item.tags else "")
        for item in found
    ]
    return (
        f"Open backlog of {project.full_name}:\n\n"
        + ("\n".join(lines) or "- nothing open")
        + "\n\nReview it: what should be done first, what duplicates what, "
        "and which items are too vague to start. Suggest concrete edits."
    )


@registry.completions
async def complete(args: CompleteParams, backlog: Backlog, connection: Connection) -> list[str]:
    """Complete project names, tags, statuses, priorities, task ids and memory entry ids."""
    value = args.argument.value
    #: The task and the note templates both call their argument `id`; the URI tells them apart.
    about_notes = "memory" in (args.ref.uri or "")
    match args.argument.name, args.ref.type:
        case "project", _:
            return [
                name
                for name in await slugs(connection, backlog.actor)
                if name.startswith(value) or name.split("/", 1)[1].startswith(value)
            ]
        case "computer", _:
            return [
                name
                for name in await computers(connection, backlog.actor)
                if name.startswith(value)
            ]
        case "tag", _:
            project, _origin = await backlog.current()
            tags = await read_tags(connection, backlog.actor, project_id=project.id)
            return [tag for tag in tags if tag.startswith(value)]
        case "status", _:
            return [item.value for item in Status if item.value.startswith(value)]
        case "priority", _:
            return [item.value for item in Priority if item.value.startswith(value)]
        case "id", "ref/resource" if about_notes:
            project, _origin = await backlog.current()
            notes = await read_notes(connection, backlog.actor, project_id=project.id, limit=200)
            return [str(item.id) for item in notes if str(item.id).startswith(value)]
        case "id", "ref/resource":
            project, _origin = await backlog.current()
            found = await read_tasks(connection, backlog.actor, project_id=project.id, limit=200)
            return [str(item.id) for item in found if str(item.id).startswith(value)]
        case _:
            return []


__all__ = ["INSTRUCTIONS", "VERSION", "UnknownProject", "bound", "registry", "use"]


async def search_projects(
    connection: Connection,
    actor: Actor,
    query: str,
    *,
    project_id: int | None = None,
    computer: str | None = None,
    raw: bool = False,
    limit: int = 20,
) -> list[Project]:
    node = expression(query, raw=raw)
    if node is None:
        return []
    match, scan = candidates(connection, node, numbered=False)[1:]
    rows = QUERIES.search_projects(
        connection,
        match=match,
        scan=scan,
        project_id=project_id,
        computer=computer,
        principal=actor.principal,
    )
    found = rank(
        node,
        [to_project(row) async for row in rows],
        lambda project: Document(
            project.id,
            (project.slug, project.name, project.description),
            PROJECT_WEIGHTS,
            False,
            project.updated_at,
        ),
        limit,
    )
    return await attach_roots(connection, actor, found)


async def board(
    connection: Connection, actor: Actor, project_id: int
) -> tuple[dict[str, int], BoardSection, BoardSection]:
    await require(connection, actor, project_id)
    row = await QUERIES.board_counts(connection, project_id=project_id)
    assert row is not None
    counts = dict(row)
    blocked = await QUERIES.board_blocked_count(
        connection, project_id=project_id, principal=actor.principal
    )
    assert blocked is not None
    counts["blocked"] = blocked[0]

    ready_count = await QUERIES.board_ready_count(
        connection, project_id=project_id, principal=actor.principal
    )
    assert ready_count is not None
    ready = BoardSection(
        count=ready_count[0],
        items=[
            BoardTask.model_validate(dict(row))
            async for row in QUERIES.board_ready_tasks(
                connection, project_id=project_id, principal=actor.principal
            )
        ],
    )

    prefix = principal_label(actor.principal, actor.computer) + ":"
    claimed_count = await QUERIES.board_claimed_count(
        connection, project_id=project_id, prefix=prefix
    )
    assert claimed_count is not None
    claimed = BoardSection(
        count=claimed_count[0],
        items=[
            BoardTask.model_validate(dict(row))
            async for row in QUERIES.board_claimed_tasks(
                connection, project_id=project_id, prefix=prefix
            )
        ],
    )
    return counts, ready, claimed


async def assigned_tasks(
    connection: Connection, actor: Actor, prefix: str, *, limit: int = 50, offset: int = 0
) -> list[Task]:
    rows = QUERIES.assigned_tasks(
        connection,
        prefix=prefix,
        pattern=assignment_pattern(prefix),
        principal=actor.principal,
        limit=limit,
        offset=offset,
    )
    return [to_task(row) async for row in rows]


async def count_assigned(connection: Connection, actor: Actor, prefix: str) -> int:
    row = await QUERIES.count_assigned(
        connection,
        prefix=prefix,
        pattern=assignment_pattern(prefix),
        principal=actor.principal,
    )
    assert row is not None
    return int(row[0])


async def claim_task(
    connection: Connection,
    actor: Actor,
    task_id: int,
    *,
    expected: str | None,
    assigned: str | None,
    temporary: bool = False,
    restore: bool = False,
) -> tuple[Task, bool]:
    """Compare and replace an assignment under a database writer lock."""
    if temporary and restore:
        raise ValueError("temporary and restore are mutually exclusive")
    if temporary and (assigned is None or assigned == expected):
        raise ValueError("An edit claim requires a new assignment marker")
    if restore and (assigned is not None or expected is None):
        raise ValueError("Restore requires expected and assigned=null")
    if expected is not None:
        check_assignment(expected)
    if assigned is not None:
        check_assignment(assigned)
        principal = principal_label(actor.principal, actor.computer or hostname())
        if assigned.rsplit(":", 1)[0] != principal:
            raise PermissionError(f"assigned must belong to the current principal {principal!r}")

    task = await read_task(connection, actor, task_id)
    if task is None:
        raise LookupError(f"no task #{task_id}")
    await require(connection, actor, task.project_id, role="editor")
    if task.assigned != expected:
        raise AssignmentConflict(task_id, expected, task.assigned)
    lease = await QUERIES.edit_claim(connection, task_id=task_id)
    if restore:
        principal = principal_label(actor.principal, actor.computer or hostname())
        if expected is None or expected.rsplit(":", 1)[0] != principal:
            raise PermissionError("Only the edit claimant can restore its previous assignment")
        if lease is None or lease["assigned"] != expected:
            raise ValueError("No matching edit claim to restore")
        assigned = lease["previous"]
    elif temporary and lease is not None:
        raise ValueError(f"Task is being edited by {task.assigned}")
    if expected == assigned:
        return task, False
    if temporary:
        await QUERIES.save_edit_claim(
            connection, task_id=task_id, assigned=assigned, previous=expected
        )
    else:
        await QUERIES.remove_edit_claim(connection, task_id=task_id)
    now = time.time()
    await QUERIES.claim_task(
        connection,
        task_id=task_id,
        expected=expected,
        assigned=assigned,
        now=now,
        principal=actor.principal,
        computer=actor.computer or hostname(),
    )
    await QUERIES.add_comment(
        connection,
        task_id=task_id,
        body=f"Assignment changed: {expected or 'null'} → {assigned or 'null'}",
        created_at=now,
        principal=actor.principal,
        computer=actor.computer or hostname(),
    )
    saved = await read_task(connection, actor, task_id)
    assert saved is not None
    return saved, True


async def read_linked_tasks(
    connection: Connection,
    actor: Actor,
    *,
    task_id: int | None = None,
    project_id: int | None = None,
) -> list[Task]:
    """Resource dependents for internal routing, never for a public response."""
    rows = QUERIES.linked_tasks(connection, task_id=task_id, project_id=project_id)
    return [to_task(row) async for row in rows]


async def notification_recipients(
    connection: Connection, actor: Actor, project_id: int
) -> list[str]:
    return [
        row["principal"]
        async for row in QUERIES.notification_recipients(connection, project_id=project_id)
    ]


async def task_links(connection: Connection, actor: Actor, task_id: int) -> list[TaskLinkOut]:
    if await read_task(connection, actor, task_id) is None:
        raise LookupError(f"no task #{task_id}")
    rows = QUERIES.task_links(connection, task_id=task_id, principal=actor.principal)
    return [TaskLinkOut(**dict(row)) async for row in rows]


async def link_task(
    connection: Connection,
    actor: Actor,
    task_id: int,
    kind: Relation,
    target_id: int,
    *,
    reason: str | None = None,
) -> bool:
    """Write both directions under one SQLite writer lock, including cycle checks."""
    return await _task_link(
        connection, actor, task_id, kind, target_id, reason=reason, remove=False
    )


async def unlink_task(
    connection: Connection, actor: Actor, task_id: int, kind: Relation, target_id: int
) -> bool:
    return await _task_link(connection, actor, task_id, kind, target_id, reason=None, remove=True)


async def _task_link(
    connection: Connection,
    actor: Actor,
    task_id: int,
    kind: Relation,
    target_id: int,
    *,
    reason: str | None,
    remove: bool,
) -> bool:
    if task_id == target_id:
        raise ValueError("a task cannot link to itself")
    forward, inverse = relation(kind)

    for record_id in (task_id, target_id):
        task = await read_task(connection, actor, record_id)
        if task is None:
            raise LookupError(f"no task #{record_id}")
        await require(connection, actor, task.project_id, role="editor")
    pair = {
        "task_id": task_id,
        "target_id": target_id,
        "relation": forward.value,
        "inverse": inverse.value,
    }
    existing = [row async for row in QUERIES.link_pair(connection, **pair)]
    if remove:
        if not existing:
            return False
        await QUERIES.unlink_tasks(connection, **pair)
    else:
        reasons = {row["reason"] for row in existing}
        if len(reasons) > 1:
            raise ValueError("inverse links have conflicting reasons; unlink them first")
        saved_reason = reason if reason is not None else next(iter(reasons), "")
        if len(existing) == 2 and reasons == {saved_reason}:
            return False
        # Inspect only one orientation; reverse rows must not create false cycles.
        source, target, directed = task_id, target_id, forward
        if forward in (Relation.CONTAINS, Relation.BLOCKS):
            source, target, directed = target_id, task_id, inverse
        if directed in (Relation.PART_OF, Relation.DEPENDS_ON):
            cycle = await QUERIES.link_cycle(
                connection, source=source, target=target, relation=directed.value
            )
            if cycle:
                raise ValueError(f"{directed.value} would create a cycle")
        now = time.time()
        await QUERIES.link_tasks(
            connection,
            **pair,
            reason=saved_reason,
            now=now,
            principal=actor.principal,
            computer=actor.computer or hostname(),
        )
    await QUERIES.touch_link_tasks(
        connection,
        task_id=task_id,
        target_id=target_id,
        now=time.time(),
        principal=actor.principal,
        computer=actor.computer or hostname(),
    )
    return True


async def read_task(connection: Connection, actor: Actor, task_id: int) -> Task | None:
    row = await QUERIES.task(connection, task_id=task_id, principal=actor.principal)
    return to_task(row) if row else None


async def add_task(
    connection: Connection,
    actor: Actor,
    *,
    project_id: int,
    title: str,
    body: str = "",
    status: Status = Status.TODO,
    priority: Priority = Priority.NORMAL,
    tags: Iterable[str] = (),
) -> Task:
    await require(connection, actor, project_id, role="editor")

    now = time.time()
    closed = now if status in CLOSED_STATUSES else None
    inserted_id = await QUERIES.add_task(
        connection,
        project_id=project_id,
        title=title,
        body=body,
        status=status.value,
        priority=RANKS[priority],
        tags=join_tags(tags),
        created_at=now,
        updated_at=now,
        closed_at=closed,
        created_principal=actor.principal,
        created_computer=actor.computer or hostname(),
        updated_principal=actor.principal,
        updated_computer=actor.computer or hostname(),
    )
    created = await read_task(connection, actor, inserted_id or 0)
    assert created is not None, "the task just written is not there"
    return created


async def update_task(
    connection: Connection,
    actor: Actor,
    task_id: int,
    *,
    title: str | None = None,
    body: str | None = None,
    status: Status | None = None,
    priority: Priority | None = None,
    tags: Iterable[str] | None = None,
    project_id: int | None = None,
    expected_assigned: str | None | Unset = Unset.VALUE,
) -> Task | None:

    existing = await read_task(connection, actor, task_id)
    if existing is None:
        return None
    await require(connection, actor, existing.project_id, role="editor")
    if expected_assigned is not Unset.VALUE and existing.assigned != expected_assigned:
        raise AssignmentConflict(task_id, expected_assigned, existing.assigned)
    lease = await QUERIES.edit_claim(connection, task_id=task_id)
    if lease is not None:
        principal = principal_label(actor.principal, actor.computer or hostname())
        if expected_assigned != lease["assigned"]:
            raise ValueError(
                f"Task is being edited by {lease['assigned']}; expected_assigned is required"
            )
        if lease["assigned"].rsplit(":", 1)[0] != principal:
            raise PermissionError("Only the edit claimant can save this task")
    changes: dict[str, Any] = {}
    now = time.time()
    if title is not None:
        changes["title"] = title
    if body is not None:
        changes["body"] = body
    if status is not None and status != existing.status:
        changes["status"] = status.value
        changes["closed_at"] = now if status in CLOSED_STATUSES else None
    if priority is not None:
        changes["priority"] = RANKS[priority]
    if tags is not None:
        changes["tags"] = join_tags(tags)
    if project_id is not None and project_id != existing.project_id:
        await require(connection, actor, project_id, role="editor")
        destination = await read_project(connection, actor, project_id)
        if destination is None:
            raise ValueError(f"no project #{project_id}")
        changes["project_id"] = project_id
    if changes:
        changes["updated_principal"] = actor.principal
        changes["updated_computer"] = actor.computer or hostname()
        changes["updated_at"] = now
        await QUERIES.update_task(connection, task_id=task_id, changes=json.dumps(changes))
    return await read_task(connection, actor, task_id)


async def delete_task(connection: Connection, actor: Actor, task_id: int) -> bool:
    task = await read_task(connection, actor, task_id)
    if task is None or task.status == Status.DELETED:
        return False
    return await update_task(connection, actor, task_id, status=Status.DELETED) is not None


async def read_comment(connection: Connection, actor: Actor, comment_id: int) -> Comment | None:
    row = await QUERIES.comment(connection, comment_id=comment_id, principal=actor.principal)
    return Comment(**dict(row)) if row else None


async def add_comment(connection: Connection, actor: Actor, task_id: int, body: str) -> Comment:
    if not body.strip():
        raise ValueError("a comment must not be empty")

    task = await read_task(connection, actor, task_id)
    if task is None:
        raise LookupError(f"no task #{task_id}")
    await require(connection, actor, task.project_id, role="editor")
    now = time.time()
    inserted_id = await QUERIES.add_comment(
        connection,
        task_id=task_id,
        body=body,
        created_at=now,
        principal=actor.principal,
        computer=actor.computer or hostname(),
    )
    saved = await read_comment(connection, actor, inserted_id or 0)
    assert saved is not None
    return saved


async def count_comments(connection: Connection, actor: Actor, task_id: int) -> int:
    if await read_task(connection, actor, task_id) is None:
        return 0
    row = await QUERIES.count_comments(connection, task_id=task_id)
    return int(row[0]) if row else 0


async def read_comments(
    connection: Connection,
    actor: Actor,
    *,
    task_id: int | None = None,
    project_id: int | None = None,
    computer: str | None = None,
    status: Sequence[Status] | None = None,
    tag: str | None = None,
    query: str | None = None,
    raw: bool = False,
    limit: int = -1,
) -> list[Comment]:
    parameters = filters(
        connection,
        actor,
        project_id=project_id,
        computer=computer,
        status=status,
        tag=tag,
        priority=None,
    )
    parameters.update(task_id=task_id, exclude_deleted=task_id is None and not status, limit=limit)
    if query is None:
        rows = QUERIES.comments(connection, **parameters)
        return [Comment(**dict(row)) async for row in rows]
    node = expression(query, raw=raw)
    if node is None:
        return []
    match, scan = candidates(connection, node, numbered=False)[1:]
    del parameters["limit"]
    rows = QUERIES.search_comments(connection, match=match, scan=scan, **parameters)
    found = rank(
        node,
        [Comment(**dict(row)) async for row in rows],
        lambda comment: Document(comment.id, (comment.body,), (1.0,), False, comment.created_at),
        limit,
    )
    return [replace(comment, snippet=snippet(comment.body, node)) for comment in found]


def filters(
    connection: Connection,
    actor: Actor,
    *,
    project_id: int | None,
    status: Sequence[Status] | None,
    tag: str | None,
    priority: Priority | None,
    computer: str | None = None,
) -> dict[str, Any]:
    return {
        "principal": actor.principal,
        "project_id": project_id,
        "computer": computer,
        "statuses": json.dumps([item.value for item in status]) if status else None,
        "tag": f"%,{tag.strip().lower()},%" if tag else None,
        "priority": RANKS[priority] if priority is not None else None,
    }


async def read_tasks(
    connection: Connection,
    actor: Actor,
    *,
    project_id: int | None = None,
    status: Sequence[Status] | None = None,
    tag: str | None = None,
    priority: Priority | None = None,
    computer: str | None = None,
    order: str = "backlog",
    limit: int = 50,
    offset: int = 0,
) -> list[Task]:
    if order not in {"backlog", "recent"}:
        raise KeyError(order)
    parameters = filters(
        connection,
        actor,
        project_id=project_id,
        status=status,
        tag=tag,
        priority=priority,
        computer=computer,
    )
    rows = QUERIES.tasks(connection, **parameters, ordering=order, limit=limit, offset=offset)
    return [to_task(row) async for row in rows]


async def count_tasks(
    connection: Connection,
    actor: Actor,
    *,
    project_id: int | None = None,
    status: Sequence[Status] | None = None,
    tag: str | None = None,
    priority: Priority | None = None,
    computer: str | None = None,
) -> int:
    parameters = filters(
        connection,
        actor,
        project_id=project_id,
        status=status,
        tag=tag,
        priority=priority,
        computer=computer,
    )
    row = await QUERIES.count_tasks(connection, **parameters)
    return int(row["found"]) if row else 0


async def search_tasks(
    connection: Connection,
    actor: Actor,
    query: str,
    *,
    project_id: int | None = None,
    status: Sequence[Status] | None = None,
    tag: str | None = None,
    computer: str | None = None,
    raw: bool = False,
    limit: int = 20,
) -> list[Task]:
    node = expression(query, raw=raw)
    if node is None:
        return []
    ids, match, scan = candidates(connection, node, numbered=True)
    parameters = filters(
        connection,
        actor,
        project_id=project_id,
        status=status,
        tag=tag,
        priority=None,
        computer=computer,
    )
    rows = QUERIES.search_tasks(
        connection,
        **parameters,
        match=match,
        scan=scan,
        ids=json.dumps(ids),
        exclude_deleted=status is None,
    )
    found = rank(
        node,
        [to_task(row) async for row in rows],
        lambda task: Document(
            task.id, (task.title, task.body, join_tags(task.tags)), WEIGHTS, True, task.updated_at
        ),
        limit,
    )
    return [replace(task, snippet=snippet(task.body, node)) for task in found]


#: BM25 weights of the title, the body and the tags.
WEIGHTS = (3.0, 1.0, 2.0)
#: BM25 weights of the slug, the name and the description of a project.
PROJECT_WEIGHTS = (3.0, 3.0, 1.0)


def expression(query: str, *, raw: bool) -> Node | None:
    """A quoted expression when `raw`, else plain words that must all match."""
    return parse(query) if raw else words(query)


def candidates(
    connection: Connection, node: Node, *, numbered: bool
) -> tuple[list[int], str | None, bool]:
    """Record numbers, and the arguments of the engine query that finds the other terms."""
    terms = positive(node)
    ids = [term.number for term in terms if numbered and term.number is not None]
    texts = [term.text for term in terms if not (numbered and term.number is not None)]
    match, scan = text_match(connection, texts)
    return ids, match, scan


async def read_tags(
    connection: Connection,
    actor: Actor,
    *,
    project_id: int | None = None,
    computer: str | None = None,
) -> list[str]:
    parameters = filters(
        connection,
        actor,
        project_id=project_id,
        status=None,
        tag=None,
        priority=None,
        computer=computer,
    )
    rows = QUERIES.tags(connection, **parameters)
    found: set[str] = set()
    async for row in rows:
        found.update(split_tags(row["tags"]))
    return sorted(found)


async def group(
    connection: Connection,
    actor: Actor,
    column: str,
    *,
    project_id: int | None = None,
    computer: str | None = None,
) -> dict[str, int]:
    if column not in {"status", "priority"}:
        raise ValueError("unsupported grouping column")
    parameters = filters(
        connection,
        actor,
        project_id=project_id,
        status=None,
        tag=None,
        priority=None,
        computer=computer,
    )
    rows = QUERIES.group_tasks(connection, column=column, **parameters)
    return {str(row["key"]): int(row["found"]) async for row in rows}


async def read_note(connection: Connection, actor: Actor, note_id: int) -> Note | None:
    row = await QUERIES.note(connection, note_id=note_id, principal=actor.principal)
    return to_note(row) if row else None


async def note_by_title(
    connection: Connection,
    actor: Actor,
    title: str,
    *,
    project_id: int,
    shared: bool | None = None,
    include_global: bool = False,
) -> Note | None:
    row = await QUERIES.note_by_title(
        connection,
        project_id=project_id,
        title=title,
        principal=actor.principal,
        shared=shared,
        include_global=include_global,
    )
    return to_note(row) if row else None


async def add_note(
    connection: Connection,
    actor: Actor,
    *,
    project_id: int,
    title: str,
    body: str = "",
    tags: Iterable[str] = (),
    shared: bool = False,
    global_scope: bool = False,
) -> Note:
    check_note(body)
    await require(connection, actor, project_id, role="editor")

    now = time.time()
    inserted_id = await QUERIES.add_note(
        connection,
        project_id=project_id,
        title=title,
        body=body,
        tags=join_tags(tags),
        shared=int(shared),
        global_scope=int(global_scope),
        created_at=now,
        updated_at=now,
        created_principal=actor.principal,
        created_computer=actor.computer or hostname(),
        updated_principal=actor.principal,
        updated_computer=actor.computer or hostname(),
    )
    created = await read_note(connection, actor, inserted_id or 0)
    assert created is not None, "the note just written is not there"
    return created


async def update_note(
    connection: Connection,
    actor: Actor,
    note_id: int,
    *,
    title: str | None = None,
    body: str | None = None,
    tags: Iterable[str] | None = None,
    shared: bool | None = None,
    global_scope: bool | None = None,
    project_id: int | None = None,
) -> Note | None:
    existing = await read_note(connection, actor, note_id)
    if existing is None:
        return None
    await require(connection, actor, existing.project_id, role="editor")
    if (
        shared is False
        and existing.shared
        and (existing.created_by is None or existing.created_by.principal != actor.principal)
    ):
        raise PermissionError("only the author can make a shared memory entry personal")
    if project_id is not None:
        await require(connection, actor, project_id, role="editor")
    changes: dict[str, Any] = {}
    if title is not None:
        changes["title"] = title
    if body is not None:
        check_note(body)
        changes["body"] = body
    if tags is not None:
        changes["tags"] = join_tags(tags)
    if shared is not None:
        changes["shared"] = int(shared)
    if global_scope is not None:
        changes["global_scope"] = int(global_scope)
    if project_id is not None:
        changes["project_id"] = project_id
    if changes:
        changes["updated_principal"] = actor.principal
        changes["updated_computer"] = actor.computer or hostname()
        changes["updated_at"] = time.time()

        await QUERIES.update_note(connection, note_id=note_id, changes=json.dumps(changes))
    return await read_note(connection, actor, note_id)


async def append_note(connection: Connection, actor: Actor, note_id: int, text: str) -> Note | None:
    """Add a paragraph at the end of a note.

    One statement writes the whole body, so the FTS triggers see the final text once. The
    result must fit `NOTE_LIMIT` like any other body; a note that would overflow is untouched.
    """
    existing = await read_note(connection, actor, note_id)
    if existing is None:
        return None
    await require(connection, actor, existing.project_id, role="editor")
    check_note(f"{existing.body}\n\n{text}" if existing.body else text)

    await QUERIES.append_note(
        connection,
        text=text,
        suffix=f"\n\n{text}",
        now=time.time(),
        principal=actor.principal,
        computer=actor.computer or hostname(),
        note_id=note_id,
    )
    return await read_note(connection, actor, note_id)


async def delete_note(connection: Connection, actor: Actor, note_id: int) -> bool:
    existing = await read_note(connection, actor, note_id)
    if existing is None:
        return False
    await require(connection, actor, existing.project_id, role="editor")

    removed = await QUERIES.delete_note(connection, note_id=note_id)
    return bool(removed)


def note_filters(
    connection: Connection,
    actor: Actor,
    *,
    project_id: int | None,
    tag: str | None,
    shared: bool | None,
    computer: str | None = None,
) -> dict[str, Any]:
    return {
        "principal": actor.principal,
        "project_id": project_id,
        "computer": computer,
        "shared": shared,
        "tag": f"%,{tag.strip().lower()},%" if tag else None,
    }


async def read_notes(
    connection: Connection,
    actor: Actor,
    *,
    project_id: int | None = None,
    tag: str | None = None,
    shared: bool | None = None,
    computer: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Note]:
    parameters = note_filters(
        connection, actor, project_id=project_id, tag=tag, shared=shared, computer=computer
    )
    rows = QUERIES.notes(connection, **parameters, limit=limit, offset=offset)
    return [to_note(row) async for row in rows]


async def count_notes(
    connection: Connection,
    actor: Actor,
    *,
    project_id: int | None = None,
    tag: str | None = None,
    shared: bool | None = None,
    computer: str | None = None,
) -> int:
    parameters = note_filters(
        connection, actor, project_id=project_id, tag=tag, shared=shared, computer=computer
    )
    row = await QUERIES.count_notes(connection, **parameters)
    return int(row["found"]) if row else 0


async def search_notes(
    connection: Connection,
    actor: Actor,
    query: str,
    *,
    project_id: int | None = None,
    tag: str | None = None,
    shared: bool | None = None,
    computer: str | None = None,
    raw: bool = False,
    limit: int = 20,
) -> list[Note]:
    node = expression(query, raw=raw)
    if node is None:
        return []
    match, scan = candidates(connection, node, numbered=False)[1:]
    parameters = note_filters(
        connection, actor, project_id=project_id, tag=tag, shared=shared, computer=computer
    )
    rows = QUERIES.search_notes(connection, **parameters, match=match, scan=scan)
    found = rank(
        node,
        [to_note(row) async for row in rows],
        lambda note: Document(
            note.id, (note.title, note.body, join_tags(note.tags)), WEIGHTS, False, note.updated_at
        ),
        limit,
    )
    return [replace(note, snippet=snippet(note.body, node)) for note in found]
