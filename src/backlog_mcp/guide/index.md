# Backlog guide

- [workflow](backlog://guide/workflow): entry point, task lifecycle and verification.
- [tasks](backlog://guide/tasks): statuses, relations, assignments and CAS.
- [memory](backlog://guide/memory): lasting agreements and corrections.
- [search](backlog://guide/search): text, vector and mixed queries with examples.
- [projects](backlog://guide/projects): connection scope, roots and sharing.

Read these URIs with `resources/read`, or `mcp_resources_read(uri=...)` in tool mode.
Use `resources/list` and `resources/templates/list`, or `mcp_resources_list`, to find URIs.
For HTTP clients without native resource access, add `resources=tool` to the MCP URL.

An argument that addresses an object has the name of its kind: `project`, `task`, `memory`
or `group`. `task` and `memory` take the numeric id.

`task_list`, `task_assigned`, `memory_list`, `project_list` and `search` return one page:
`items` and `nextCursor`. When `nextCursor` is a string, send it as `cursor` with the same
arguments to read the next page. `limit` sets the size of a page. In a `code_mode` program, a
call of one of these tools gives a cursor: `await cursor.next()` reads one page and
`await cursor.fetch_all()` reads all remaining items as one list.

When `code_mode` is listed, always use it for batch operations: read or change several tasks,
memory entries or links in one `code_mode` program, not in a chain of separate calls. One
program reads the board, the memory entries and the tasks of a step, or writes several tasks
and their links, and returns only the fields that you need. Call a tool directly only when one
call is enough. Read `code-mode://guide` first. A tool inside a program can ask the user to
confirm; the answer resumes the program.
