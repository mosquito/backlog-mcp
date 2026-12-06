import { el, link, projectRoute, memoryRoute, taskRoute } from "./dom.js";

/** The two roots of the trail: Projects and Groups. The root of the current page is marked. */
function roots(target) {
  const groups = target.kind === "groups";
  const root = (label, href, active) =>
    active && !target.group && (groups || target.kind === "projects")
      ? el("span", { "aria-current": "page" }, label)
      : link(label, href);
  return el(
    "li",
    { class: "crumb-roots" },
    root("Projects", "/ui/", !groups),
    el("span", { class: "crumb-divider", "aria-hidden": "true" }, "|"),
    root("Groups", "/ui/?view=groups", groups),
  );
}

export function breadcrumbs(target, project) {
  const items = [];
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
  return el(
    "ol",
    {},
    roots(target),
    ...items.map((item, index) =>
      el(
        "li",
        {},
        index === items.length - 1
          ? el("span", { "aria-current": "page" }, item.label)
          : link(item.label, item.href),
      ),
    ),
  );
}
