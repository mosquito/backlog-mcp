import { el, button, field, select, modal, date } from "./dom.js";
import {
  TOKEN_DAYS,
  daysLabel,
  issueToken,
  listTokens,
  revokeToken,
} from "./agent-tokens.js";

export const tokensRoute = "/ui/?view=tokens";

/** Show a new token once, with a copy button and a warning. */
export function showToken(token) {
  const text = el("textarea", {
    readOnly: true,
    // Show the whole token: about 40 characters fit one line on a phone.
    rows: Math.min(12, Math.ceil(token.length / 40) + 1),
    spellcheck: false,
    class: "token-value",
    "aria-label": "Agent token",
  });
  text.value = token;
  const status = el("p", { class: "muted", role: "status" });
  const copy = button("Copy token", async () => {
    try {
      await navigator.clipboard.writeText(token);
      status.textContent = "Token copied.";
    } catch {
      text.focus();
      text.select();
      status.textContent = "Copy is unavailable. The text is selected; press Ctrl+C or ⌘C.";
    }
  });
  return modal({
    title: "Your agent token",
    description:
      "Copy it now: the server keeps only its record and does not show it again. Anyone with this token acts as you.",
    content: [text, el("div", { class: "row" }, copy), status],
    action: "Done",
  });
}

/** Ask for a computer, a name and a lifetime, then issue a token. Return it, or null on cancel. */
export async function newToken(header, suggestedName = "") {
  const computer = el("input", {
    required: true,
    maxLength: 63,
    pattern: "[A-Za-z0-9][A-Za-z0-9._\\-]*",
    autocomplete: "off",
    spellcheck: false,
  });
  // An empty name takes the computer name.
  const name = el("input", { maxLength: 200, value: suggestedName, placeholder: "Same as the computer" });
  const days = select(TOKEN_DAYS.map(String), "90", { "aria-label": "Lifetime" });
  for (const option of days.options) option.textContent = daysLabel(Number(option.value));
  let issued = null;
  await modal({
    title: "New agent token",
    description:
      "An agent with this token acts as you, with all your access, on the computer that you name.",
    content: [field("Computer", computer), field("Name", name), field("Lifetime", days)],
    action: "Issue token",
    onSubmit: async () => {
      const host = computer.value.trim();
      issued = await issueToken(header, host, name.value.trim() || host, days.value);
    },
  });
  return issued;
}

export async function tokensPage(target, { call, authorization, notify }) {
  const identity = await call("whoami", {});
  const page = el("section", { class: "tokens-page" });
  const heading = el("div", { class: "eyebrow" }, "Agent tokens");
  if (identity.auth_type === "agent") {
    page.append(
      heading,
      el("h1", {}, "Agent tokens"),
      el(
        "p",
        { class: "panel" },
        "This interface is signed in with an agent token. Agent tokens cannot manage tokens: sign out and sign in with your own account to issue, list or revoke them.",
      ),
    );
    return page;
  }
  // The active connection, not the storage: at sign-in the page renders before the save.
  const header = authorization;
  const list = el("div", { class: "token-list" });
  async function refresh() {
    const data = await listTokens(header);
    list.replaceChildren(
      ...data.items.map((item) =>
        el(
          "div",
          { class: "member-row token-row" },
          el("strong", {}, item.name),
          el("span", { class: `tag token-${item.state}` }, item.state),
          el(
            "span",
            { class: "muted" },
            `on ${item.computer} · created ${date(item.created_at)} · ${item.state === "revoked" ? `revoked ${date(item.revoked_at)}` : `expires ${date(item.expires_at)}`}`,
          ),
          item.state === "active"
            ? el(
                "span",
                { class: "member-actions" },
                button("Revoke", () => revoke(item).catch(notify)),
              )
            : null,
        ),
      ),
    );
    if (!list.childElementCount)
      list.append(el("p", { class: "muted" }, "No agent tokens yet."));
  }
  async function revoke(item) {
    await modal({
      title: "Revoke token",
      description: `Revoke "${item.name}"? An agent that uses it gets refused on its next request.`,
      action: "Revoke token",
      danger: true,
      onSubmit: async () => {
        await revokeToken(header, item.jti);
        await refresh();
      },
    });
  }
  page.append(
    heading,
    el(
      "div",
      { class: "projects-heading" },
      el(
        "div",
        {},
        el("h1", {}, "Agent tokens"),
        el(
          "p",
          { class: "muted" },
          "Tokens let your agents connect as you. Revoke a token when an agent no longer needs it.",
        ),
      ),
      button(
        "New token",
        async () => {
          try {
            const issued = await newToken(header);
            if (!issued) return;
            // The server cannot show the token again: show it before anything else can fail.
            await showToken(issued.token);
            await refresh();
          } catch (error) {
            notify(error);
          }
        },
        "primary",
      ),
    ),
    el("section", { class: "panel" }, list),
  );
  await refresh();
  return page;
}
