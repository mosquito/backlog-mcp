# backlog-mcp

A task tracker and a memory for AI agents over the Model Context Protocol (MCP). People use the
same data from the terminal and from a browser.

A project has many participants, and each of them works with agents. backlog-mcp keeps what
the agents did and why in one place, and its semantic search gives it to every agent of every
participant: an agent asks a question in its own words and gets the tasks that answer it. Share a
project with a group, or let the group own it, and every member of the group gets access.

```text
Anna:   Why are the sign-in rate limits kept in a database table?
        Redis is the usual choice.

Agent:  Michael built it this way in task #42. Redis was considered and
        rejected: the team does not run Redis in production and did not
        want to add a service for one feature.
```

Anna's agent never saw this code or Michael's conversation. It made one semantic search in the
backlog; the search matches meaning, not words, and runs on a model that ships with the package.
[How it works](https://mosquito.github.io/backlog-mcp/#how-it-works).

Documentation: https://mosquito.github.io/backlog-mcp/

## Install

```bash
uv tool install backlog-tiny-mcp
```

The package on PyPI is `backlog-tiny-mcp`; it installs two commands: `backlog` and
`backlog-mcp`. To run the server in Docker or Kubernetes, see
[Installation](https://mosquito.github.io/backlog-mcp/install.html).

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
