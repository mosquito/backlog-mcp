import { el, link, projectRoute, memoryRoute, taskRoute } from "./dom.js";

/** The order is always the same: Projects, then "| Groups". The trail of the page follows
 * its section: `Projects › test/test | Groups`, or `Projects | Groups › team`. */
export function breadcrumbs(target, project) {
  const groups = target.kind === "groups";
  const items = [
    groups
      ? { label: "Groups", href: "/ui/?view=groups" }
      : { label: "Projects", href: "/ui/" },
  ];
  if (project) items.push({ label: project, href: projectRoute(project) });
  switch (target.kind) {
    case "tasks":
      items.push({ label: "All tasks" });
      break;
    case "stats":
      items.push({ label: "Statistics" });
      break;
    case "assigned":
      items.push({ label: "Assigned tasks" });
      break;
    case "settings":
      items.push({ label: "Settings" });
      break;
    case "tokens":
      items.push({ label: "Agent tokens" });
      break;
    case "groups":
      if (target.group) items.push({ label: target.group });
      break;
    case "board":
      if (target.params.get("status") === "deleted") items.push({ label: "Deleted tasks" });
      break;
    case "task":
    case "edit":
      items.push({ label: `Task #${target.id}`, href: taskRoute(target.id) });
      if (target.kind === "edit") items.push({ label: "Edit" });
      break;
    case "new":
      items.push({ label: "New task" });
      break;
    case "memory":
      items.push({ label: "Memory", href: memoryRoute(project) });
      if (target.id)
        items.push({
          label: `Note #${target.id}`,
          href: memoryRoute(project, new URLSearchParams({ note: target.id })),
        });
      if (target.params.get("create") === "true") items.push({ label: "New note" });
      else if (target.params.get("edit") === "true") items.push({ label: "Edit" });
      break;
  }
  const trail = items.map((item, index) =>
    el(
      "li",
      // The Groups item of a groups page takes the "|" divider.
      { class: groups && index === 0 ? "crumb-switch" : "" },
      index === items.length - 1
        ? el("span", { "aria-current": "page" }, item.label)
        : link(item.label, item.href),
    ),
  );
  return el(
    "ol",
    {},
    ...(groups
      ? [el("li", {}, link("Projects", "/ui/")), ...trail]
      : [...trail, el("li", { class: "crumb-switch" }, link("Groups", "/ui/?view=groups"))]),
  );
}
