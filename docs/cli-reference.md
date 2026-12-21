# Command reference

This page lists the commands of `backlog`. [Command line](cli.md) explains how to connect the
command to a server and how to register a project. `backlog --help` and `backlog GROUP
COMMAND --help` print the same options with their environment variables.

## Command structure

```text
backlog [GLOBAL OPTIONS] GROUP [COMMAND] [OPTIONS] [ARGUMENTS]
```

Global options go before the group. Command options go after the command. Every group and
every command has a short alias, shown in parentheses in `--help`. For example,
`backlog ta sh 1` is `backlog task show 1`.

| Group or command | Alias | Purpose |
| --- | --- | --- |
| `task` | `ta` | Manage tasks, links, assignments and comments |
| `memory` | `mm` | Manage notes |
| `projects` | `pr` | List, update, share and delete projects |
| `groups` | `gr` | List and manage your groups |
| `search` | `se` | Search projects, tasks, comments and notes |
| `board` | `bo` | Show a project board with ready and claimed tasks |
| `stats` | `ss` | Count open tasks, closed tasks and notes |
| `init` | `in` | Register this directory |
| `whoami` | `wi` | Show the current principal and computer |
| `skills` | `sk` | Show the skills the server offers to MCP clients |
| `watch` | `wa` | Print the changes of a server as they happen |
| `install` | `is` | Register the server with Claude Code and Codex |
| `mcp` | `mc` | Run the MCP server |
| `hash-password` | `hash_password`, `pwhash`, `pw`, `hash` | Print a bcrypt account entry |

[Local MCP server over stdio](stdio.md) describes `install` and `mcp`.
[Remote MCP server over HTTP](http.md) describes `hash-password` and `mcp --protocol http`.

### Global options

| Option | Environment variable | Meaning |
| --- | --- | --- |
| `--config FILE` | | Read default values from this TOML file |
| `--log-level LEVEL` | `BACKLOG_MCP_LOG_LEVEL` | `critical`, `error`, `warning`, `info`, `debug` or `notset` |
| `--url URL` | `BACKLOG_MCP_URL` | MCP HTTP endpoint; empty selects local mode |
| `--user USER` | `BACKLOG_MCP_USER` | HTTP Basic user |
| `--password PASSWORD` | `BACKLOG_MCP_PASSWORD` | HTTP Basic password |
| `--token TOKEN` | `BACKLOG_MCP_TOKEN` | JWT bearer token; excludes Basic authentication |
| `--default-user USER` | `BACKLOG_MCP_DEFAULT_USER` | User name in local mode (default: `$USER`) |
| `--timeout SECONDS` | `BACKLOG_MCP_TIMEOUT` | Request timeout (default: 120) |
| `-d`, `--database FILE` | `BACKLOG_MCP_DATABASE` | SQLite file or PostgreSQL URL in local mode |
| `-r`, `--root DIR` | `BACKLOG_MCP_ROOT` | Directory that selects the project (default: the working directory) |
| `-p`, `--project PROJECT` | `BACKLOG_MCP_PROJECT` | Project name, slug or path inside it |
| `--computer NAME` | `BACKLOG_MCP_COMPUTER` | Name of this computer (default: the short host name) |
| `--generate-config FILE` | | Write a TOML configuration file and exit; `-` prints it |

The same keys without the dashes, such as `url`, `timeout` or `computer`, set the defaults in
the global section of a TOML configuration file. [Where the data lives](data.md) lists the
configuration files and their order.

### Wider listings

`task list`, `memory list`, `search`, `stats` and `projects` take the same scope options.
Without them, a listing covers the selected project, or the projects of this computer for
`projects`.

`-a`, `--all-projects`
: Every project on this computer. `projects` has no such option.

`--computer NAME`
: Every project on the named computer. This option comes after the command. It is not the
  global `--computer`, which names this computer.

`--all-computers`
: Every project on every computer.

## Tasks

| Command | Alias | Arguments and options |
| --- | --- | --- |
| `task add` | `ad` | `TITLE...`, `-b`/`--body`, `-s`/`--status`, `--priority`, `-t`/`--tag` (repeat) |
| `task create` | `cr` | Write the task in `$VISUAL`, else `$EDITOR`, else `vi` |
| `task list` | `ls` | `--status` (repeat), `--every`, `--tag`, `--priority`, `--limit` (default 50), scope options |
| `task show` | `sh` | `ID` |
| `task edit` | `ed` | `ID`; edit the fields and the description in the editor |
| `task start` | `st` | `ID...`; set `doing` |
| `task block` | `bl` | `ID...`; set `blocked` |
| `task close` | `cl` | `ID...`; set `done` |
| `task cancel` | `ca` | `ID...`; set `cancelled` |
| `task reopen` | `re` | `ID...`; set `todo` |
| `task move` | `mv` | `ID DESTINATION`; the destination is a project slug or a path inside it |
| `task delete` | `rm` | `ID`, `-y`/`--yes` |
| `task comment` | `co` | `ID TEXT...` |
| `task comments` | `cm` | `ID`; the comments and the history |
| `task link` | `lk` | `TASK RELATION TARGET`, `--reason` |
| `task unlink` | `ul` | `TASK RELATION TARGET` |
| `task claim` | `ck` | `TASK --expected VALUE --assigned VALUE` |
| `task assigned` | `as` | `--prefix`, `--limit` (default 50), `--cursor` |

Statuses are `todo`, `doing`, `blocked`, `done`, `cancelled` and `deleted`. The open statuses
are `todo`, `doing` and `blocked`. Priorities are `urgent`, `high`, `normal` and `low`.

`task list` shows the open tasks, the most important first. `--status` selects statuses,
`--every` adds the closed tasks.

`task edit` changes the agreed description. Write progress reports with `task comment`
instead. `task show` prints the description and every comment as separate blocks.
`task comments` prints the history without the description.

`task cancel` keeps the task and its history. `task delete` removes the task for good. It asks
for confirmation only when the task belongs to another project, unless `--yes` is given.

```bash
backlog task add Write the release notes -t docs
backlog task start 1
backlog task comment 1 "Drafted the HTTP section."
backlog task close 1
backlog task list --every
```

### Links

A link connects two tasks. The command stores the relation and its inverse together.

| Relation | Inverse | Meaning |
| --- | --- | --- |
| `part_of` | `contains` | The source task is part of the target task |
| `depends_on` | `blocks` | The source task needs the result of the target task |
| `caused_by` | `causes` | The source task arose from the target task |
| `related_to` | `related_to` | The tasks are related without a dependency |

`--reason` sets the explanation. Omit it to keep the current one; pass an empty string to
clear it. `task show` prints the links of a task.

```bash
backlog task link 2 depends_on 1 --reason "Needs the new schema"
backlog task unlink 1 blocks 2
```

### Assignments

`task claim` changes the assignment of a task only when its current value equals
`--expected`. An assignment has the form `username@computer:marker`. Take the principal from
`backlog whoami` and add a marker of your choice. The value `null` means no assignment.

```bash
backlog task claim 42 --expected null --assigned 'alice@laptop:agent-k7Q2m'
backlog task claim 42 --expected 'alice@laptop:agent-k7Q2m' --assigned null
backlog task assigned
```

`task assigned` lists your assignments in every project that you can read, closed tasks
included. `--prefix` selects another principal or a marker prefix.

## Search

`backlog search` finds projects, tasks, comments and notes. It sends one query to the MCP
`search` tool.

| Option | Meaning |
| --- | --- |
| `QUERY...` | The words of the query; the command joins them with spaces |
| `--kind KIND` | `tasks`, `comments`, `memory` or `projects`; repeat for several (default: all) |
| `--tag TAG` | Only records with this tag; comments use the tags of their task |
| `--limit N` | Most matches of all kinds in one page (default: 20) |
| `--cursor TOKEN` | The next page; the previous page prints the token |
| `--min-score SCORE` | Lowest vector similarity, from -1 to 1 (default: 0.15); text matches are not filtered |
| scope options | See [wider listings](#wider-listings) |

Quote the query for your shell when it contains double quotes:

```bash
backlog search release notes                     # vector search
backlog search '"release"' --kind tasks          # text search
backlog search parser --kind tasks --kind comments
backlog search orchestration --kind projects --all-computers
```

The query syntax below is the guide that the server also offers to agents as the MCP resource
`backlog://guide/search`. It names the MCP arguments: `kinds` is `--kind`, `tag` is `--tag`,
and `min_score` is `--min-score`. The command sends one formulation.

```{include} ../src/backlog_mcp/guide/search.md
:start-line: 1
:heading-offset: 1
```

## Projects

| Command | Alias | Arguments and options |
| --- | --- | --- |
| `projects` | `pr` | `--archived`, `--computer NAME`, `--all-computers` |
| `projects update` | `pu` | `TARGET`, `--preferred-language LANG` or `--clear-preferred-language` |
| `projects delete` | `pd` | `TARGET`, `-y`/`--yes` |
| `projects members` | `pm` | `TARGET` |
| `projects move` | `pv` | `TARGET OWNER`, `-y`/`--yes` |
| `projects unbind` | `pb` | `TARGET DIRECTORY` |
| `projects share` | `ps` | `TARGET PRINCIPAL`, `--role reader` or `editor` |
| `projects unshare` | `px` | `TARGET PRINCIPAL` |
| `board` | `bo` | `[PROJECT]`; omit it for the selected project |
| `stats` | `ss` | Scope options |
| `init` | `in` | `[NAME]`, `--description TEXT`, `--existing PROJECT`, `--owner GROUP` |

`projects` lists the projects of this computer with their directories and task counts.
Archived projects appear only with `--archived`.

`projects update` sets the language for project work and task text, such as `en` or `ru`.
It does not translate existing tasks. Give exactly one of the two options.

`projects delete` removes a project with every task and note on its board, and frees its
directories for a new registration. It asks for confirmation unless `--yes` is given.

`projects share` gives a user or a group access to a project; only the project owner can
share. A group gives each of its members its project role. `projects unshare` removes the
direct access of a user or a group, and `projects members` shows the people and the groups
with direct access.

`projects move` gives a project that you own to a group that you own, or to a user: use it
to take a project out of a group or to hand it over. The receiving user does not confirm,
and the previous owner stays an editor. The server asks you to confirm the move; the command
shows the question unless `--yes` is given, and a "no" moves nothing. `projects unshare TARGET YOUR-NAME` leaves a project. The project keeps its id, tasks, notes, comments, links and
directories; its name changes, for example from `alice/my-project` to `team/my-project`, and
the old name stops working. An owner that already has a project with the same slug refuses
it. `init NAME --owner GROUP` creates the project in a group from the start.

`projects unbind` removes your binding of the project to a directory on this computer;
`""` removes the binding without a path. The project, its tasks and notes, and the bindings of
other people and computers stay.

`board` shows the project description, its directories, task counts, and the ready and
claimed tasks. It also prints the global notes in full.

`stats` counts open tasks (`todo`, `doing`, `blocked`), closed tasks (`done`, `cancelled`) and
notes, then breaks the tasks down by status, priority and tag.

```bash
backlog board
backlog projects --all-computers
backlog projects update alice/my-project --preferred-language en
backlog projects delete alice/old-project
backlog task move 3 alice/other-project
```

## Groups

| Command | Alias | Arguments and options |
| --- | --- | --- |
| `groups` | `gr` | Print your groups and their members |
| `groups create` | `gc` | `NAME` |
| `groups add` | `ga` | `GROUP MEMBER`, `--role reader`, `editor` or `owner` |
| `groups remove` | `gx` | `GROUP MEMBER` |
| `groups delete` | `gd` | `GROUP`, `-y`/`--yes` |

A group gives access to every project that it is a member of. The person who creates a group
is its owner. Only owners add members, change roles and remove members; any member can remove
themselves. A group keeps at least one owner. A group can also own projects: its owners
are owners of the project, and its editors and readers have those roles. A group name is
never a user name, and nobody can sign in with it.

`groups delete` removes a group. Only its owner can do it, when nobody else is in the group
and the group owns no projects; the error names the projects to move out first. The group
loses its access to other projects. The server asks you to confirm; the command shows the
question unless `--yes` is given, and a "no" keeps the group.

```bash
backlog groups create team
backlog groups add team bob --role editor
backlog projects share alice/my-project team --role editor
backlog projects unshare alice/my-project team
backlog projects move alice/my-project team
backlog init "Team board" --owner team
backlog projects move team/team-board alice
backlog groups delete team
```

## Computers

One project can bind directories on several computers, and one database can hold the projects
of every computer. The global `--computer` option, the `computer` configuration key and
`BACKLOG_MCP_COMPUTER` name this computer. Without them, the name is the short host name. Set
the name in the configuration file to keep it stable when the host is renamed.

Listings cover this computer. The [scope options](#wider-listings) widen them:

```bash
backlog projects --all-computers
backlog task list --computer desktop
backlog search deploy --all-computers
```

A task moves to a project on another computer with `task move`, like to any other project.

## Notes

The `memory` group keeps notes: lasting context from the user, such as preferences,
agreements and constraints. A note has a title, a Markdown body of at most 1,024 characters,
tags and a permanent id. Never write a secret into a note; write where the secret lives.

| Command | Alias | Arguments and options |
| --- | --- | --- |
| `memory add` | `na` | `TITLE...`, `-b`/`--body`, `-t`/`--tag` (repeat), `--shared` |
| `memory append` | `np` | `ID TEXT...` |
| `memory list` | `nl` | `--tag`, `--shared`, `--limit` (default 50), scope options |
| `memory show` | `ns` | `ID` |
| `memory edit` | `ne` | `ID`; edit the title, tags, shared flag and body in the editor |
| `memory delete` | `nd` | `ID`, `-y`/`--yes` |

A note is personal by default. `--shared` makes it visible to the members of the project.
A title is unique among your personal notes and among the shared notes of a project:
`memory add` with a known title replaces the body and the tags of that note.
`memory append` adds a paragraph after a blank line.

```bash
backlog memory add Release coordination -b "Ask Anna before a customer rollout." -t people
backlog memory append 1 "Anna prefers one day of advance notice."
backlog memory list
backlog memory show 1
backlog search '"rollout"' --kind memory
```

