import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import TemporaryChat from "./TemporaryChat";
import { isChatEntry, recentMessages, type ChatMessage } from "./temporaryChatClient";

test("temporary chat never takes over account links, projects or saved conversations", () => {
  for (const path of ["/", "/chat", "/coworker/"]) assert.ok(isChatEntry(new URL(path, "https://rukh.test")));
  for (const path of ["/login", "/writing", "/fly", "/workspaces", "/auth/callback", "/?code=secret",
    "/#access_token=secret", "/coworker?view=projects", "/coworker?conversation=saved", "/coworker/conversations/id"]) {
    assert.equal(isChatEntry(new URL(path, "https://rukh.test")), false, path);
  }
});

test("bound context by whole turns, keeping the latest user message", () => {
  const history: ChatMessage[] = Array.from({ length: 12 }, (_, i) => ({ role: i % 2 ? "assistant" : "user", content: String(i) }));
  const latest = { role: "user", content: "next" } as const;
  assert.deepEqual(recentMessages(history, latest), [...history.slice(-8), latest]);
  assert.deepEqual(recentMessages([{ ...latest, content: "a".repeat(4000) }, { role: "assistant", content: "b".repeat(12000) }], latest), [latest]);
});

async function withChat(send: typeof fetch, run: (tree: ReactTestRenderer) => Promise<void>) {
  const previous = globalThis.fetch;
  globalThis.fetch = send;
  let tree: ReactTestRenderer;
  try {
    await act(async () => { tree = create(<TemporaryChat />); });
    await run(tree!);
  } finally {
    await act(async () => tree?.unmount());
    globalThis.fetch = previous;
  }
}
const text = (tree: ReactTestRenderer) => JSON.stringify(tree.toJSON());
const input = (tree: ReactTestRenderer) => tree.root.findByType("textarea");
async function typeAndSend(tree: ReactTestRenderer, value: string) {
  await act(async () => input(tree).props.onChange({ target: { value } }));
  await act(async () => { await tree.root.findByType("form").props.onSubmit({ preventDefault() {} }); });
}

test("send and follow up in Bangla with no database request, then clear the conversation", async () => {
  const bodies: unknown[] = [];
  await withChat(async (url, options) => {
    assert.equal(url, "/api/chat");
    assert.equal(options?.method, "POST");
    assert.equal(new Headers(options?.headers).has("authorization"), false);
    bodies.push(JSON.parse(String(options?.body)));
    return Response.json({ reply: "ঢাকা", truncated: false });
  }, async tree => {
    await typeAndSend(tree, "  বাংলাদেশের রাজধানী কী? ");
    assert.match(text(tree), /ঢাকা/);
    await typeAndSend(tree, "In English?");
    assert.deepEqual(bodies[1], { messages: [
      { role: "user", content: "বাংলাদেশের রাজধানী কী?" },
      { role: "assistant", content: "ঢাকা" },
      { role: "user", content: "In English?" },
    ] });
    await act(async () => tree.root.findByProps({ "aria-label": "New chat" }).props.onClick());
    assert.doesNotMatch(text(tree), /ঢাকা/);
    await typeAndSend(tree, "Again");
    assert.deepEqual(bodies[2], { messages: [{ role: "user", content: "Again" }] });
  });
});

test("errors keep the draft, filter raw details and never auto-retry", async () => {
  let calls = 0;
  await withChat(async () => {
    calls++;
    return new Response("sensitive provider details", { status: 429 });
  }, async tree => {
    await typeAndSend(tree, "my question");
    assert.equal(input(tree).props.value, "my question");
    assert.match(tree.root.findByProps({ role: "alert" }).children.join(""), /minute/);
    assert.doesNotMatch(text(tree), /sensitive provider details/);
    assert.equal(calls, 1);
  });
});

test("double submit sends once and a late reply cannot overwrite a new chat", async () => {
  let resolve: (value: Response) => void;
  let calls = 0;
  let signal: AbortSignal;
  await withChat(async (_, options) => {
    signal = options!.signal!;
    calls++;
    return new Promise<Response>(done => { resolve = done; });
  }, async tree => {
    await act(async () => input(tree).props.onChange({ target: { value: "this message" } }));
    let pending: Promise<void>;
    await act(async () => {
      const submit = tree.root.findByType("form").props.onSubmit;
      pending = submit({ preventDefault() {} });
      submit({ preventDefault() {} });
    });
    assert.equal(calls, 1);
    await act(async () => tree.root.findByProps({ "aria-label": "New chat" }).props.onClick());
    assert.equal(signal!.aborted, true);
    await act(async () => { resolve!(Response.json({ reply: "stale" })); await pending; });
    assert.doesNotMatch(text(tree), /stale|this message/);
  });
});
