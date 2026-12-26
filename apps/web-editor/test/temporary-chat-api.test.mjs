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

test("verification timeout settles without dispatching after a late verification", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const verification = Promise.withResolvers();
  const started = Promise.withResolvers();
  const { handle, calls } = fixture({ verify: () => { started.resolve(); return verification.promise; } });
  let result;
  const pending = handle(request()).then(response => { result = response; });
  await started.promise;
  t.mock.timers.tick(8000);
  await new Promise(resolve => setImmediate(resolve));
  try {
    assert.equal(result?.status, 504);
    assert.equal(calls.length, 0);
  } finally {
    verification.resolve(true);
    await pending;
  }
  assert.equal(calls.length, 0);
});

test("canceling during a hung verification settles before verification returns", async () => {
  const verification = Promise.withResolvers();
  const started = Promise.withResolvers();
  const controller = new AbortController();
  const { handle, calls } = fixture({ verify: () => { started.resolve(); return verification.promise; } });
  let result;
  const pending = handle(request(prompt, {}, controller.signal)).then(response => { result = response; });
  await started.promise;
  controller.abort();
  await new Promise(resolve => setImmediate(resolve));
  try {
    assert.equal(result?.status, 499);
  } finally {
    verification.resolve(true);
    await pending;
  }
  assert.equal(calls.length, 0);
});

test("diagnostics identify the failed stage without content, credentials or raw errors", async () => {
  for (const options of [
    { verify: async () => { throw Error("private verification details"); } },
    { send: async () => new Response("private upstream details", { status: 401 }) },
  ]) {
    const events = [];
    const { handle, secret } = fixture({ ...options, observe: event => events.push(event) });
    assert.equal((await handle(request())).status, 503);
    assert.ok(events.some(event => event.stage === "verification"));
    const last = events.at(-1);
    assert.equal(last.outcome, "failed");
    assert.equal(last.status, 503);
    assert.ok(last.elapsed_ms >= 0);
    assert.deepEqual(Object.keys(last).sort(), ["elapsed_ms", "event", "outcome", "reason", "stage", "status", ...(options.send ? ["upstream_status"] : [])].sort());
    const serialized = JSON.stringify(events);
    for (const forbidden of [secret, user.content, "private verification details", "private upstream details"]) {
      assert.equal(serialized.includes(forbidden), false);
    }
  }
});

test("provider body wait uses the single 90-second deadline and records received headers", async t => {
  const deadline = new AbortController();
  t.mock.method(AbortSignal, "timeout", milliseconds => {
    assert.equal(milliseconds, 90000);
    return deadline.signal;
  });
  const bodyStarted = Promise.withResolvers();
  const events = [];
  let dispatches = 0;
  const { handle } = fixture({
    observe: event => events.push(event),
    send: async (_, options) => {
      dispatches++;
      return {
        ok: true, status: 200,
        json: () => {
          bodyStarted.resolve();
          return new Promise((_, reject) => options.signal.addEventListener("abort", () => reject(options.signal.reason), { once: true }));
        },
      };
    },
  });
  const pending = handle(request());
  await bodyStarted.promise;
  deadline.abort(new DOMException("Timed out", "TimeoutError"));
  assert.equal((await pending).status, 504);
  assert.equal(dispatches, 1);
  assert.ok(events.some(event => event.stage === "provider_headers" && event.outcome === "received" && event.upstream_status === 200));
  assert.equal(events.at(-1).stage, "provider_body");
  assert.equal(events.at(-1).reason, "timeout");
  assert.equal(events.at(-1).upstream_status, 200);
});
