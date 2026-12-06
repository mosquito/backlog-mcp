"""Scope resolution: which project a call works on when nothing names one."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .auth import user_identity
from .computer import check, hostname
from .db import QUERIES, Connection, Database, IntegrityError, Transaction, connect
from .models import (
    Actor,
    Origin,
)
from .names import owner_name, project_name
from .records import (
    Project,
    ProjectContents,
    ProjectRoot,
    Unset,
    to_project,
)

log = logging.getLogger(__name__)

#: A directory holding one of these is the root of a checkout, and so of a project.
MARKERS = (".git", ".hg", ".svn", ".jj")


class UnknownProject(LookupError):
    """A project or a computer was named and there is no such thing."""


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "project"


def checkout_root(path: Path) -> Path:
    """The nearest ancestor that looks like a checkout, else `path` itself."""
    for candidate in (path, *path.parents):
        if any((candidate / marker).exists() for marker in MARKERS):
            return candidate
    return path


@dataclass(frozen=True, slots=True)
class Reach:
    """What a listing covers: one project, every project of one computer, or every project."""

    project: Project | None = None
    computer: str | None = None

    @property
    def project_id(self) -> int | None:
        return self.project.id if self.project else None

    @property
    def slug(self) -> str | None:
        return self.project.full_name if self.project else None

    @property
    def scope_computer(self) -> str | None:
        """The named computer the listing covers, absent for a whole logical project."""
        return self.computer

    @property
    def label(self) -> str:
        """The scope as a phrase, for titles."""
        if self.project:
            return self.project.full_name
        if self.computer:
            return f"every project on {self.computer}"
        return "every project on every computer"


class Backlog:
    """The database and one working directory, as the tools see them.

    Every handler asks this object which project it is working on. Resolution order:
    the project named on the command line or in the URL, then the deepest registered project of
    this computer containing the working directory, then a project created for it. Nothing else
    chooses: no pin and no remembered choice, so two clients never redirect each other.
    """

    def __init__(
        self,
        database: Database | Path | str,
        *,
        principal: str = "local",
        cwd: Path | str | None = None,
        project: str | None = None,
        computer: str | None = None,
    ) -> None:
        self.auth_type: Literal["agent", "basic", "jwt", "none"] = "none"
        self.database = database if isinstance(database, Database) else connect(database)
        self.principal = principal
        self.cwd = Path(cwd).expanduser().resolve() if cwd else Path.cwd().resolve()
        #: Named by `--project`, and so fixed for the life of the process.
        self.named = project or None
        self.computer = check(computer) if computer else hostname()
        #: True for a view of another computer: its directories are not here, so nothing is
        #: read from the file system and nothing is registered from `cwd`.
        self.remote = False

    def view(
        self,
        *,
        computer: str | None = None,
        project: str | None = None,
        principal: str | None = None,
    ) -> Backlog:
        """The same database, seen from a computer, with a project fixed when given.

        One HTTP server answers for several computers: each request gets its own view.
        """
        seen = Backlog(
            self.database,
            principal=principal or self.principal,
            cwd=self.cwd,
            project=project or self.named,
            computer=computer or self.computer,
        )
        seen.auth_type = self.auth_type
        seen.remote = seen.computer != self.computer
        return seen

    @property
    def actor(self) -> Actor:
        return Actor(principal=self.principal, computer=self.computer)

    @property
    def transaction(self) -> Transaction:
        assert self.database.transaction is not None, "database is not open"
        return self.database.transaction

    async def open(self) -> Connection:
        return await self.database.open(self.principal)

    async def close(self) -> None:
        await self.database.close()

    def absolute(self, path: Path | str) -> Path:
        """A path as given, made canonical against the working directory.

        A path on another computer is only normalized: it must be absolute, and this file system
        knows nothing about it.
        """
        found = Path(path)
        if self.remote:
            if not found.is_absolute():
                raise ValueError(
                    f"{str(path)!r} is relative: give an absolute path on {self.computer!r}"
                )
            return Path(os.path.normpath(found))
        found = found.expanduser()
        if not found.is_absolute():
            found = self.cwd / found
        return found.resolve()

    async def current(self) -> tuple[Project, Origin]:
        """The project the tools work on, and why that one. Raises when there is none."""
        return await self.decide()

    async def decide(self) -> tuple[Project, Origin]:
        project, origin = await self.choose()
        if project is None:
            raise UnknownProject(
                f"no project chosen on computer {self.computer!r}: pass project=<slug> to the "
                "tool, or add project=<slug> to the URL"
            )
        return project, origin

    async def choose(self) -> tuple[Project | None, Origin]:
        """The project the tools work on, or `None` with `Origin.NONE` when nothing chose one.

        Only a view of another computer ends with no project: this computer always has the
        working directory to fall back on.
        """
        connection = await self.open()
        if self.named:
            return await self.lookup(self.named), Origin.ARGUMENT
        if self.remote:
            return None, Origin.NONE
        found = await project_for_path(connection, self.actor, self.cwd, computer=self.computer)
        if found is not None:
            return found, Origin.DIRECTORY
        return await self.create(checkout_root(self.cwd)), Origin.CREATED

    async def scope(self) -> tuple[Project | None, Origin]:
        """Like `current`, with no project as a state to report, not an error."""
        return await self.choose()

    async def lookup(self, reference: str) -> Project:
        """Resolve an owner/slug name, unique short slug, #id, or explicit filesystem path."""
        connection = await self.open()
        found = (
            await read_project(connection, self.actor, int(reference[1:]))
            if reference.startswith("#") and reference[1:].isdigit()
            else await project_by_slug(connection, self.actor, reference)
        )
        if found is not None:
            return found
        if reference.startswith((".", "/", "~")):
            path = self.absolute(reference)
            found = await project_by_root(connection, self.actor, path, computer=self.computer)
            if found is None:
                found = await project_for_path(connection, self.actor, path, computer=self.computer)
            if found is not None:
                return found
        raise UnknownProject(
            f"no project {reference!r}: name a registered slug, or a path inside the project"
        )

    async def resolve(self, reference: str | None) -> Project:
        """The named project, or the current one when nothing is named."""
        if reference:
            return await self.lookup(reference)
        project, _ = await self.current()
        return project

    async def reach(
        self,
        project: str | None = None,
        *,
        all_projects: bool = False,
        computer: str | None = None,
        all_computers: bool = False,
    ) -> Reach:
        """What a listing covers. A named project narrows a computer scope.

        `all_computers` covers everything, `computer` every project of that computer,
        `all_projects` every project of this computer, and `project` one project, else the
        current one. A computer nobody registered a project on is `UnknownProject`.
        """
        connection = await self.open()
        if all_computers:
            return Reach()
        if project:
            selected = await self.resolve(project)
            name = check(computer) if computer else None
            if name and not any(root.computer == name for root in selected.roots):
                raise UnknownProject(f"project {selected.slug!r} has no binding on {name!r}")
            return Reach(project=selected, computer=name)
        if computer:
            name = check(computer)
            known = await computers(connection, self.actor)
            if name not in known and name != self.computer:
                raise UnknownProject(
                    f"no computer {name!r}: known computers are {', '.join(known) or 'none'}"
                )
            return Reach(computer=name)
        if all_projects:
            return Reach(computer=self.computer)
        return Reach(project=await self.resolve(project))

    async def free_slug(self, wanted: str, group: str | None = None) -> str:
        connection = await self.open()
        if group is None:
            taken = set(await slugs(connection, self.actor, owned=True))
        else:
            taken = {row["slug"] async for row in QUERIES.owned_slugs(connection, principal=group)}
        if wanted not in taken:
            return wanted
        for suffix in range(2, len(taken) + 3):
            candidate = f"{wanted}-{suffix}"
            if candidate not in taken:
                return candidate
        raise AssertionError("every candidate slug was taken")

    async def create(
        self,
        root: Path | str,
        *,
        name: str | None = None,
        description: str = "",
        group: str | None = None,
    ) -> Project:
        """Register a directory of this computer as a project, or return the project it has.

        The directory must exist. A view of another computer cannot check that and takes the
        path as given.
        """
        from .embeddings import enqueue

        connection = await self.open()
        if str(root) == "":
            label = name or "project"
            slug = await self.free_slug(slugify(label), group)
            async with self.transaction:
                created = await add_project(
                    connection,
                    self.actor,
                    slug=slug,
                    name=label,
                    root="",
                    computer=self.computer,
                    description=description,
                    group=group,
                )
            enqueue(self, created)
            return created
        path = self.absolute(root)
        existing = await project_by_root(connection, self.actor, path, computer=self.computer)
        if existing is not None:
            return existing
        if not self.remote and not path.is_dir():
            raise ValueError(f"no such directory on {self.computer!r}: {path}")
        label = name or path.name or "project"
        slug = await self.free_slug(slugify(label), group)
        async with self.transaction:
            created = await add_project(
                connection,
                self.actor,
                slug=slug,
                name=label,
                root=path,
                computer=self.computer,
                description=description,
                group=group,
            )
        enqueue(self, created)
        log.info("registered project %s at %s on %s", created.slug, path, self.computer)
        return created

    async def existing(
        self, connection: Connection, reference: str | None, root: Path | str | None
    ) -> Project | None:
        """The project that `save` with these arguments updates, or None when it creates one.

        This writes nothing.
        """
        if reference:
            return await self.lookup(reference)
        if root is not None or self.remote:
            return None
        return await project_by_root(
            connection, self.actor, self.absolute(self.cwd), computer=self.computer
        )

    async def save(
        self,
        connection: Connection,
        transaction: Transaction,
        *,
        reference: str | None = None,
        root: Path | str | None = None,
        name: str | None = None,
        description: str | None = None,
        archived: bool | None = None,
        preferred_language: str | None | Unset = Unset.VALUE,
        owner: str | None = None,
    ) -> Project:
        """Register a project, or update the one named. Defaults to the working directory.

        With `owner`, a new project belongs to that owner, and an existing one moves to it.
        The owner is the actor or a group that the actor owns.
        """
        from .embeddings import enqueue

        if owner is not None:
            owner = user_identity(owner)
        owner_kind = (
            await QUERIES.principal_kind(connection, identity=owner) if owner is not None else None
        )
        # Check the owner before a new project is written.
        if owner is not None and owner_kind is None:
            raise LookupError(f"no user or group {owner!r}")
        # A new project belongs to the actor or to a group; another user gets only a transfer.
        if owner_kind == "user" and owner != self.actor.principal and not reference:
            raise PermissionError(
                "a new project belongs to you or to a group that you own; "
                "give an existing project to another user"
            )
        group = owner if owner_kind == "group" else None

        match reference, root:
            case None | "", None:
                if self.remote:
                    raise ValueError(
                        f"on computer {self.computer!r} name the project, or give its root"
                    )
                #: Nothing named: the working directory, registered if it is new.
                path = self.absolute(self.cwd)
                found = await project_by_root(connection, self.actor, path, computer=self.computer)
                if found is None:
                    found = await self.create(checkout_root(path), group=group)
                project = found
            case None | "", (str() | Path()) as directory:
                project = await self.create(
                    directory, name=name, description=description or "", group=group
                )
            case str() as named, (str() | Path()) as directory:
                project = await self.lookup(named)
                root_text = str(directory)
                if root_text:
                    path = self.absolute(directory)
                    if not self.remote and not path.is_dir():
                        raise ValueError(f"no such directory on {self.computer!r}: {path}")
                    async with transaction:
                        project = await add_root(
                            connection, self.actor, project.id, computer=self.computer, root=path
                        )
                else:
                    async with transaction:
                        project = await add_root(
                            connection, self.actor, project.id, computer=self.computer, root=""
                        )
            case str() as named, None:
                project = await self.lookup(named)
        async with transaction:
            # Update first: after a move to another user, the actor may have no access.
            updated = await update_project(
                connection,
                self.actor,
                project.id,
                name=name,
                description=description,
                archived=archived,
                preferred_language=preferred_language,
            )
            if owner is not None:
                await move_project(connection, self.actor, project.id, owner)
                updated = await read_project(connection, self.actor, project.id)
                if updated is None:
                    # The actor gave the project away: report it as the new owner sees it,
                    # without the bindings and the role of that owner.
                    updated = await read_project(
                        connection, Actor(principal=owner, computer=self.computer), project.id
                    )
                    assert updated is not None, "the new owner has access to the project"
                    updated.roots = []
                    updated.role = "none"
        assert updated is not None, "the project just updated is gone"
        enqueue(self, updated)
        return updated

    async def delete(
        self, project: Project, connection: Connection, transaction: Transaction
    ) -> ProjectContents:
        """Delete a project for good: its roots, tasks and notes.

        The project fixed for this process by `--project` or the URL stays, because every later
        call would fail to find it.
        """
        if self.named and (await self.lookup(self.named)).id == project.id:
            raise ValueError(
                f"project {project.slug!r} is fixed for this client; delete it from another one"
            )
        from .embeddings import invalidate

        contents = await project_contents(connection, self.actor, project.id)
        async with transaction:
            await delete_project(connection, self.actor, project.id)
        invalidate(self)
        log.info(
            "deleted project %s with %d tasks and %d notes",
            project.slug,
            contents.tasks,
            contents.notes,
        )
        return contents


__all__ = ["MARKERS", "Backlog", "Reach", "UnknownProject", "checkout_root", "slugify"]


async def register(connection: Connection, actor: Actor, identity: str, name: str) -> None:
    """Record an account that signed in. A group name never signs in."""
    await QUERIES.register_principal(
        connection, identity=identity, handle=owner_name(identity), name=name
    )
    if await QUERIES.principal_kind(connection, identity=identity) == "group":
        raise PermissionError(f"{identity!r} is a group: a group cannot sign in")


ROLES = ("owner", "editor", "reader")


async def create_group(connection: Connection, actor: Actor, name: str) -> str:
    """Create a group; the creator becomes its owner. Return the group identity.

    Groups and users share one namespace, so the name of a user cannot become a group.
    """
    identity = user_identity(name)
    if await QUERIES.principal_kind(connection, identity=identity) is not None:
        raise ValueError(f"the name {name!r} is taken by a user or a group")
    try:
        await QUERIES.add_group(
            connection, identity=identity, handle=owner_name(identity), name=name
        )
    except IntegrityError as error:
        raise ValueError(f"the name {name!r} is taken by a user or a group") from error
    await QUERIES.save_group_member(
        connection, group_identity=identity, principal=actor.principal, role="owner"
    )
    return identity


async def require_group(
    connection: Connection, actor: Actor, group: str, *, role: str = "reader"
) -> str:
    """The role of the actor in a group; an error when the role is lower than `role`."""
    if await QUERIES.principal_kind(connection, identity=group) != "group":
        raise LookupError(f"no group {group!r}")
    actual = await QUERIES.group_role(connection, group_identity=group, principal=actor.principal)
    if actual is None:
        raise LookupError(f"no group {group!r}")
    if ROLES.index(actual) > ROLES.index(role):
        raise PermissionError(f"group {group!r} requires {role} access")
    return str(actual)


async def save_group_member(
    connection: Connection, actor: Actor, group: str, principal: str, role: str
) -> None:
    """Add a person to a group or change their role. Only group owners may do it."""
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    await require_group(connection, actor, group, role="owner")
    if await QUERIES.principal_kind(connection, identity=principal) != "user":
        raise LookupError(f"no user {principal!r}")
    current = await QUERIES.group_role(connection, group_identity=group, principal=principal)
    if current == "owner" and role != "owner":
        await keep_an_owner(connection, group)
    await QUERIES.save_group_member(
        connection, group_identity=group, principal=principal, role=role
    )


async def remove_group_member(
    connection: Connection, actor: Actor, group: str, principal: str
) -> bool:
    """Remove a person from a group. Owners remove anyone; a member may leave."""
    if principal != actor.principal:
        await require_group(connection, actor, group, role="owner")
    current = await QUERIES.group_role(connection, group_identity=group, principal=principal)
    if current is None:
        return False
    if current == "owner":
        await keep_an_owner(connection, group)
    await QUERIES.delete_group_member(connection, group_identity=group, principal=principal)
    return True


async def groups(connection: Connection, actor: Actor) -> list[dict[str, Any]]:
    """The groups of the actor, each with its members and its projects."""
    found = []
    async for row in QUERIES.groups_of(connection, principal=actor.principal):
        found.append(dict(row))
    for group in found:
        group["members"] = [
            dict(row)
            async for row in QUERIES.group_members(connection, group_identity=group["identity"])
        ]
        group["projects"] = [
            dict(row)
            async for row in QUERIES.group_projects(connection, group_identity=group["identity"])
        ]
    return found


async def move_project(connection: Connection, actor: Actor, project_id: int, owner: str) -> None:
    """Give a project to a new owner: a group that the actor owns, or any user.

    The actor must own the project; the receiver does not confirm. On a transfer to another
    user, the previous direct owners become editors; on other moves they lose the direct
    membership. A group gives the owner role to its owners; a user owner gets a direct owner
    membership.
    Other members, roots, tasks, notes, comments and links stay.
    """
    kind = await check_move(connection, actor, project_id, owner)
    row = await QUERIES.project(connection, project_id=project_id, principal=actor.principal)
    assert row is not None, "the actor has access to the project"
    if row["owner"] == owner:
        return
    taken = f"{owner!r} already has a project {row['slug']!r}"
    try:
        await QUERIES.move_project(connection, project_id=project_id, owner=owner, now=time.time())
    except IntegrityError as error:
        raise ValueError(taken) from error
    if kind == "user" and owner != actor.principal:
        # A transfer: the previous direct owners stay editors and can leave by themselves.
        await QUERIES.demote_owner_members(connection, project_id=project_id)
    else:
        await QUERIES.delete_owner_members(connection, project_id=project_id)
    if kind == "user":
        await QUERIES.save_member(connection, project_id=project_id, principal=owner, role="owner")


async def check_move(connection: Connection, actor: Actor, project_id: int, owner: str) -> str:
    """Raise when `move_project` would refuse; return the kind of the new owner.

    This writes nothing.
    """
    await require(connection, actor, project_id, role="owner")
    kind = await QUERIES.principal_kind(connection, identity=owner)
    if kind == "group":
        await require_group(connection, actor, owner, role="owner")
    elif kind is None:
        raise LookupError(f"no user or group {owner!r}")
    row = await QUERIES.project(connection, project_id=project_id, principal=actor.principal)
    assert row is not None, "the actor has access to the project"
    if row["owner"] != owner and row["slug"] in {
        item["slug"] async for item in QUERIES.owned_slugs(connection, principal=owner)
    }:
        raise ValueError(f"{owner!r} already has a project {row['slug']!r}")
    return str(kind)


async def delete_group(connection: Connection, actor: Actor, group: str) -> None:
    """Delete a group. Only its owner can do it, as its single member.

    A group that owns projects stays; the error names the projects to move out first.
    The accesses of the group to other projects go with it.
    """
    await check_group_deletion(connection, actor, group)
    await QUERIES.delete_principal_members(connection, principal=group)
    await QUERIES.delete_group(connection, identity=group)


async def check_group_deletion(connection: Connection, actor: Actor, group: str) -> None:
    """Raise when `delete_group` would refuse. This writes nothing."""
    await require_group(connection, actor, group, role="owner")
    members = [row async for row in QUERIES.group_members(connection, group_identity=group)]
    if len(members) > 1:
        raise ValueError(
            f"group {group!r} has {len(members) - 1} other member(s); remove them first"
        )
    owned = [row["slug"] async for row in QUERIES.owned_slugs(connection, principal=group)]
    if owned:
        names = ", ".join(project_name(group, slug) for slug in sorted(owned))
        raise ValueError(f"group {group!r} owns projects; move them out first: {names}")


async def keep_an_owner(connection: Connection, group: str) -> None:
    if await QUERIES.count_group_owners(connection, group_identity=group) <= 1:
        raise ValueError(f"group {group!r} must keep at least one owner")


async def require(
    connection: Connection, actor: Actor, project_id: int, *, role: str = "reader"
) -> str:
    row = await QUERIES.membership(connection, project_id=project_id, principal=actor.principal)
    if row is None:
        raise LookupError(f"no project #{project_id}")
    actual = str(row["role"])
    if role == "owner" and actual != "owner" or role == "editor" and actual == "reader":
        raise PermissionError(f"project #{project_id} requires {role} access")
    return actual


async def members(connection: Connection, actor: Actor, project_id: int) -> list[dict[str, str]]:
    await require(connection, actor, project_id)
    return [dict(row) async for row in QUERIES.members(connection, project_id=project_id)]


async def share(
    connection: Connection, actor: Actor, project_id: int, principal: str, role: str
) -> None:
    await require(connection, actor, project_id, role="owner")
    if role not in {"reader", "editor"}:
        raise ValueError("membership role must be reader or editor")

    if await QUERIES.principal(connection, identity=principal) is None:
        raise LookupError("unknown principal; use a registered user or a group name")
    current = await QUERIES.membership(connection, project_id=project_id, principal=principal)
    if current and current["role"] == "owner":
        raise ValueError("the project owner cannot be changed")
    await QUERIES.save_member(connection, project_id=project_id, principal=principal, role=role)


async def unshare(connection: Connection, actor: Actor, project_id: int, principal: str) -> bool:
    """Remove the direct membership of a user or a group. The owner removes anyone; a member
    removes their own membership (leaves the project).

    Access through a group that owns the project or that is a member stays.
    Return False when the principal is not a direct member.
    """
    await require(
        connection, actor, project_id, role="reader" if principal == actor.principal else "owner"
    )
    rows = [row async for row in QUERIES.members(connection, project_id=project_id)]
    current = next((row for row in rows if row["principal"] == principal), None)
    if current is None:
        return False
    if current["role"] == "owner":
        raise ValueError("the project owner cannot be removed")
    await QUERIES.delete_member(connection, project_id=project_id, principal=principal)
    return True


async def attach_roots(
    connection: Connection, actor: Actor, projects: list[Project]
) -> list[Project]:
    if not projects:
        return projects
    rows = QUERIES.project_roots(
        connection, ids=json.dumps([p.id for p in projects]), principal=actor.principal
    )
    by_id: dict[int, list[ProjectRoot]] = {project.id: [] for project in projects}
    async for row in rows:
        by_id[row["project_id"]].append(ProjectRoot(row["computer"], row["root"]))
    for project in projects:
        project.roots = by_id[project.id]
        project.role = await require(connection, actor, project.id)
    return projects


async def roots(connection: Connection, actor: Actor, project_id: int) -> list[ProjectRoot]:
    project = await read_project(connection, actor, project_id)
    return project.roots if project else []


async def read_project(connection: Connection, actor: Actor, project_id: int) -> Project | None:
    row = await QUERIES.project(connection, project_id=project_id, principal=actor.principal)
    return (await attach_roots(connection, actor, [to_project(row)]))[0] if row else None


async def project_by_slug(connection: Connection, actor: Actor, slug: str) -> Project | None:
    handle, local_slug = slug.split("/", 1) if "/" in slug else (None, slug)
    rows = [
        row
        async for row in QUERIES.project_by_slug(
            connection, handle=handle, slug=local_slug, principal=actor.principal
        )
    ]
    if len(rows) > 1:
        references = ", ".join(project_name(row["owner"], row["slug"]) for row in rows)
        raise ValueError(f"ambiguous project {slug!r}; use its full name: {references}")
    return (await attach_roots(connection, actor, [to_project(rows[0])]))[0] if rows else None


async def project_by_root(
    connection: Connection, actor: Actor, root: Path | str, *, computer: str
) -> Project | None:
    row = await QUERIES.project_by_root(
        connection, computer=computer, root=str(root), principal=actor.principal
    )
    return (await attach_roots(connection, actor, [to_project(row)]))[0] if row else None


async def project_for_path(
    connection: Connection, actor: Actor, path: Path, *, computer: str
) -> Project | None:
    candidates = [str(path), *(str(parent) for parent in path.parents)]
    rows = QUERIES.projects_for_paths(
        connection,
        computer=computer,
        paths=json.dumps(candidates),
        principal=actor.principal,
    )
    found = await attach_roots(connection, actor, [to_project(row) async for row in rows])
    return (
        max(
            found,
            key=lambda item: max(
                len(root.root) for root in item.roots if root.computer == computer
            ),
        )
        if found
        else None
    )


async def read_projects(
    connection: Connection,
    actor: Actor,
    *,
    archived: bool = False,
    computer: str | None = None,
) -> list[Project]:
    rows = QUERIES.projects(
        connection, archived=archived, computer=computer, principal=actor.principal
    )
    return await attach_roots(connection, actor, [to_project(row) async for row in rows])


async def computers(connection: Connection, actor: Actor) -> list[str]:
    return [
        row["computer"] async for row in QUERIES.computers(connection, principal=actor.principal)
    ]


async def slugs(connection: Connection, actor: Actor, *, owned: bool = False) -> list[str]:
    if owned:
        return [
            row["slug"] async for row in QUERIES.owned_slugs(connection, principal=actor.principal)
        ]
    return sorted(
        project.full_name for project in await read_projects(connection, actor, archived=True)
    )


async def add_project(
    connection: Connection,
    actor: Actor,
    *,
    slug: str,
    name: str,
    root: Path | str,
    computer: str,
    description: str = "",
    preferred_language: str | None = None,
    group: str | None = None,
) -> Project:
    """Create a project. With `group`, the group owns it and the actor must own the group.

    The creator of a group project gets no direct membership: the group gives the role.
    """
    if group is not None:
        await require_group(connection, actor, group, role="owner")
    now = time.time()
    inserted_id = await QUERIES.add_project(
        connection,
        slug=slug,
        name=name,
        description=description,
        preferred_language=preferred_language,
        created_at=now,
        updated_at=now,
        owner=group or actor.principal,
        created_principal=actor.principal,
        created_computer=actor.computer or hostname(),
        updated_principal=actor.principal,
        updated_computer=actor.computer or hostname(),
    )
    if group is None:
        await QUERIES.save_member(
            connection, project_id=inserted_id, principal=actor.principal, role="owner"
        )
    await QUERIES.add_root(
        connection,
        project_id=inserted_id,
        principal=actor.principal,
        computer=computer,
        root=str(root),
    )
    created = await read_project(connection, actor, inserted_id or 0)
    assert created is not None, "the project just written is not there"
    return created


async def add_root(
    connection: Connection,
    actor: Actor,
    project_id: int,
    *,
    computer: str,
    root: Path | str,
) -> Project:
    """Bind a project to one location; non-empty paths belong to only one project."""
    await require(connection, actor, project_id)

    existing = await QUERIES.existing_root(
        connection,
        project_id=project_id,
        principal=actor.principal,
        computer=computer,
        root=str(root),
    )
    if existing is not None:
        project = await read_project(connection, actor, project_id)
        assert project is not None
        return project
    try:
        await QUERIES.add_root(
            connection,
            project_id=project_id,
            principal=actor.principal,
            computer=computer,
            root=str(root),
        )
    except IntegrityError as error:
        raise ValueError(f"path {root!s} on {computer!r} is already registered") from error
    project = await read_project(connection, actor, project_id)
    assert project is not None, "the project just updated is gone"
    return project


async def remove_root(
    connection: Connection,
    actor: Actor,
    project_id: int,
    *,
    computer: str,
    root: Path | str,
) -> Project:
    """Remove a binding of the actor on one computer. The project, its data and the bindings of
    other people and computers stay. The last binding can go too.
    """
    await require(connection, actor, project_id)
    found = await QUERIES.existing_root(
        connection,
        project_id=project_id,
        principal=actor.principal,
        computer=computer,
        root=str(root),
    )
    if found is None:
        shown = str(root) or "the empty root"
        raise LookupError(f"you have no binding {shown!r} on {computer!r} for this project")
    await QUERIES.delete_root(
        connection,
        project_id=project_id,
        principal=actor.principal,
        computer=computer,
        root=str(root),
    )
    project = await read_project(connection, actor, project_id)
    assert project is not None, "the project just updated is gone"
    return project


async def project_contents(
    connection: Connection, actor: Actor, project_id: int
) -> ProjectContents:
    await require(connection, actor, project_id)
    row = await QUERIES.project_contents(connection, project_id=project_id)
    assert row is not None
    return ProjectContents(row["tasks"], row["notes"], row["shared_notes"])


async def delete_project(connection: Connection, actor: Actor, project_id: int) -> bool:

    if await read_project(connection, actor, project_id) is None:
        return False
    await require(connection, actor, project_id, role="owner")
    await QUERIES.delete_project_tasks(connection, project_id=project_id)
    await QUERIES.delete_project_notes(connection, project_id=project_id)
    await QUERIES.delete_project_project_roots(connection, project_id=project_id)
    removed = await QUERIES.delete_project(connection, project_id=project_id)
    return bool(removed)


async def update_project(
    connection: Connection,
    actor: Actor,
    project_id: int,
    *,
    name: str | None = None,
    description: str | None = None,
    archived: bool | None = None,
    slug: str | None = None,
    preferred_language: str | None | Unset = Unset.VALUE,
) -> Project | None:
    changes: dict[str, Any] = {}
    if name is not None:
        changes["name"] = name
    if description is not None:
        changes["description"] = description
    if archived is not None:
        changes["archived"] = int(archived)
    if slug is not None:
        changes["slug"] = slug
    if preferred_language is not Unset.VALUE:
        changes["preferred_language"] = preferred_language
    if changes:
        await require(connection, actor, project_id, role="editor")
        changes["updated_principal"] = actor.principal
        changes["updated_computer"] = actor.computer or hostname()
        changes["updated_at"] = time.time()

        await QUERIES.update_project(connection, project_id=project_id, changes=json.dumps(changes))
    return await read_project(connection, actor, project_id)
