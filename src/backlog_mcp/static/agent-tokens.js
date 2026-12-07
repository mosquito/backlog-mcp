// Agent tokens live at /tokens, outside MCP. The UI signs these requests with the stored
// credentials of the person; a request with an agent token gets 403.
import { authorization, loadCredentials } from "./credentials.js";

export const TOKENS_PATH = "/tokens";
export const TOKEN_DAYS = [7, 30, 90, 365, 3650];

/** The Authorization header of the person signed in to this endpoint, or "" when nobody is. */
export function tokenHeader(endpoint) {
  const record = loadCredentials(endpoint);
  return record ? authorization(record) : "";
}

async function request(header, method, path = "", body = undefined) {
  if (!header) throw new Error("Sign in to the backlog interface to manage agent tokens.");
  const response = await fetch(TOKENS_PATH + path, {
    method,
    credentials: "omit",
    headers: {
      Authorization: header,
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const text = (await response.text()).trim();
    throw new Error(text || `The server answered ${response.status}.`);
  }
  return response.json();
}

export const listTokens = (header) => request(header, "GET");
/** Issue a token for one computer: requests with it act as that computer. */
export const issueToken = (header, computer, name, days) =>
  request(header, "POST", "", { computer, name, days: Number(days) });
export const revokeToken = (header, jti) =>
  request(header, "DELETE", "/" + encodeURIComponent(jti));

/** A readable lifetime for a select option. */
export const daysLabel = (days) =>
  days === 3650 ? "10 years" : days === 365 ? "1 year" : `${days} days`;
