import { el, button, link, field, select, modal, projectRoute } from "./dom.js";

const ROLES = ["reader", "editor", "owner"];

const members = (count) => `${count} ${count === 1 ? "member" : "members"}`;

/** Owners first, then editors, then readers; names in order inside one role. */
const byRole = (left, right) =>
  ROLES.indexOf(right.role) - ROLES.indexOf(left.role) ||
  left.principal.localeCompare(right.principal);

export const groupsRoute = (group = "") =>
  "/ui/?" + new URLSearchParams(group ? { view: "groups", group } : { view: "groups" });

/** The name of the signed-in person without the computer part. */
export function username(principal = "") {
  const at = principal.lastIndexOf("@");
  return decodeURIComponent(at < 0 ? principal : principal.slice(0, at));
}

/** Ask for a new group name and create the group; the creator becomes its owner. */
export async function createGroup({ call, navigate }) {
  const name = el("input", { required: true, maxLength: 200, autocomplete: "off" });
  let created = "";
  const saved = await modal({
    title: "New group",
    description:
      "Projects shared with the group, or owned by it, open for every member. The name cannot be a user name, and nobody signs in with it.",
    content: [field("Name", name)],
    action: "Create group",
    onSubmit: async () => {
      await call("group_create", { name: name.value.trim() });
      created = name.value.trim();
    },
  });
  if (saved) navigate(groupsRoute(created));
}

function memberDialog(group, member, { call }, show) {
  const person = el("input", {
    required: true,
    value: member?.principal || "",
    placeholder: "Username",
    readOnly: Boolean(member),
    autocomplete: "off",
  });
  const role = select(ROLES, member?.role || "reader");
  return modal({
    title: member ? "Change group role" : "Add member",
    description:
      "Readers read the projects of the group, editors change their content, owners manage the group and own its projects.",
    content: [field("Member", person), field("Role", role)],
    action: member ? "Save role" : "Add member",
    onSubmit: async () => {
      const data = await call("group_member_save", {
        group,
        principal: person.value.trim(),
        role: role.value,
      });
      show(data);
    },
  });
}

/** One group: members with roles, and the changes that the role of the person allows. */
function groupPanel(group, me, actions, show) {
  const { call, notify, navigate } = actions;
  const owner = group.role === "owner";
  async function remove(member) {
    const leaving = member.principal === me;
    const done = await modal({
      title: leaving ? "Leave group" : "Remove member",
      description: leaving
        ? `You lose access to the projects of ${group.name}.`
        : `${member.principal} loses access to the projects of ${group.name}.`,
      action: leaving ? "Leave group" : "Remove member",
      danger: true,
      onSubmit: async () => {
        const data = await call("group_member_remove", {
          group: group.name,
          principal: member.principal,
        });
        if (leaving) navigate(groupsRoute());
        else show(data);
      },
    });
    return done;
  }
  const rows = [...group.members].sort(byRole).map((member) =>
    el(
      "div",
      { class: "member-row" },
      el("strong", {}, member.principal),
      member.principal === me ? el("span", { class: "muted" }, "you") : null,
      el("span", { class: "tag" }, member.role),
      el(
        "span",
        { class: "member-actions" },
        owner
          ? button("Change role", () =>
              memberDialog(group.name, member, actions, show).catch(notify),
            )
          : null,
        owner || member.principal === me
          ? button(member.principal === me ? "Leave" : "Remove", () =>
              remove(member).catch(notify),
            )
          : null,
      ),
    ),
  );
  return el(
    "section",
    { class: "panel group-panel" },
    el(
      "div",
      { class: "row spread" },
      el("h2", {}, "Members"),
      owner
        ? button("Add member", () => memberDialog(group.name, null, actions, show), "primary")
        : null,
    ),
    ...rows,
    owner ? null : el("p", { class: "muted" }, "Only group owners manage members."),
  );
}

/** Projects of a group: the ones it owns and the ones shared with it. */
function projectsPanel(group) {
  const projects = group.projects || [];
  return el(
    "section",
    { class: "panel group-projects" },
    el("h2", {}, "Projects"),
    projects.length
      ? el(
          "div",
          {},
          ...projects.map((project) =>
            el(
              "div",
              { class: "member-row" },
              el("a", { href: projectRoute(project.full_name) }, el("strong", {}, project.full_name)),
              el("span", { class: "muted" }, project.name),
              el("span", { class: "tag" }, project.role === "owner" ? "owned" : project.role),
              project.archived ? el("span", { class: "tag" }, "archived") : null,
            ),
          ),
        )
      : el(
          "p",
          { class: "muted" },
          "No projects yet. Move a project to the group, or share one with it, in project settings.",
        ),
  );
}

/** A short member list for a group card: five names, then a count of the others. */
function summary(list) {
  const names = [...list].sort(byRole).map((member) => member.principal);
  const shown = names.slice(0, 5).join(", ");
  const more = names.length > 5 ? ` and ${names.length - 5} more` : "";
  return shown + more;
}

/** Delete a group: allowed for its owner when nobody else is in it and it owns no projects.
 * The server asks the person to confirm; a "no" keeps the group. */
function deletion(group, { call, notify, navigate }) {
  const alone = group.members.length === 1;
  const remove = button(
    "Delete group",
    async () => {
      remove.disabled = true;
      try {
        const left = await call("group_delete", { group: group.name });
        if (!left.items.some((item) => item.name === group.name)) navigate(groupsRoute());
      } catch (error) {
        notify(error);
      } finally {
        remove.disabled = false;
      }
    },
    "destructive",
  );
  remove.disabled = !alone;
  return el(
    "section",
    { class: "panel" },
    el("h2", {}, "Delete group"),
    el(
      "p",
      { class: "muted" },
      alone
        ? "Move the projects of the group out of it before you delete it."
        : "Remove the other members before you delete the group.",
    ),
    remove,
  );
}

export async function groupsPage(target, actions) {
  const { call, principal } = actions;
  const me = username(principal);
  const name = target.params.get("group") || "";
  const page = el("section", { class: "groups-page" });
  function show(data) {
    const groups = data.items;
    if (name) {
      const group = groups.find((item) => item.name === name);
      page.replaceChildren(
        el("div", { class: "eyebrow" }, "Group"),
        el("div", { class: "projects-heading" },
          el("div", {}, el("h1", {}, name),
            group ? el("p", { class: "muted" }, `Your role: ${group.role}`) : null),
          link("All groups", groupsRoute()),
        ),
        ...(group ? [projectsPanel(group)] : []),
        group
          ? groupPanel(group, me, actions, show)
          : el("p", { class: "muted" }, "You are not a member of this group."),
        ...(group?.role === "owner" ? [deletion(group, actions)] : []),
      );
      return;
    }
    page.replaceChildren(
      el(
        "div",
        { class: "projects-heading" },
        el(
          "div",
          {},
          el("h1", {}, "Your groups"),
          el("p", { class: "muted" }, `${groups.length} ${groups.length === 1 ? "group" : "groups"}`),
        ),
        button("New group", () => createGroup(actions), "primary"),
      ),
      groups.length
        ? el(
            "div",
            { class: "projects" },
            ...groups.map((group) =>
              el(
                "a",
                { class: "project", href: groupsRoute(group.name) },
                el("div", { class: "eyebrow" }, group.role),
                el("h2", {}, group.name),
                el("p", {}, summary(group.members)),
                el("div", { class: "row spread" },
                  el("strong", {}, members(group.members.length)),
                  el("span", { class: "muted" }, "Open group →"),
                ),
              ),
            ),
          )
        : el(
            "p",
            { class: "muted" },
            "You are in no group yet. A group gives its members access to its projects at once.",
          ),
    );
  }
  show(await call("group_list", {}));
  return page;
}

/** Names of the groups in which the person is an owner. */
export async function ownedGroups(call) {
  const data = await call("group_list", {});
  return data.items.filter((group) => group.role === "owner").map((group) => group.name);
}
