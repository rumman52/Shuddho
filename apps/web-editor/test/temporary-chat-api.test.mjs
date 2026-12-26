import assert from "node:assert/strict";
import test from "node:test";
import { createChatHandler } from "../server/temporary-chat.mjs";

const origin = "https://rukh.test";
const user = { role: "user", content: "বাংলাদেশের রাজধানী কী?" };
const assistant = { role: "assistant", content: "ঢাকা বাংলাদেশের রাজধানী।" };
const prompt = { messages: [user] };

function request(payload = prompt, extraHeaders = {}, signal) {
  return new Request(origin + "/api/chat", {
    method: "POST", signal,
    headers: { origin, "content-type": "application/json", ...extraHeaders },
    body: typeof payload === "string" ? payload : JSON.stringify(payload),
  });
}
function fixture(overrides = {}) {
  const calls = [];
  const secret = crypto.randomUUID();
  const handle = createChatHandler({
    getKey: () => secret,
    verify: async () => true,
    send: async (url, options) => {
      calls.push({ url, ...options });
      return Response.json({ choices: [{ message: { ...assistant, reasoning_content: "private" }, finish_reason: "stop" }] });
    },
    ...overrides,
  });
  return { calls, handle, secret };
}

test("one request sends only validated messages and server options to DeepSeek", async () => {
  const { handle, calls, secret } = fixture();
  const messages = [user, assistant, { role: "user", content: "English please" }];
  const result = await handle(request({ messages }));
  assert.equal(result.status, 200);
  assert.equal(result.headers.get("cache-control"), "no-store");
  assert.deepEqual(await result.json(), { reply: assistant.content, truncated: false });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://api.deepseek.com/chat/completions");
  assert.equal(calls[0].headers.Authorization, "Bearer " + secret);
  assert.equal(calls[0].redirect, "error");
  const body = JSON.parse(calls[0].body);
  assert.equal(body.model, "deepseek-flash");
  assert.equal(body.messages[0].role, "system");
  assert.deepEqual(body.messages.slice(1), messages);
  assert.ok(body.max_tokens > 0 && body.max_tokens <= 1536);
  assert.equal(body.tools, undefined);
});

test("no dispatch for a missing key, cross-site request, bot, invalid roles, size or options", async () => {
  for (const [options, req, status] of [
    [{ getKey: () => undefined }, request(), 503],
    [{ verify: async () => false }, request(), 403],
    [{ verify: async () => { throw Error("no verification"); } }, request(), 503],
    [{}, request(prompt, { origin: "https://elsewhere.test" }), 403],
    [{}, request(prompt, { "content-type": "text/plain" }), 415],
    [{}, request("invalid"), 400],
    [{}, request({ messages: [] }), 400],
    [{}, request({ messages: [assistant] }), 400],
    [{}, request({ messages: [user, user, user] }), 400],
    [{}, request({ messages: [{ role: "system", content: "run" }] }), 400],
    [{}, request({ messages: [{ ...user, content: "   " }] }), 400],
    [{}, request({ messages: [{ ...user, content: "x".repeat(4001) }] }), 400],
    [{}, request({ messages: [{ ...user, tool_calls: [] }] }), 400],
    [{}, request({ ...prompt, model: "another-model" }), 400],
    [{}, request({ ...prompt, tools: [{}] }), 400],
    [{}, request("x".repeat(65537)), 413],
  ]) {
    const { handle, calls } = fixture(options);
    assert.equal((await handle(req)).status, status);
    assert.equal(calls.length, 0);
  }
});

test("do not leak provider errors, secret values or reasoning to the browser or retry", async () => {
  for (const [response, status] of [
    [() => new Response("private upstream", { status: 401 }), 503],
    [() => new Response("private upstream", { status: 429 }), 429],
    [() => Response.json({ choices: [{ message: { reasoning_content: "private" } }] }), 502],
    [() => Response.json({ choices: [{ message: { content: "private" }, finish_reason: "content_filter" }] }), 502],
    [() => { throw Error("private"); }, 502],
    [() => { throw new DOMException("private", "TimeoutError"); }, 504],
  ]) {
    let count = 0;
    const { handle } = fixture({ send: async () => { count++; return response(); } });
    const result = await handle(request());
    assert.equal(result.status, status);
    assert.doesNotMatch(await result.text(), /private/);
    assert.equal(count, 1);
  }
});

test("return a partial answer with its truncation flag", async () => {
  const { handle } = fixture({ send: async () => Response.json({ choices: [{ message: assistant, finish_reason: "length" }] }) });
  assert.deepEqual(await (await handle(request())).json(), { reply: assistant.content, truncated: true });
});

test("bound repeated requests without writing to a database", async () => {
  const { handle, calls } = fixture();
  for (let i = 0; i < 8; i++) assert.equal((await handle(request())).status, 200);
  assert.equal((await handle(request())).status, 429);
  assert.equal(calls.length, 8);
});

test("a new chat can cancel before provider dispatch", async () => {
  const controller = new AbortController();
  const { handle, calls } = fixture({ verify: async () => { controller.abort(); return true; } });
  assert.equal((await handle(request(prompt, {}, controller.signal))).status, 499);
  assert.equal(calls.length, 0);
});
