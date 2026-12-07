# Projects

Use owner/slug names. A connection can have project scope through `?project=` in HTTP
or `--project` on stdio. Pass project explicitly when no connection scope exists.
Local connections can resolve a registered working directory.
Board reads and registration never change connection scope.

Begin with `project_board(project=<absolute local path>)`. Verify principal and roots.
If the binding is missing or wrong, use project_list, including all_computers=true,
before registering an existing logical project with project_save(project, root).
Do not access paths belonging to another computer.
project_unbind(project, root) removes your own binding on this computer ("" for the
binding without a path); the project and other bindings stay. Remove stale bindings
instead of letting them pile up.

Projects are private until shared. Owners manage sharing and deletion;
editors change content; readers read. project_members shows roles and roots;
people are in `items`, groups in `groups`.

A group gives access to many people at once. project_share(project, principal=<group>)
gives every member of the group the group's project role; project_unshare removes it.
A person with direct and group access has the higher role. group_create makes you the
owner; group_list shows your groups and their members. Only group owners call
group_member_save and group_member_remove; any member may remove themselves.
A group keeps at least one owner. Group and user names share one namespace, and a
group name cannot sign in.

A group can own projects, named group/slug. project_save(root, name, owner=<group>)
creates a project in a group that you own. project_save(project, owner=<group or user>)
moves a project that you own to a group that you own, or to any user, who does not
confirm. The tool asks your user to confirm the move first; move a project only when the
user asked for it. After a transfer to a user the previous owner stays an editor. A member
leaves with project_unshare(project, principal=<self>). Ids, tasks, memory,
comments, links and roots stay; the old full name stops resolving, so update ?project=
and --project. Group owners own group projects; group editors and readers have those roles.
group_delete removes a group when its owner is its only member and it owns no projects;
its accesses to other projects go with it. It asks the user to confirm; call it only when
the user asked to delete that group.
Shared memory does not bypass membership. Archive to retain history.
Project deletion is irreversible and requires user confirmation.
