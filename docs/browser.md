# Browser interface

The HTTP server has a browser interface for people. It shows the same projects, tasks, comments
and notes that agents use through MCP. The interface is a set of static files. It reads and
changes data only through the MCP endpoint `/mcp`, with the credentials that you enter.

The browser interface exists only when the server runs over HTTP. See
[Remote MCP server over HTTP](http.md) to start one.

## Open the interface

Open the root of the server, for example `http://127.0.0.1:3009/`. The root redirects to
`/ui/`, the tracker.

If the server requires authentication, the tracker shows a sign-in form. Choose the method,
**Basic** or **Bearer**, and enter a username and a password, or a token. The form offers only
the methods that the server announces. Without authentication, the tracker opens at once.

The tracker connects to `/mcp` without a `?computer=` parameter, so the server serves the browser
as the computer `unknown`. Your principal, for example `demo@unknown`, is in the header.

### Where the browser keeps credentials

After a successful sign-in, the tracker saves the credentials in the `localStorage` of the
browser. The record is the one that the MCP console uses, so the tracker, the console and the
Connect agent page share one sign-in. **Sign out** removes the credentials from the browser.

The tracker sends the credentials only to the MCP endpoint of the same origin. Anyone with access
to this browser profile can read `localStorage`, so sign out on a shared computer.

## Projects

The start page lists your projects with their open and total task counts.

![The project list with two sample projects, Infrastructure and Shop, and links to All tasks, My assignments and Statistics.](_static/screenshots/projects.png)

- **New project** creates a project. A person who owns a group chooses the owner: the person,
  or the group.
- **All tasks**, **My assignments** and **Statistics** show tasks across projects.
- The scope selector chooses the computer: all computers, this computer, or a computer by name.
- **Include archived** also shows archived projects.

On a project board, **Settings** edits the name, the description and the preferred language of
the project, and binds a directory to it. **Archive project** and **Restore project** change
the archive status. Deleting a project asks for confirmation first.

In **Settings**, **Members** shows people and groups apart. The project owner shares the
project with a user or a group, changes a role and removes access. **Move project** gives the
project to a group that you own, or to a user, who does not confirm (you stay an editor and
can **Leave**). After you choose the new owner, the server asks you to confirm the move; the project name changes, for example to
`group/slug`, and the old name stops working.
**Remove** next to one of your bindings on the computer of the browser removes that binding
after a confirmation.

## Groups

The breadcrumbs always show **Projects** first and **Groups** after a divider, for example
`Projects › alice/app | Groups` or `Projects | Groups › team`. **Groups** lists your groups with their members. A group page shows
the projects that the group owns or that are shared with it, and each member with a role.
Group owners add members, change roles and remove members; any member can leave. **New group**
creates a group, and you become its owner.

**Delete group** removes a group after the server asks you to confirm. It works when you are the owner and the
only member, and the group owns no projects; otherwise the page tells you what to do first.

## Agent tokens

Your name in the header, or **Manage agent tokens** on the Connect agent page, opens the list of
your agent tokens: name, computer, creation time, expiry and state. **New token** asks for the
computer, a name and a lifetime and shows the token once, with a copy button. An agent with the
token works as that computer only. **Revoke** stops a token after a
confirmation. On the Connect agent page, **Issue an agent token** makes a token for the computer
name and puts it into the generated setup. A browser that signed in with an agent token cannot
manage tokens; sign in with your own account for that.

## Board and table

Click a project to open its board. The board has one column per status. Each card shows the task
id, the priority, the title, the tags and the assignment.

![The Kanban board of the sample project Shop with the columns todo, doing, blocked and done.](_static/screenshots/board.png)

- Drag a card to another column to change the status of the task.
- Use the search field and the status and priority filters above the board. The page URL keeps
  the filters, so you can share or bookmark a filtered view.
- Expand **Ready** for unassigned tasks that you can start, and **My active tasks** for the open
  tasks that are assigned to you.
- **Deleted** shows the deleted tasks of the project.
- The board loads tasks page by page as you scroll. Changes from agents do not appear by
  themselves: click **Refresh** to load them.

Click **Table** to see the same tasks as a table. The table shows the id and title, the status,
the priority, the assignment, the update time and the tags. The browser remembers the last
choice between **Kanban** and **Table**. A `view=table` or `view=kanban` parameter in the URL
takes priority over that choice.

## Task page

Click a card to open the task. The task page shows the description as Markdown, the status, the
priority, the assignment, the tags, the relations to other tasks and the comments.

![The page of a sample task with its description, three relations and a discussion with a code block.](_static/screenshots/task.png)

- Change the status and the priority with the selectors at the top.
- **Edit task** opens the Markdown editor. While you edit, the editor holds a temporary claim on
  the task, so an agent cannot change it at the same time. If the task changed on the server,
  the editor shows the server text next to your draft before you save.
- **Move** moves the task to another project. **Delete** deletes it.
- **Add relation** links the task to another task, for example `part_of` or `depends_on`.
- **Add a comment** opens the comment editor.

The browser keeps unsaved task and comment drafts in `localStorage`, so a page reload does not
lose them.

A task has the address `/ui/#<id>`, for example `/ui/#2`.

## Search

Press `Cmd+K` on macOS or `Ctrl+K` elsewhere, or click **Search** in the header. Search looks
in tasks, comments, memory and projects.

![The search dialog with the query "card payment" and matching tasks of the sample project.](_static/screenshots/search.png)

- The checkboxes under the query choose the content types. **All projects** searches every
  project instead of the current one.
- **Filters** adds a task status, a tag, the computer scope, the number of results per type and
  the minimum similarity.
- Words in quotes search the text. Words without quotes search by meaning. A query can mix both.
  **query syntax** shows the full rules.
- **Recent searches** lists the queries from which you opened a task or a comment.

The browser remembers the search filters.

## Memory

Click **Memory** in the header to read the notes of the project: the agreements, preferences and
constraints that agents must remember.

![The memory page of the sample project with three notes and one open note.](_static/screenshots/memory.png)

- Filter the notes by scope, project, visibility and tag.
- **Add note** creates a note. A note has at most 1024 characters.
- **Edit note** replaces the text. **Append to note** adds text to the end.
  **Delete note** asks for confirmation.

A note has the address `/ui/#note<id>`, for example `/ui/#note1`.

## Connect an agent

Click **Connect agent** in the header to open `/ui/static/connect.html`. The page makes the MCP
configuration for an agent.

![The Connect agent page with the MCP endpoint, the computer name, Basic credentials and the generated configuration for Claude Code.](_static/screenshots/connect.png)

1. Check the MCP endpoint. The page takes it from the address of the server.
2. Enter the name of the computer where the agent runs.
3. Choose the authentication and enter the credentials. If you signed in to the tracker in this
   browser, the page fills them in.
4. Choose the agent and the configuration level: the user, for all projects, or one project.
5. Copy the command or the configuration.

The page makes the configuration in the browser. It does not send or save the credentials.
Clear **Include authentication headers** to leave the credentials out of the result. The agent
list comes from the MCP console of the server; it includes Claude Code, Codex, Cursor, GitHub
Copilot, Gemini CLI, Pi, Antigravity and OpenCode.

## MCP console

The server also serves an MCP console at `/console`. Use it to see the tools, resources and
prompts of the server, call a tool by hand, and read the raw MCP messages.

![The MCP console, connected, with the list of tools, the form of the project_board tool and the message traffic.](_static/screenshots/console.png)

Click **Connect**. If you signed in to the tracker in this browser, the console uses the same
credentials; otherwise click **Authentication** first. Select a tool in the list, fill in its
arguments and click **Call**.

To turn the console off, start the server with `--http-no-console`:

```bash
backlog mcp --protocol=http --http-no-console
```

## Light and dark theme

The interface follows the color scheme of the operating system. It has no theme switch of its
own.

![The board of the sample project in the dark theme.](_static/screenshots/board-dark.png)

## Refresh the screenshots

The screenshots on this page come from a local server with fictional sample data.
`docs/screenshots.py` creates a new database in a temporary directory, starts the server, fills in
the data, takes the screenshots with Playwright and stops the server. It does not use your
database or your configuration files.

Run it from the repository root:

```bash
uv run --with playwright --with pillow python docs/screenshots.py
```

If Playwright has no browser yet, install Chromium once:

```bash
uv run --with playwright playwright install chromium
```

The script writes the PNG files to `docs/_static/screenshots/`. Git LFS stores these files.
