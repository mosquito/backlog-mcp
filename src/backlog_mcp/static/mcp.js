/** Minimal Streamable HTTP client for MCP 2026-07-28. Credentials only leave through this endpoint.
 *
 * The revision has no session: every request carries the client context in `_meta`. A tool that
 * needs an answer from the person returns `input_required` (MRTR); the client asks and sends the
 * call again with the answers.
 */
export const VERSION = "2026-07-28";
/** The most question rounds of one call, as in aiohttp-tiny-mcp. */
const ASK_ROUNDS = 8;
/** The parameter that `Mcp-Name` mirrors, by method. */
const NAMED = { "tools/call": "name", "resources/read": "uri", "prompts/get": "name" };

export class HttpError extends Error {
  constructor(response) {
    super(
      response.status === 401
        ? "Sign in to continue. Check your credentials."
        : `HTTP ${response.status}: ${response.statusText}`,
    );
    this.status = response.status;
    this.schemes = [
      ...(response.headers.get("WWW-Authenticate") || "").matchAll(/(?:^|,)\s*(Basic|Bearer)\b/gi),
    ].map((m) => m[1].toLowerCase());
  }
}
export class RpcError extends Error {
  constructor(error) {
    super(error.message);
    this.code = error.code;
    this.data = error.data;
  }
}
export class ToolError extends Error {}

/** A header value: plain printable ASCII as is, anything else as UTF-8 in a base64 sentinel. */
export function headerValue(text) {
  const value = String(text);
  if (value === value.trim() && /^[\x20-\x7e]*$/.test(value)) return value;
  const bytes = new TextEncoder().encode(value);
  return `=?base64?${btoa(String.fromCharCode(...bytes))}?=`;
}

export class MCP {
  constructor(endpoint, authorization = "", onElicit = null) {
    this.url = new URL(endpoint, location.origin);
    if (this.url.origin !== location.origin || this.url.username || this.url.password)
      throw new Error("The MCP endpoint must use this origin.");
    this.authorization = authorization;
    this.onElicit = onElicit;
    this.counter = 0;
    this.abort = new AbortController();
  }
  close() {
    this.abort.abort();
  }
  /** The client context of each request. `clientInfo` is optional and needs a version, so it
   * is not sent. */
  context() {
    return {
      "io.modelcontextprotocol/protocolVersion": VERSION,
      "io.modelcontextprotocol/clientCapabilities": this.onElicit
        ? { elicitation: { form: {} } }
        : {},
    };
  }
  async request(method, params = {}) {
    const id = ++this.counter;
    const headers = {
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
      "MCP-Protocol-Version": VERSION,
      "Mcp-Method": method,
    };
    if (NAMED[method] && params[NAMED[method]] !== undefined)
      headers["Mcp-Name"] = headerValue(params[NAMED[method]]);
    if (this.authorization) headers.Authorization = this.authorization;
    const body = { ...params, _meta: { ...params._meta, ...this.context() } };
    const response = await fetch(this.url, {
      method: "POST",
      headers,
      credentials: "omit",
      redirect: "error",
      signal: this.abort.signal,
      body: JSON.stringify({ jsonrpc: "2.0", id, method, params: body }),
    });
    if (!response.ok) {
      if (response.status === 401) {
        await response.body?.cancel();
        throw new HttpError(response);
      }
      const failure = await response.json().catch(() => null);
      if (failure?.error) throw new RpcError(failure.error);
      throw new HttpError(response);
    }
    const match = (frame) => frame.id === id || (frame.id === null && frame.error);
    const unwrap = (frame) => {
      if (frame.error) throw new RpcError(frame.error);
      return frame.result;
    };
    if (!(response.headers.get("Content-Type") || "").includes("text/event-stream")) {
      const frame = await response.json();
      if (!match(frame)) throw new Error("MCP returned an unexpected response ID.");
      return unwrap(frame);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "",
      data = [];
    try {
      while (true) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
        let cut;
        while ((cut = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, cut).replace(/\r$/, "");
          buffer = buffer.slice(cut + 1);
          if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
          if (line === "" && data.length) {
            const text = data.join("\n");
            data = [];
            if (!text.trim()) continue;
            const frame = JSON.parse(text);
            // Progress and log notifications are not shown.
            if (match(frame)) return unwrap(frame);
          }
        }
        if (done) throw new Error("MCP stream ended without a reply.");
      }
    } finally {
      await reader.cancel();
    }
  }
  /** Answer one input request of the server. A question that nobody can answer is declined. */
  async answer(request) {
    if (request.method !== "elicitation/create" || !this.onElicit) return { action: "decline" };
    return this.onElicit(request.params || {});
  }
  /** Call a tool; answer each round of questions and send the call again with all answers. */
  async callTool(name, args = {}) {
    const answers = {};
    let state;
    for (let round = 0; round < ASK_ROUNDS; round++) {
      const params = { name, arguments: args };
      if (Object.keys(answers).length) params.inputResponses = { ...answers };
      if (state !== undefined && state !== null) params.requestState = state;
      const result = await this.request("tools/call", params);
      if (result?.resultType !== "input_required") return result;
      for (const [key, request] of Object.entries(result.inputRequests || {}))
        answers[key] = await this.answer(request);
      state = result.requestState;
    }
    throw new Error(`${name} still asks after ${ASK_ROUNDS} rounds.`);
  }
  async call(name, args = {}) {
    const result = await this.callTool(name, args);
    const text = (result.content || [])
      .filter((block) => block.type === "text")
      .map((block) => block.text)
      .join("\n");
    if (result.isError) throw new ToolError(text || "The server refused this operation.");
    if (text) return JSON.parse(text);
    if (result.structuredContent) return result.structuredContent;
    throw new Error("The tool returned no JSON data.");
  }
}
