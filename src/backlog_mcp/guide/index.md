# Backlog guide

- [workflow](backlog://guide/workflow): entry point, task lifecycle and verification.
- [tasks](backlog://guide/tasks): statuses, relations, assignments and CAS.
- [memory](backlog://guide/memory): lasting agreements and corrections.
- [search](backlog://guide/search): text, vector and mixed queries with examples.
- [projects](backlog://guide/projects): connection scope, roots and sharing.

Read these URIs with `resources/read`, or `mcp_resources_read(uri=...)` in tool mode.
Use `resources/list` and `resources/templates/list`, or `mcp_resources_list`, to find URIs.
For HTTP clients without native resource access, add `resources=tool` to the MCP URL.

Use `code_mode` to combine several calls in one Python program, or to return only part of a
large result. Read `code-mode://guide` first. A tool that asks the user to confirm cannot
ask inside a program; call that tool directly.
