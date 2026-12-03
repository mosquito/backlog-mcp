# backlog-mcp

backlog-mcp is a task tracker and a memory for AI agents. Agents use it through the Model
Context Protocol (MCP): they file tasks, claim them, comment on their progress, and save the
agreements that they must remember between sessions. People use the same data from a terminal
and from a browser.

## Choose how to run it

First [install](install.md) the package, or run the server in Docker or Kubernetes.

1. [Local MCP server over stdio](stdio.md): an agent on your computer starts the server itself.
   The data stays in a local SQLite file.
2. [Remote MCP server over HTTP](http.md): one server for several computers, agents and
   people, with authentication.
3. [Command line](cli.md): the `backlog` command works with a local or a remote server.
   To make it always use a remote server, see
   [Always use a remote server](cli.md#always-use-a-remote-server).

```{toctree}
:maxdepth: 2
:caption: Scenarios

install
stdio
http
cli
cli-reference
```

```{toctree}
:maxdepth: 2
:caption: Reference

browser
data
development
```
