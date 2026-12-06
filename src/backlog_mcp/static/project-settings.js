import { editProject, addBinding } from "./project-form.js";
import { el, button, field, select, projectRoute, modal } from "./dom.js";
import { groupsRoute, ownedGroups, username } from "./groups.js";

export async function projectSettings(project, actions) {
  const { call, navigate, principal, notify } = actions;
  const [summary, access] = await Promise.all([
    call("project_board", { project }),
    call("project_members", { project }),
  ]);
  const title = el("h1", {}, summary.project.name);
  const description = el("p", { class: "muted" }, summary.project.description || "No description.");
  const language = el(
    "p",
    {},
    `Preferred language: ${summary.project.preferred_language || "No preference"}`,
  );
  const owner = summary.project.role === "owner";
  const members = el("div", { class: "project-members" });
  const groups = el("div", { class: "project-groups" });
  const bindings = el("div", { class: "project-bindings" });
  let disposed = false;
  function show(data) {
    if (disposed) return;
    members.replaceChildren(
      ...data.items.map((member) =>
        el(
          "div",
          { class: "member-row" },
          el("strong", {}, member.principal),
          el("span", { class: "tag" }, member.role),
          owner && member.role !== "owner"
            ? el(
                "span",
                { class: "member-actions" },
                button("Change role", () => share(member)),
                button("Remove access", () => unshare(member.principal)),
              )
            : !owner && username(member.principal) === username(principal)
              ? el("span", { class: "member-actions" }, button("Leave", () => leave()))
              : null,
        ),
      ),
    );
    if (!members.childElementCount)
      members.append(el("p", { class: "muted" }, "No people have direct access."));
    groups.replaceChildren(
      ...(data.groups || []).map((group) =>
        el(
          "div",
          { class: "member-row" },
          el("a", { href: groupsRoute(group.name) }, el("strong", {}, group.name)),
          el("span", { class: "tag" }, group.role),
          owner
            ? el(
                "span",
                { class: "member-actions" },
                button("Change role", () => share({ principal: group.name, role: group.role })),
                button("Remove access", () => unshare(group.name)),
              )
            : null,
        ),
      ),
    );
    if (!groups.childElementCount)
      groups.append(el("p", { class: "muted" }, "No groups have access."));
    bindings.replaceChildren(
      ...(data.roots || []).map((binding) => {
        const colon = binding.indexOf(":");
        const actor = binding.slice(0, colon);
        const at = actor.lastIndexOf("@");
        return el(
          "div",
          { class: "binding-row" },
          el(
            "div",
            {},
            el("span", { class: "muted" }, "Principal"),
            el("strong", {}, decodeURIComponent(actor.slice(0, at))),
          ),
          el(
            "div",
            {},
            el("span", { class: "muted" }, "Computer"),
            el("span", {}, decodeURIComponent(actor.slice(at + 1))),
          ),
          el(
            "div",
            {},
            el("span", { class: "muted" }, "Path"),
            el("code", {}, binding.slice(colon + 1) || "No local path"),
          ),
          // Only the own binding of this computer can be removed.
          actor === principal
            ? button("Remove", () => unbind(binding.slice(colon + 1)))
            : null,
        );
      }),
    );
    if (!bindings.childElementCount)
      bindings.append(el("p", { class: "muted" }, "No computer bindings yet."));
  }
  async function share(member) {
    const username = el("input", {
      required: true,
      value: member?.principal || "",
      placeholder: "Username or group name",
      readOnly: Boolean(member),
    });
    const role = select(["reader", "editor"], member?.role || "reader");
    await modal({
      title: member ? "Change project role" : "Share project",
      description:
        "Readers can view the project. Editors can change its content. Give a user with an account on this server, or a group: every member of the group gets this role.",
      content: [field("User or group", username), field("Role", role)],
      action: member ? "Save role" : "Grant access",
      onSubmit: async () => {
        const data = await call("project_share", {
          project,
          principal: username.value.trim(),
          role: role.value,
        });
        show(data);
      },
    });
  }
  async function unbind(root) {
    await modal({
      title: "Remove binding",
      description: `Remove the binding of ${project} to ${root || "no local path"} on this computer? Tasks, notes and other bindings stay.`,
      action: "Remove binding",
      danger: true,
      onSubmit: async () => {
        await call("project_unbind", { project, root });
        show(await call("project_members", { project }));
      },
    });
  }
  async function unshare(principal) {
    await modal({
      title: "Remove access",
      description: `${principal} loses direct access to ${project}. Access through a group stays.`,
      action: "Remove access",
      danger: true,
      onSubmit: async () => show(await call("project_unshare", { project, principal })),
    });
  }
  async function leave() {
    await modal({
      title: "Leave project",
      description: `You lose your direct access to ${project}. Access through a group stays.`,
      action: "Leave project",
      danger: true,
      onSubmit: async () => {
        await call("project_unshare", { project, principal });
        navigate("/ui/");
      },
    });
  }
  async function moveProject() {
    let names = [];
    try {
      names = await ownedGroups(call);
    } catch {
      /* Without the group list, the person types the new owner. */
    }
    const you = username(principal);
    const slug = project.slice(project.lastIndexOf("/") + 1);
    const suggestions = el(
      "datalist",
      { id: "move-owners" },
      ...[you, ...names].map((name) => el("option", { value: name })),
    );
    const target = el("input", {
      required: true,
      autocomplete: "off",
      placeholder: "Username or group name",
    });
    // `list` is a read-only property of an input: set the attribute.
    target.setAttribute("list", "move-owners");
    let moved;
    const saved = await modal({
      title: "Move project",
      description: `Give the project to a group that you own, or to a user. A user gets it without a confirmation, and you stay an editor until you leave. Tasks, notes, comments and bindings stay. The name changes to owner/${slug}, and the old name ${project} stops working: update --project and ?project= settings that use it.`,
      content: [field("New owner", target), suggestions],
      action: "Move project",
      onSubmit: async () => {
        moved = await call("project_save", { project, owner: target.value.trim() });
      },
    });
    if (!saved || !moved) return;
    // After a transfer to another user the previous owner stays an editor; "none" means no access.
    if (moved.role === "none") navigate("/ui/");
    else navigate(projectRoute(moved.full_name, new URLSearchParams({ view: "settings" })));
  }
  function changeView(view) {
    try {
      localStorage.setItem(
        `backlog:board-view:${document.documentElement.dataset.endpoint}:${principal}`,
        view,
      );
    } catch {
      /* Explicit navigation still works without browser storage. */
    }
    navigate(projectRoute(project, new URLSearchParams({ view })));
  }
  const active = button("Settings", () => {});
  active.setAttribute("aria-pressed", "true");
  const archiveState = el(
    "p",
    {},
    summary.project.archived ? "Archived project" : "Active project",
  );
  const archive = button(
    summary.project.archived ? "Restore project" : "Archive project",
    async () => {
      archive.disabled = true;
      try {
        const saved = await call("project_save", { project, archived: !summary.project.archived });
        summary.project.archived = saved.archived;
        archive.textContent = saved.archived ? "Restore project" : "Archive project";
        archiveState.textContent = saved.archived ? "Archived project" : "Active project";
      } catch (error) {
        notify(error);
      } finally {
        archive.disabled = false;
      }
    },
  );
  const remove = button(
    "Delete project",
    async () => {
      remove.disabled = true;
      try {
        const result = await call("project_delete", { project });
        if (result.deleted) navigate("/ui/");
      } catch (error) {
        notify(error);
      } finally {
        remove.disabled = false;
      }
    },
    "destructive",
  );
  const page = el(
    "section",
    { class: "project-settings" },
    el("div", { class: "eyebrow" }, "Project settings"),
    title,
    el(
      "nav",
      { class: "view-switch", "aria-label": "Project view" },
      button("Kanban", () => changeView("kanban")),
      button("Table", () => changeView("table")),
      active,
    ),
    el(
      "section",
      { class: "panel" },
      el(
        "div",
        { class: "row spread" },
        el("h2", {}, "Project info"),
        summary.project.role !== "reader"
          ? button("Edit project", async () => {
              const saved = await editProject(project, summary.project, actions);
              if (!saved || disposed) return;
              Object.assign(summary.project, saved);
              title.textContent = saved.name;
              description.textContent = saved.description || "No description.";
              language.textContent = `Preferred language: ${saved.preferred_language || "No preference"}`;
            })
          : null,
      ),
      el("p", {}, el("strong", {}, project)),
      description,
      language,
      el("p", {}, `Your role: ${summary.project.role}`),
      archiveState,
    ),
    el(
      "section",
      { class: "panel" },
      el(
        "div",
        { class: "row spread" },
        el("h2", {}, "Members"),
        owner ? button("Share project", () => share(), "primary") : null,
      ),
      el("h3", {}, "People"),
      members,
      el("h3", {}, "Groups"),
      groups,
      owner ? null : el("p", { class: "muted" }, "Only the project owner can manage access."),
    ),
    el(
      "section",
      { class: "panel" },
      el(
        "div",
        { class: "row spread" },
        el("h2", {}, "Computer bindings"),
        button("Add binding", async () => {
          if (await addBinding(project, actions)) {
            try {
              show(await call("project_members", { project }));
            } catch (error) {
              notify(error);
            }
          }
        }),
      ),
      bindings,
    ),
    summary.project.role !== "reader"
      ? el(
          "section",
          { class: "panel" },
          el("h2", {}, "Project lifecycle"),
          el(
            "p",
            { class: "muted" },
            "Archiving keeps tasks and notes. Deletion permanently removes the project and all its tasks and notes.",
          ),
          el(
            "div",
            { class: "row" },
            archive,
            owner ? button("Move project", () => moveProject()) : null,
            owner ? remove : null,
          ),
        )
      : null,
  );
  page.dispose = () => {
    disposed = true;
  };
  show(access);
  return page;
}
