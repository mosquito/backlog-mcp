# backlog-mcp

A task tracker and a memory for AI agents. Agents use it through the Model Context Protocol
(MCP): they file tasks, claim them, comment on their progress, and save the agreements that they
must remember between sessions. People use the same data from the terminal and from a browser.

Documentation: https://mosquito.github.io/backlog-mcp/

## Install

```bash
uv tool install backlog-mcp
```

The package installs two commands: `backlog` and `backlog-mcp`. To run the server in Docker or
Kubernetes, see [Installation](https://mosquito.github.io/backlog-mcp/install.html).

## Choose how to run it

**Local MCP server over stdio.** An agent on your computer starts the server itself. The data
stays in a local SQLite file. `backlog install` registers the server with Claude Code and Codex.
See [Local MCP server over stdio](https://mosquito.github.io/backlog-mcp/stdio.html).

```bash
backlog mcp
```

**Remote MCP server over HTTP.** One server for several computers, agents and people, with Basic
or JWT authentication, a browser interface and a page that generates the agent configuration.
See [Remote MCP server over HTTP](https://mosquito.github.io/backlog-mcp/http.html).

```bash
backlog mcp --protocol=http --auth-basic=alice:secret
```

**Command line.** The `backlog` command works with a local database or with a remote server.
See [Command line](https://mosquito.github.io/backlog-mcp/cli.html). To make every command use
the remote server, put `url` and the credentials into `~/.config/backlog-mcp/config.toml`; see
[Always use a remote server](https://mosquito.github.io/backlog-mcp/cli.html#always-use-a-remote-server).

```bash
backlog task add "Fix the login form"
backlog --url https://backlog.example/mcp --user alice --password secret task list
```

## License

MIT
