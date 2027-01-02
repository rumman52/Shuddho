import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import CoworkerWorkspace from "./CoworkerWorkspace";
import ConversationWorkspace from "./ConversationWorkspace";
import ConversationReply from "./ConversationReply";
import GoalWorkspace from "./GoalWorkspace";
import { CoworkerClient, type ConversationMessageRecord, type WorkspaceManifest } from "./client";
import { resolveWorkspaceAccess, WorkspaceAccessContext, type WorkspaceAccess, type WorkspaceAccessState } from "./workspaceAccess";

const free: WorkspaceAccess = { enabled: true, status: "known", tier: "free", allowed_reply_modes: ["free"], default_reply_mode: "free", can_start_work: false };
const paid: WorkspaceAccess = { ...free, tier: "paid", allowed_reply_modes: ["free", "premium"], default_reply_mode: "premium", can_start_work: true };
function access(value: WorkspaceAccess | undefined): WorkspaceAccessState {
  return { ...resolveWorkspaceAccess(value, true), accountId: "account-one" };
}

test("access projections fail closed and a free tier cannot grant Premium or Work", () => {
  for (const value of [null, {}, { ...paid, status: "unknown" }, { ...paid, allowed_reply_modes: ["other"] }]) {
    const result = resolveWorkspaceAccess(value, true);
    assert.equal(result.canStartChat, false);
    assert.equal(result.canStartWork, false);
  }
  assert.equal(resolveWorkspaceAccess(paid, false).canStartWork, false);
  assert.equal(resolveWorkspaceAccess(undefined, true).enabled, false);
  assert.equal(resolveWorkspaceAccess({ enabled: false }, true).canStartWork, true);
  const maliciousFree = resolveWorkspaceAccess({ ...paid, tier: "free" }, true);
  assert.deepEqual(maliciousFree.replyModes, ["free"]);
  assert.equal(maliciousFree.defaultReplyMode, "free");
  assert.equal(maliciousFree.canStartWork, false);
});

const stamp = "2026-12-25T00:00:00Z";
const conversation = { id: "00000000-0000-4000-8000-000000000001", title: "Private chat", message_sequence: 1, created_at: stamp, updated_at: stamp };
const savedMessage: ConversationMessageRecord = { id: "00000000-0000-4000-8000-000000000002", conversation_id: conversation.id, sequence: 1,
  text: "Explain this in Bangla", intent: "chat", selected_sources: [], resource_links: [], created_at: stamp };
const manifest: WorkspaceManifest = { schema_version: 1, workspace_id: "workspace", workspace_name: "Workspace", documents: [], artifacts: [], memory: [],
  revision_sha256: "a".repeat(64), truncated: { documents: false, artifacts: false, memory: false } };

function browser() {
  const previous = globalThis.window;
  globalThis.window = { location: { search: "", pathname: "/coworker", origin: "https://rukh.test" }, setInterval, clearInterval,
    addEventListener() {}, removeEventListener() {}, sessionStorage: { getItem: () => null },
  } as unknown as Window & typeof globalThis;
  return () => { globalThis.window = previous; };
}

test("Free-only Chat bootstrap uses /me readiness without Work catalogs, files or memories", async () => {
  const restore = browser();
  let tree: ReactTestRenderer | undefined;
  const unexpected: string[] = [];
  const workRead = (name: string) => async () => { unexpected.push(name); throw new Error("Paid read should not bootstrap Free Chat"); };
  const client = {
    me: async () => ({ account_id: "account-one", workspace_name: "Workspace", access: free, preferences: {}, usage: { tasks_today: 0 }, limits: { daily_tasks: 10, upload_bytes: 1000 } }),
    conversations: async () => ({ items: [] }),
    runtimeManifest: workRead("work capabilities"),
    createConversation: workRead("create"), appendConversationMessage: workRead("append"), proposeConversationTaskBrief: workRead("brief"),
    list: workRead("tasks"), documents: workRead("documents"), skills: workRead("skills"), workspaceManifest: workRead("sources"), memory: workRead("memory"),
  } as unknown as CoworkerClient;
  try {
    await act(async () => { tree = create(<CoworkerWorkspace client={client} email="free@example.test" signOut={async () => undefined} />); });
    assert.deepEqual(unexpected, []);
    const work = tree!.root.findByProps({ "aria-label": "Work" });
    assert.equal(work.props.disabled, false);
    await act(async () => tree!.root.findByProps({ id: "cw-conversation-message" }).props.onChange({ target: { value: "খসড়া" } }));
    await act(async () => work.props.onClick());
    assert.equal(work.props["aria-pressed"], true);
    assert.equal(tree!.root.findByProps({ "aria-label": "Prepare work" }).props.disabled, true);
    assert.match(JSON.stringify(tree!.toJSON()), /Work requires a paid account/);
    await act(async () => tree!.root.findByProps({ "aria-label": "Message composer" }).props.onSubmit({ preventDefault() {} }));
    assert.deepEqual(unexpected, []);
    await act(async () => tree!.root.findByProps({ "aria-label": "Chat with Rukh" }).props.onClick());
    assert.equal(tree!.root.findByProps({ id: "cw-conversation-message" }).props.value, "খসড়া");
    assert.equal(work.props["aria-pressed"], false);
    assert.equal(tree!.root.findByProps({ "aria-label": "Attach files" }).props.disabled, true);
    const mode = tree!.root.findByProps({ "aria-label": "Chat reply mode" });
    assert.equal(mode.props.value, "free");
    assert.match(JSON.stringify(tree!.toJSON()), /Only this message goes to Groq, Gemini or OpenRouter/);
    assert.deepEqual(mode.findAllByType("option").map(option => option.props.value), ["free"]);
    await act(async () => tree!.root.findByProps({ id: "cw-conversation-message" }).props.onChange({ target: { value: "Hello" } }));
    assert.equal(tree!.root.findByProps({ "aria-label": "Send message" }).props.disabled, false);
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});

test("submitted mode and intent stay fixed while a message append is pending", async () => {
  const restore = browser();
  let tree: ReactTestRenderer | undefined;
  let finishAppend!: (message: ConversationMessageRecord) => void;
  let history: ConversationMessageRecord[] = [];
  let appendIntent: unknown;
  let replyMode: unknown;
  let replyModel: unknown;
  const client = {
    conversations: async () => ({ items: [conversation] }), conversationHistory: async () => ({ items: history }),
    conversationActivityHistory: async () => ({ items: [] }), workspaceManifest: async () => manifest, memory: async () => ({ enabled: false, facts: [] }),
    runtimeManifest: async () => ({ capabilities: { conversation_replies: true } }),
    appendConversationMessage: async (...args: unknown[]) => {
      appendIntent = args[4];
      return new Promise<ConversationMessageRecord>(resolve => { finishAppend = message => { history = [message]; resolve(message); }; });
    },
    replyToConversationMessageStream: async (...args: unknown[]) => { replyMode = args[6]; replyModel = args[7]; return { state: "completed", text: "Answer", reply_mode: args[6] }; },
  } as unknown as CoworkerClient;
  try {
    const context: WorkspaceAccessState = { ...access(paid), freeChat: {
      models: ["gemini", "openrouter"], daily_limit: 20, daily_remaining: 2, reset_at: "2099-01-01T00:00:00+00:00",
    } };
    await act(async () => { tree = create(<WorkspaceAccessContext.Provider value={context}><ConversationWorkspace client={client} openAgent={() => undefined} /></WorkspaceAccessContext.Provider>); });
    assert.match(JSON.stringify(tree!.toJSON()), /DeepSeek or Grok can use chat history/);
    await act(async () => tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.onChange({ target: { value: "free" } }));
    await act(async () => tree!.root.findByProps({ "aria-label": "Free Chat model" }).props.onChange({ target: { value: "gemini" } }));
    await act(async () => tree!.root.findByProps({ id: "cw-conversation-message" }).props.onChange({ target: { value: savedMessage.text } }));
    let submission!: Promise<void>;
    await act(async () => { submission = tree!.root.findByProps({ "aria-label": "Message composer" }).props.onSubmit({ preventDefault() {} }); });
    await act(async () => tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.onChange({ target: { value: "premium" } }));
    await act(async () => { finishAppend(savedMessage); await submission; });
    assert.equal(appendIntent, "chat");
    assert.equal(replyMode, "free");
    assert.equal(replyModel, "gemini");
    assert.equal(tree!.root.findByProps({ "aria-label": "Answer mode" }).children.join(""), "Free Chat");
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});

test("unknown access preserves saved Premium answer readback and sends no new reply", async () => {
  const restore = browser();
  let tree: ReactTestRenderer | undefined;
  let calls = 0;
  const message = { ...savedMessage, assistant_reply: { state: "completed" as const, text: "Saved premium answer", reply_mode: "premium" as const } };
  const client = {
    conversations: async () => ({ items: [conversation] }), conversationHistory: async () => ({ items: [message] }),
    conversationActivityHistory: async () => ({ items: [] }), runtimeManifest: async () => ({ capabilities: { conversation_replies: true } }),
    replyToConversationMessageStream: async () => { calls++; },
  } as unknown as CoworkerClient;
  try {
    await act(async () => { tree = create(<WorkspaceAccessContext.Provider value={resolveWorkspaceAccess(null, false)}><ConversationWorkspace client={client} openAgent={() => undefined} /></WorkspaceAccessContext.Provider>); });
    await act(async () => tree!.root.findByType(ConversationReply).props.retry());
    assert.equal(calls, 0);
    assert.equal(tree!.root.findByProps({ "aria-label": "Answer mode" }).children.join(""), "Premium Chat");
    assert.ok(tree!.root.findAllByType("button").some(button => button.children.includes("Delete conversation") && !button.props.disabled));
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});

test("one exhausted allowance blocks each free model but preserves drafts and refreshes", async () => {
  const restore = browser();
  let tree: ReactTestRenderer | undefined;
  let refreshes = 0;
  let writes = 0;
  const client = {
    conversations: async () => ({ items: [] }),
    runtimeManifest: async () => ({ capabilities: { conversation_replies: true } }),
    createConversation: async () => { writes++; },
  } as unknown as CoworkerClient;
  const context: WorkspaceAccessState = { ...access(free), refreshAccess: () => { refreshes++; },
    freeChat: { models: ["gemini", "openrouter"], daily_limit: 2, daily_remaining: 0, reset_at: "2099-01-01T00:00:00+00:00" } };
  try {
    await act(async () => { tree = create(<WorkspaceAccessContext.Provider value={context}><ConversationWorkspace client={client} openAgent={() => undefined} /></WorkspaceAccessContext.Provider>); });
    await act(async () => tree!.root.findByProps({ id: "cw-conversation-message" }).props.onChange({ target: { value: "Private draft" } }));
    for (const value of ["", "gemini", "openrouter"]) {
      await act(async () => tree!.root.findByProps({ "aria-label": "Free Chat model" }).props.onChange({ target: { value } }));
      assert.equal(tree!.root.findByProps({ "aria-label": "Send message" }).props.disabled, true);
      await act(async () => tree!.root.findByProps({ "aria-label": "Message composer" }).props.onSubmit({ preventDefault() {} }));
      assert.equal(tree!.root.findByProps({ id: "cw-conversation-message" }).props.value, "Private draft");
    }
    await act(async () => tree!.root.findAllByType("button").find(button => button.children.includes("Refresh models"))!.props.onClick());
    assert.equal(refreshes, 1);
    assert.equal(writes, 0);
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});

test("client serializes only intent and mode preferences and validates streamed modes", async () => {
  const previous = globalThis.fetch;
  const bodies: unknown[] = [];
  globalThis.fetch = (async (_url, options) => {
    bodies.push(JSON.parse(String(options?.body)));
    return new Response(JSON.stringify({ state: "completed", text: "Answer", reply_mode: "free" }), { headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;
  try {
    const client = new CoworkerClient("/backend", async () => "token");
    await client.appendConversationMessage(conversation.id, savedMessage.text, "request-key", [], "chat");
    await client.replyToConversationMessage(conversation.id, savedMessage.id, 1, undefined, undefined, "free");
    assert.deepEqual(bodies, [{ text: savedMessage.text, client_request_key: "request-key", selected_resource_ids: [], intent: "chat" }, { expected_sequence: 1, reply_mode: "free" }]);
    await client.replyToConversationMessage(conversation.id, savedMessage.id, 1, undefined, undefined, "free", "openrouter");
    await assert.rejects(client.replyToConversationMessageStream(conversation.id, savedMessage.id, 1, () => undefined, undefined, undefined, "free", "gemini"));
    await client.replyToConversationMessage(conversation.id, savedMessage.id, 1, undefined, undefined, "premium", "gemini");
    assert.deepEqual(bodies.slice(2), [
      { expected_sequence: 1, reply_mode: "free", free_model: "openrouter" },
      { expected_sequence: 1, reply_mode: "free", free_model: "gemini" },
      { expected_sequence: 1, reply_mode: "premium" },
    ]);
    globalThis.fetch = (async () => new Response('event: final\ndata: {"state":"completed","text":"answer","reply_mode":"other"}\n\n', { headers: { "Content-Type": "text/event-stream" } })) as typeof fetch;
    await assert.rejects(client.replyToConversationMessageStream(conversation.id, savedMessage.id, 1, () => undefined, undefined, undefined, "free"), /invalid reply/);
  } finally { globalThis.fetch = previous; }
});

test("downgraded Work history keeps pause and cancel while blocking new work and resume", async () => {
  const goal = { id: "goal-one", objective: "Saved goal", success_criteria: [], constraints: [], timezone: "UTC", revision: 1,
    state: "active", milestones: [], budget: { max_runs: 10 }, authorized_resources: [], run_links: [], created_at: stamp, updated_at: stamp };
  const transitions: string[] = [];
  let runs = 0;
  const client = {
    goals: async () => ({ enabled: true, goals: [goal] }),
    personalSuggestionPreferences: async () => ({ available: false }), personalSuggestions: async () => ({ suggestions: [] }),
    transitionGoal: async (_id: string, _revision: number, action: string) => { transitions.push(action); return { ...goal, state: action === "pause" ? "paused" : "cancelled", revision: 2 }; },
    runGoal: async () => { runs++; },
  } as unknown as CoworkerClient;
  const render = (value: WorkspaceAccess) => <WorkspaceAccessContext.Provider value={access(value)}><GoalWorkspace client={client} openAgent={() => undefined} openAutomations={() => undefined} /></WorkspaceAccessContext.Provider>;
  let tree!: ReactTestRenderer;
  const button = (label: string) => tree.root.findAllByType("button").find(node => node.children.includes(label))!;
  try {
    await act(async () => { tree = create(render(paid)); });
    assert.equal(button("Run bounded work now").props.disabled, false);
    await act(async () => tree.update(render(free)));
    assert.equal(button("Run bounded work now").props.disabled, true);
    assert.equal(button("Revise").props.disabled, true);
    await act(async () => button("Run bounded work now").props.onClick());
    assert.equal(runs, 0);
    assert.equal(button("Pause").props.disabled, false);
    await act(async () => button("Pause").props.onClick());
    assert.equal(button("Resume").props.disabled, true);
    await act(async () => button("Resume").props.onClick());
    await act(async () => button("Cancel goal").props.onClick());
    assert.deepEqual(transitions, ["pause", "cancel"]);
  } finally { if (tree) await act(async () => tree.unmount()); }
});

test("paid Free Chat blocks selected file context without silently removing it", async () => {
  const restore = browser();
  let tree: ReactTestRenderer | undefined;
  let appends = 0;
  const sourceManifest = { ...manifest, documents: [{ document_id: "document-one", version_id: "version-one", name: "private.txt", version: 1, sha256: "b".repeat(64), available: true, trust: "untrusted_source" }] };
  const client = {
    conversations: async () => ({ items: [conversation] }), conversationHistory: async () => ({ items: [] }),
    conversationActivityHistory: async () => ({ items: [] }), workspaceManifest: async () => sourceManifest, memory: async () => ({ enabled: false, facts: [] }),
    runtimeManifest: async () => ({ capabilities: { conversation_replies: true, grounded_conversation_replies: true } }),
    appendConversationMessage: async () => { appends++; return savedMessage; },
  } as unknown as CoworkerClient;
  try {
    await act(async () => { tree = create(<WorkspaceAccessContext.Provider value={access(paid)}><ConversationWorkspace client={client} openAgent={() => undefined} /></WorkspaceAccessContext.Provider>); });
    const source = tree!.root.findAllByType("input").find(node => node.props.type === "checkbox")!;
    await act(async () => source.props.onChange({ target: { checked: true } }));
    await act(async () => tree!.root.findByProps({ id: "cw-conversation-message" }).props.onChange({ target: { value: "Summarize this" } }));
    await act(async () => tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.onChange({ target: { value: "free" } }));
    assert.equal(tree!.root.findByProps({ "aria-label": "Send message" }).props.disabled, true);
    assert.ok(tree!.root.findByProps({ "aria-label": "Remove private.txt" }));
    await act(async () => tree!.root.findByProps({ "aria-label": "Message composer" }).props.onSubmit({ preventDefault() {} }));
    assert.equal(appends, 0);
    await act(async () => tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.onChange({ target: { value: "premium" } }));
    assert.equal(tree!.root.findByProps({ "aria-label": "Send message" }).props.disabled, false);
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});

test("reply mode preference belongs to the authenticated account", async () => {
  const restore = browser();
  let tree: ReactTestRenderer | undefined;
  const client = {
    conversations: async () => ({ items: [] }), workspaceManifest: async () => manifest, memory: async () => ({ enabled: false, facts: [] }),
    runtimeManifest: async () => ({ capabilities: { conversation_replies: true } }),
  } as unknown as CoworkerClient;
  const render = (accountId: string) => <WorkspaceAccessContext.Provider value={{ ...access(paid), accountId }}><ConversationWorkspace client={client} openAgent={() => undefined} /></WorkspaceAccessContext.Provider>;
  try {
    await act(async () => { tree = create(render("one")); });
    await act(async () => tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.onChange({ target: { value: "free" } }));
    await act(async () => tree!.update(render("two")));
    assert.equal(tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.value, "premium");
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});

test("only entitlement errors notify access refresh listeners and a failure is never retried", async () => {
  const previous = globalThis.fetch;
  let calls = 0;
  let refreshed = 0;
  let code = "paid_access_required";
  globalThis.fetch = (async () => { calls++; return new Response(JSON.stringify({ error: { code, message: "Denied" } }), { status: 403 }); }) as typeof fetch;
  const client = new CoworkerClient("/backend", async () => "token");
  const stop = client.onAccessDenied(() => { refreshed++; });
  try {
    await assert.rejects(client.replyToConversationMessage(conversation.id, savedMessage.id, 1));
    assert.equal(calls, 1);
    assert.equal(refreshed, 1);
    code = "feature_disabled";
    await assert.rejects(client.replyToConversationMessage(conversation.id, savedMessage.id, 1));
    assert.equal(refreshed, 1);
    stop();
    code = "entitlement_unavailable";
    await assert.rejects(client.replyToConversationMessage(conversation.id, savedMessage.id, 1));
    assert.equal(refreshed, 1);
  } finally { stop(); globalThis.fetch = previous; }
});

for (const rollback of [false, true]) {
  test(`an explicit Free preference never becomes paid after ${rollback ? "flag-off rollback" : "Free route closure"}`, async () => {
    const restore = browser();
    let tree: ReactTestRenderer | undefined;
    let appends = 0;
    const client = {
      conversations: async () => ({ items: [conversation] }), conversationHistory: async () => ({ items: [] }),
      conversationActivityHistory: async () => ({ items: [] }), workspaceManifest: async () => manifest, memory: async () => ({ enabled: false, facts: [] }),
      runtimeManifest: async () => ({ capabilities: { conversation_replies: true } }),
      appendConversationMessage: async () => { appends++; return savedMessage; },
    } as unknown as CoworkerClient;
    const render = (value: WorkspaceAccess | undefined) => <WorkspaceAccessContext.Provider value={access(value)}><ConversationWorkspace client={client} openAgent={() => undefined} /></WorkspaceAccessContext.Provider>;
    try {
      await act(async () => { tree = create(render(paid)); });
      await act(async () => tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.onChange({ target: { value: "free" } }));
      await act(async () => tree!.root.findByProps({ id: "cw-conversation-message" }).props.onChange({ target: { value: "Keep this free" } }));
      await act(async () => tree!.update(render(rollback ? undefined : { ...paid, allowed_reply_modes: ["premium"], default_reply_mode: "premium" })));
      assert.equal(tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.value, "free");
      assert.equal(tree!.root.findByProps({ "aria-label": "Send message" }).props.disabled, true);
      await act(async () => tree!.root.findByProps({ "aria-label": "Message composer" }).props.onSubmit({ preventDefault() {} }));
      assert.equal(appends, 0);
      if (rollback) {
        await act(async () => tree!.root.findAllByType("button").find(button => button.children.includes("Use standard Chat"))!.props.onClick());
      } else {
        await act(async () => tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.onChange({ target: { value: "premium" } }));
      }
      assert.equal(tree!.root.findByProps({ "aria-label": "Send message" }).props.disabled, false);
      assert.equal(appends, 0, "a mode choice alone never starts a message or inference");
    } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
  });
}

test("workspace retry reloads the failed account read and restores Free Chat", async () => {
  const restore = browser();
  let tree: ReactTestRenderer | undefined;
  let attempts = 0;
  const client = {
    me: async () => {
      if (++attempts === 1) throw new Error("Temporarily unavailable");
      return { account_id: "account-one", workspace_name: "Workspace", access: free, preferences: {}, usage: { tasks_today: 0 }, limits: { daily_tasks: 10, upload_bytes: 1000 } };
    },
    conversations: async () => ({ items: [] }),
    runtimeManifest: async () => ({ capabilities: {} }),
  } as unknown as CoworkerClient;
  try {
    await act(async () => { tree = create(<CoworkerWorkspace client={client} email="free@example.test" signOut={async () => undefined} />); });
    const retry = tree!.root.findAllByType("button").find(b => b.children.join("") === "Try again");
    assert.ok(retry);
    await act(async () => retry.props.onClick());
    assert.equal(attempts, 2);
    assert.equal(tree!.root.findByProps({ "aria-label": "Chat reply mode" }).props.value, "free");
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});

test("a failed skills catalog keeps retained tasks visible and blocks new drafts until retry", async () => {
  const restore = browser();
  let tree: ReactTestRenderer | undefined;
  let available = false;
  const started: string[] = [];
  const task = { id: "retained", instruction: "Saved report", state: "completed", created_at: stamp, output_language: "bn" };
  const client = {
    me: async () => ({ account_id: "owner", workspace_name: "Workspace", access: paid, preferences: {}, usage: { tasks_today: 0 }, limits: { daily_tasks: 10, upload_bytes: 1000 } }),
    conversations: async () => ({ items: [] }),
    list: async () => ({ tasks: [task] }),
    documents: async () => ({ documents: [] }),
    skills: async () => {
      if (!available) throw new Error("Catalog unavailable");
      return { skills: [{ id: "report_email", name: "Draft", instruction: "Write a report" }], upload_formats: ["txt"] };
    },
    watch: async (id: string) => { started.push(id); },
  } as unknown as CoworkerClient;
  try {
    window.location.search = "?view=drafts";
    await act(async () => { tree = create(<CoworkerWorkspace client={client} email="paid@example.test" signOut={async () => undefined} />); });
    assert.deepEqual(started, ["retained"]);
    const upload = () => tree!.root.findByProps({ type: "file" });
    assert.equal(upload().props.disabled, true);
    available = true;
    const retry = tree!.root.findAllByType("button").find(b => b.children.join("") === "Retry workspace data");
    assert.ok(retry);
    await act(async () => retry.props.onClick());
    assert.equal(upload().props.disabled, false);
    assert.equal(upload().props.accept, ".txt");
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});

test("chat distinguishes a pending profile from a failed refresh and never reuses stale access", async () => {
  const restore = browser();
  let tree: ReactTestRenderer | undefined;
  let reads = 0;
  let succeed!: () => void;
  let fail!: () => void;
  const client = {
    me: () => new Promise((resolve, reject) => {
      reads++;
      succeed = () => resolve({ account_id: "test", workspace_name: "Test", access: free,
        preferences: {}, usage: { tasks_today: 0 }, limits: { daily_tasks: 1, upload_bytes: 1 } });
      fail = () => reject(new Error("Workspace timed out"));
    }),
    conversations: async () => ({ items: [] }),
    runtimeManifest: async () => ({ capabilities: { conversation_replies: true } }),
  } as unknown as CoworkerClient;
  const view = () => JSON.stringify(tree!.toJSON());
  const send = () => tree!.root.findByProps({ "aria-label": "Message composer" }).findByProps({ type: "submit" });
  const events = new EventTarget();
  window.addEventListener = events.addEventListener.bind(events);
  window.removeEventListener = events.removeEventListener.bind(events);
  const focus = () => { events.dispatchEvent(new Event("focus")); };
  try {
    await act(async () => { tree = create(<CoworkerWorkspace client={client} email="test@example.test" signOut={async () => undefined} />); });
    assert.match(view(), /Connecting to your workspace/);
    await act(async () => focus());
    assert.equal(reads, 1, "focus must not restart a pending connection");
    assert.doesNotMatch(view(), /Access unavailable|Refresh access/);
    await act(async () => tree!.root.findByProps({ id: "cw-conversation-message" }).props.onChange({ target: { value: "Hello" } }));
    assert.equal(send().props.disabled, true);
    await act(async () => succeed());
    assert.equal(send().props.disabled, false);
    await act(async () => focus());
    assert.equal(send().props.disabled, true);
    await act(async () => fail());
    assert.match(view(), /Refresh access/);
    assert.doesNotMatch(view(), /Connecting to your workspace/);
    assert.equal(send().props.disabled, true);
    await act(async () => tree!.root.findAllByType("button").find(button => button.children.includes("Refresh access"))!.props.onClick());
    await act(async () => succeed());
    assert.equal(send().props.disabled, false);
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});

test("Work can recover a failed capability read and switching back preserves the chosen free route", async () => {
  const restore = browser();
  let calls = 0;
  let writes = 0;
  let tree: ReactTestRenderer | undefined;
  const client = {
    conversations: async () => ({ items: [] }), workspaceManifest: async () => manifest, memory: async () => ({ enabled: false, facts: [] }),
    runtimeManifest: async () => {
      if (++calls === 1) throw new Error("Offline");
      return { capabilities: { agent_runtime: true, runtime_v3: true }, editor_route_support: { conversation_task_briefs: true } };
    },
    createConversation: async () => { writes++; },
  } as unknown as CoworkerClient;
  const render = (state: WorkspaceAccessState) => <WorkspaceAccessContext.Provider value={state}>
    <ConversationWorkspace client={client} openAgent={() => undefined} initialDraft="রিপোর্ট লিখুন" />
  </WorkspaceAccessContext.Provider>;
  try {
    await act(async () => { tree = create(render(access(paid))); });
    const button = (label: string) => tree!.root.findByProps({ "aria-label": label });
    await act(async () => button("Chat reply mode").props.onChange({ target: { value: "free" } }));
    await act(async () => button("Work").props.onClick());
    assert.equal(button("Prepare work").props.disabled, true);
    await act(async () => button("Retry Work connection").props.onClick());
    assert.equal(calls, 2);
    assert.equal(button("Prepare work").props.disabled, false);
    await act(async () => tree!.update(render(access(free))));
    assert.equal(button("Prepare work").props.disabled, true);
    await act(async () => button("Message composer").props.onSubmit({ preventDefault() {} }));
    assert.equal(writes, 0);
    await act(async () => button("Chat with Rukh").props.onClick());
    assert.equal(button("Chat reply mode").props.value, "free");
    assert.equal(button("Send message").props.disabled, false);
    assert.equal(tree!.root.findByProps({ id: "cw-conversation-message" }).props.value, "রিপোর্ট লিখুন");
  } finally { if (tree) await act(async () => tree!.unmount()); restore(); }
});
