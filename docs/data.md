# Where the data lives

backlog-mcp keeps all data in one SQLite file or in one PostgreSQL database. It reads its
defaults from TOML config files, from the environment and from the command line.

## The database

One SQLite file holds every project, task, comment and note of every computer:

```text
$XDG_DATA_HOME/backlog-mcp/backlog.sqlite3
```

If `XDG_DATA_HOME` is unset, empty or a relative path, the base directory is
`~/.local/share`. The default file is then `~/.local/share/backlog-mcp/backlog.sqlite3`.

To use another file, give the global option `--database` (short form `-d`) or set
`BACKLOG_MCP_DATABASE`:

```bash
backlog --database ~/work/backlog.sqlite3 task list
BACKLOG_MCP_DATABASE=~/work/backlog.sqlite3 backlog mcp
```

The `database` key in a config file has the same effect. Give `--database` before the
command name, because it is a global option.

## PostgreSQL

Several backlog servers can share one PostgreSQL database, for example the nodes of a cluster
behind one load balancer. Install the `postgres` extra, which adds the psycopg driver:

```bash
uv tool install 'backlog-tiny-mcp[postgres]'
```

Then give a PostgreSQL URL as the database setting:

```bash
BACKLOG_MCP_DATABASE=postgresql://backlog:PASSWORD@db.example:5432/backlog backlog mcp --protocol http
```

A value that starts with `postgresql://` or `postgres://` selects PostgreSQL; any other value
is the path of a SQLite file. Without the extra, a PostgreSQL URL stops the start-up with a
message that names the extra. The logs show the URL without the password.

The database must be empty, or one that backlog-mcp has created. On the first start, the
server creates its tables; MCP sessions and notification events live in the same database.
Each server keeps the vector index for semantic search in memory. A write through one server
increments a change counter in the database, so the next search on another server reads the
change. A change made with SQL outside backlog-mcp does not increment the counter, and the
other servers do not see it in semantic search until they restart.

Quoted text search uses the `pg_trgm` and `unaccent` extensions. Both are trusted, so the
owner of the database creates them on the first start. If the role of backlog-mcp may not
create them, the start-up stops with a message; then a superuser runs once:

```sql
CREATE EXTENSION pg_trgm;
CREATE EXTENSION unaccent;
```

### PgBouncer

backlog-mcp works behind PgBouncer in session mode and in transaction mode. Each backlog-mcp
process keeps one connection to the database.

- **Session mode** (`pool_mode = session`): PgBouncer gives each client connection its own
  server connection for as long as the client stays connected. Set `default_pool_size` (or
  `pool_size` of the database) to at least the number of backlog-mcp processes that use the
  database. Otherwise a process waits for a free server connection and fails with
  `query_wait_timeout`.
- **Transaction mode** (`pool_mode = transaction`): use PgBouncer 1.22 or newer and set
  `max_prepared_statements` above zero, for example `max_prepared_statements = 200`. The
  psycopg driver prepares a statement that it runs often. With `max_prepared_statements = 0`,
  such a statement fails with `prepared statement "_pg3_0" already exists`. The bundled libpq
  of `psycopg[binary]` is recent enough for this.

backlog-mcp uses only transaction-level advisory locks and keeps no session state, so it
needs no other PgBouncer setting.

## Dump and restore

`backlog mcp db dump` writes every project, task, comment and note of the database as JSON
Lines; `backlog mcp db restore` reads such a file into a database. Both open the database of
`--database` directly, so no server needs to run. A file name that ends with `.gz` is gzip;
without `-o` or `-i`, the commands use stdout and stdin.

Copy a SQLite database into PostgreSQL:

```bash
backlog --database ~/.local/share/backlog-mcp/backlog.sqlite3 mcp db dump -o backlog.jsonl.gz
backlog --database postgresql://backlog:PASSWORD@db.example/backlog mcp db restore -i backlog.jsonl.gz
```

The records keep their ids, so links and `note #id` references stay valid. A restore runs in
one transaction. A record that the database already has with the same values is skipped, so
the same restore can run again. A record with the same key and other values stops the
restore, and the database stays as it was. MCP sessions and the search index are not in the
dump: the server makes them again.

## Config files

The `backlog` and `backlog-mcp` commands read these TOML files, in this order:

1. `/etc/backlog-mcp/config.toml`
2. `$XDG_CONFIG_HOME/backlog-mcp/config.toml`, or `~/.config/backlog-mcp/config.toml` if
   `XDG_CONFIG_HOME` is unset, empty or a relative path.
3. `./.backlog-mcp.toml` in the working directory.
4. The file that `--config FILE` names.

A missing file is skipped. A later file overrides the keys of an earlier file. The other keys
of the earlier file stay in effect, so `--config` adds a file and does not replace the list.

`--config` is accepted before the command name and after `mcp`. Thus
`backlog-mcp --config FILE` works as well as `backlog --config FILE mcp`.

The global options are top-level keys. The options of `backlog mcp` form the `[mcp]` table,
and its groups form the `[mcp.http]`, `[mcp.auth]` and `[mcp.auth.jwt]` tables:

```toml
computer = "laptop"
timeout = 60.0

[mcp]
protocol = "http"

[mcp.http]
listen = "127.0.0.1"
port = 3009
allowed_origin = ["https://backlog.example.com"]
```

The options of the other commands, such as `backlog task list`, are command-line only.

To make every `backlog` command use a remote server, see
[Always use a remote server](cli.md#always-use-a-remote-server).

## Precedence

Each option gets its value from the first source that sets it:

1. The command line.
2. The `BACKLOG_MCP_*` environment variable.
3. The config files, in the reverse of the order above: `--config` first, `/etc` last.
4. The built-in default.

For example, `BACKLOG_MCP_COMPUTER=desk backlog --computer laptop whoami` uses the name
`laptop`.

## Environment variable names

`backlog --help` and `backlog mcp --help` show the variable of each option as `[ENV: ...]`.
The rules are:

- The prefix is `BACKLOG_MCP_`, for the global options and for the `mcp` options alike.
- The rest is the attribute name in upper case. Options of a group add the group name:
  `--http-port` is `BACKLOG_MCP_HTTP_PORT`, and `--auth-jwt-issuer` is
  `BACKLOG_MCP_AUTH_JWT_ISSUER`.
- `--default-user` after `mcp` is the exception. Its variable is
  `BACKLOG_MCP_DEFAULT_USER_OVERRIDE`, because `BACKLOG_MCP_DEFAULT_USER` belongs to the
  global `--default-user`.

A list option takes a list literal in brackets:

```bash
BACKLOG_MCP_HTTP_ALLOWED_ORIGIN='["https://a.example", "https://b.example"]' backlog mcp
```

Do not separate list items with spaces. A plain string is read as a sequence of single
characters.

A boolean option takes a word such as `true`, `yes` or `1`; `false` or `0` turns it off:

```bash
BACKLOG_MCP_HTTP_NO_CONSOLE=true backlog mcp --protocol=http
```

## The computer name

A project is a directory tree on one computer. The computer name tells the computers apart when
one database, synced or served over HTTP, holds the projects of several of them.

The default name is the short host name: the part before the first dot, with characters other
than letters, digits, dots, dashes and underscores replaced by dashes. If no valid name
remains, the name is `localhost`.

Set the name in one of these places:

- the global option `--computer NAME`;
- the `BACKLOG_MCP_COMPUTER` environment variable;
- the `computer` key of a config file;
- for a client of an HTTP server, `?computer=NAME` in the endpoint URL. `--computer` takes
  precedence over the URL.

A name is one word of up to 63 characters. It starts with a letter or a digit and contains
only letters, digits, dots, dashes and underscores. `backlog whoami` shows the name in the
`principal` row as `user@computer`.

## Generate a config file

`--generate-config FILE` writes the effective options as a TOML config file and exits. `-`
prints the file to stdout instead:

```bash
backlog --generate-config -
backlog --computer laptop --generate-config ~/.config/backlog-mcp/config.toml
backlog mcp --protocol=http --http-port=3009 --generate-config ./.backlog-mcp.toml
```

The file contains the global options and the `[mcp]` tables. An option that is set is written
as an active key. That includes values from the command line before the flag, from the
environment and from the config files. Every other option is written as a commented-out
default with its help text. Options after `--generate-config` on the command line are not
read.

Options without a default, such as `database`, `computer`, `project` and `root`, appear in the
file only when they are set.

`backlog --generate-config` writes the `mcp` options with their config-file and environment
values. To include `mcp` options from the command line, give them after `mcp` and before the
flag, as in the third example.

```{warning}
A `--password`, `--token` or `--auth-jwt-pre-shared-key` value given before the flag lands in
the file in plain text. A `--auth-basic` account lands in the file as a bcrypt hash. The flag
does not restrict the file mode, so restrict it yourself, for example with `chmod 600`.
```
