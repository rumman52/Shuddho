import assert from "node:assert/strict";
import test from "node:test";
import { createHash, randomUUID } from "node:crypto";
import { setTimeout as delay } from "node:timers/promises";
import React from "react";
import { act, create, type ReactTestInstance, type ReactTestRenderer } from "react-test-renderer";
import Editor from "../src/App";
import { CoworkerClient, WorkspaceError } from "../../web-editor/src/coworker/client";
import "./document-lifecycle.cases";

const projectId = "00000000-0000-4000-8000-000000000002";
const conversationId = "00000000-0000-4000-8000-000000000003";
const artifactId = "00000000-0000-4000-8000-000000000004";
const now = "2026-12-06T00:00:00Z";
const sha256 = (text: string) => createHash("sha256").update(text).digest("hex");
const storage = () => {
  const values = new Map<string, string>();
  return { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => { values.set(key, value); }, removeItem: (key: string) => { values.delete(key); } };
};

function visibleAlertText(tree: ReactTestRenderer): string {
  // The renderer includes hidden panels. They cannot satisfy an accessible recovery alert.
  return tree.root.findAllByProps({ role: "alert" }).filter(node => {
    for (let ancestor: ReactTestInstance | null = node; ancestor; ancestor = ancestor.parent) {
      if (ancestor.props.hidden || ancestor.props["aria-hidden"] === true || ancestor.props["aria-hidden"] === "true"
        || (ancestor.type === "details" && !ancestor.props.open)) return false;
    }
    return true;
  }).flatMap(node => node.children).join(" ");
}

async function withEditor(options: { anonymous?: boolean; noAuth?: boolean; localDraft?: string; delayInitialSession?: boolean; initialSessionFailure?: "error" | "reject"; accessTier?: "free" | "unknown"; search?: string; existing?: boolean; loseMessage?: boolean; loseUpload?: boolean; loseCreate?: boolean; loseLink?: "conversation" | "document"; pauseUpload?: boolean; stale?: "unrelated" | "changed"; unavailableArtifact?: boolean; staleMetadata?: boolean; listedBinaryArtifact?: boolean; listedSourceFile?: boolean; pauseDownload?: boolean; binaryArtifactDetail?: boolean; lifecycle?: boolean; listedTextSource?: boolean; loseVersion?: boolean; pauseVersion?: boolean } = {}, run: (fixture: any) => Promise<void>) {
  const originals = { window: globalThis.window, fetch: globalThis.fetch };
  const proto = CoworkerClient.prototype as unknown as Record<string, unknown>;
  const originalsByMethod = new Map<string, unknown>();
  const sessionStorage = storage();
  if (options.localDraft) sessionStorage.setItem("rukh-editor-local-draft:v1", JSON.stringify({ version: 1, text: options.localDraft }));
  const location = { origin: "https://rukh.test", pathname: "/writing", search: options.search ?? `?project=${projectId}`,
    get href() { return this.origin + this.pathname + this.search; },
    assign: (url: string) => { state.destinations.push({ url, resources: structuredClone(state.project.resources) }); },
  };
  globalThis.window = { location, history: { replaceState: (_: unknown, _title: string, url: string) => { location.search = new URL(url).search; } },
    localStorage: storage(), sessionStorage, setTimeout, clearTimeout, addEventListener() {}, removeEventListener() {}, confirm: () => true,
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
  } as unknown as Window & typeof globalThis;
  globalThis.fetch = async () => new Response(JSON.stringify({ ok: true, preferences: {}, suggestions: [], warnings: [] }), { status: 200, headers: { "content-type": "application/json" } });
  let session: { user: { id: string }; access_token: string } | null = options.anonymous
    ? null : { user: { id: "owner-a" }, access_token: "test-owner-token" };
  let initialSessionRequested = false;
  const authListeners = new Set<(event: string, next: typeof session) => void>();
  (globalThis as any).__writingTestAuth = options.noAuth ? null : { auth: {
    getSession: async () => {
      if (options.initialSessionFailure === "reject") throw new Error("Session unavailable");
      if (options.initialSessionFailure === "error") return { data: { session: null }, error: new Error("Session unavailable") };
      if (options.delayInitialSession && !initialSessionRequested) {
        initialSessionRequested = true;
        const initial = session;
        return new Promise(resolve => { state.releaseInitialSession = () => resolve({ data: { session: initial }, error: null }); });
      }
      return { data: { session }, error: null };
    },
    onAuthStateChange: (callback: (event: string, next: typeof session) => void) => {
      authListeners.add(callback);
      return { data: { subscription: { unsubscribe() { authListeners.delete(callback); } } } };
    },
  } };
  const state: any = {
    documents: new Map(), conversations: new Map(), messages: new Map(), uploadKeys: new Map(), createKeys: new Map(), messageKeys: new Map(),
    uploads: 0, creates: 0, appends: 0, destinations: [], metadataReads: 0, documentMetadataReads: 0, downloads: 0, pendingDownloads: [], staleMetadata: options.staleMetadata,
    loseMessage: options.loseMessage, loseUpload: options.loseUpload, loseCreate: options.loseCreate, loseLink: options.loseLink, stale: options.stale,
    project: { id: projectId, name: "Writing project", description: "Original project instructions", revision: 1, created_at: now, updated_at: now,
      resources: options.existing ? [{ resource_type: "conversation", resource_id: conversationId, title: "Original chat" }] : [] },
    artifactText: "একই প্রকল্পে ফিরে যান।",
    versionKeys: new Map(), versions: new Map(), versionWrites: 0, loseVersion: options.loseVersion,
  };
  if (options.listedSourceFile) state.documents.set("00000000-0000-4000-8000-000000000006", {
    id: "00000000-0000-4000-8000-000000000006", filename: "private-source.pdf",
    kind: "pdf", byte_size: 20, sha256: "a".repeat(64), state: "uploaded", created_at: now,
  });
  if (options.listedTextSource) {
    const text = "Original বাংলা document";
    const source = { id: "00000000-0000-4000-8000-000000000006", version_id: randomUUID(), filename: "source.txt", text,
      kind: "txt", byte_size: Buffer.byteLength(text), sha256: sha256(text), state: "uploaded", created_at: now,
      version: 1, revision: 1, current_version: true, expires_at: new Date(Date.now() + 3600000).toISOString(), restorable: true };
    state.documents.set(source.id, source); state.versions.set(source.id, [source]);
  }
  const downloadFile = async (_file: unknown, signal?: AbortSignal) => {
    state.downloads++;
    if (options.pauseDownload) await new Promise<void>((resolve, reject) => {
      state.pendingDownloads.push({ signal, resolve, reject });
    });
  };
  const chat = (id: string, title: string) => ({ id, title, message_sequence: 0, created_at: now, updated_at: now });
  if (options.existing) state.conversations.set(conversationId, chat(conversationId, "Original chat"));
  const methods: Record<string, unknown> = {
    me: async () => ({ account_id: session!.user.id, ...(options.accessTier ? { access: {
      enabled: true, status: options.accessTier === "unknown" ? "unknown" : "known", tier: options.accessTier,
      allowed_reply_modes: options.accessTier === "free" ? ["free"] : [], default_reply_mode: options.accessTier === "free" ? "free" : null, can_start_work: false,
    } } : {}) }),
    runtimeManifest: async () => ({
      capabilities: { conversations: true, artifact_services: true, work_services: true },
      ...(state.staleMetadata ? {} : { editor_route_support: { document_metadata: true, artifact_metadata: true,
        document_versions: Boolean(options.lifecycle), document_trash: Boolean(options.lifecycle) } }),
    }),
    list: async () => ({ tasks: options.listedBinaryArtifact ? [{
      id: "task", instruction: "Report PDF", created_at: now, artifacts: [{ id: artifactId, filename: "report.pdf", content_type: "application/pdf", byte_size: 20, created_at: now }]
    }] : [] }),
    documents: async () => ({ documents: [...state.documents.values()].filter((item: any) => !item.trashed_at) }),
    documentVersions: async (id: string) => ({ document_id: id, versions: [...(state.versions.get(id) ?? [])].reverse().map((item: any) => ({ ...item, current_version: item.version_id === state.documents.get(id)?.version_id })) }),
    readTextDocument: async (item: any) => state.documents.get(item.id).text,
    readTextDocumentVersion: async (item: any) => state.versions.get(item.id).find((version: any) => version.version_id === item.version_id).text,
    trashedDocuments: async () => ({ documents: [...state.documents.values()].filter((item: any) => item.trashed_at) }),
    trashDocument: async (item: any) => {
      const record = state.documents.get(item.id);
      assert.equal(item.revision, record.revision);
      record.trashed_at = new Date().toISOString(); record.revision++;
      return structuredClone(record);
    },
    restoreTrashedDocument: async (item: any) => {
      const record = state.documents.get(item.id); assert.equal(item.revision, record.revision);
      record.trashed_at = null; record.revision++; return structuredClone(record);
    },
    uploadDocumentVersion: async (id: string, file: File, expected: string, key: string, signal?: AbortSignal) => {
      if (state.versionKeys.has(key)) return structuredClone(state.versionKeys.get(key));
      if (options.pauseVersion && !state.versionPaused) {
        state.versionPaused = true; state.versionSignal = signal;
        await new Promise<void>(resolve => { state.releaseVersion = resolve; });
      }
      const current = state.documents.get(id);
      if (current.version_id !== expected) throw new WorkspaceError("This document changed. Reload its current version before trying again.", 409, "document_version_conflict");
      const text = await file.text();
      const record = { ...current, version_id: randomUUID(), version: current.version + 1, text, byte_size: file.size, sha256: sha256(text) };
      state.documents.set(id, record); state.versions.get(id).push(record); state.versionKeys.set(key, record); state.versionWrites++;
      if (state.loseVersion) { state.loseVersion = false; throw new Error("Version response lost"); }
      return structuredClone(record);
    },
    document: async (id: string) => {
      state.documentMetadataReads++;
      if (state.staleMetadata) throw new WorkspaceError("Not Found", 404);
      if (state.failDocumentMetadata) {
        state.failDocumentMetadata = false;
        throw new WorkspaceError("Document metadata temporarily unavailable.", 503);
      }
      const item = state.documents.get(id);
      if (!item || item.deleted || item.expired) throw new WorkspaceError("This source is no longer available.", 404);
      return structuredClone(item);
    },
    conversations: async () => ({ items: [...state.conversations.values()] }),
    conversation: async (id: string) => {
      if (!state.conversations.has(id)) throw new WorkspaceError("Conversation not found.", 404);
      return structuredClone(state.conversations.get(id));
    },
    project: async (id: string) => {
      if (id !== projectId) throw new WorkspaceError("Project not found.", 404);
      return structuredClone(state.project);
    },
    linkProjectResource: async (id: string, kind: string, resourceId: string, revision: number) => {
      assert.equal(id, projectId);
      if (state.stale) {
        if (state.stale === "changed") state.project.description = "Changed in another tab";
        state.project.revision++;
        state.stale = null;
        throw Object.assign(new WorkspaceError("Project changed elsewhere.", 409), { code: "project_revision_conflict" });
      }
      if (state.project.resources.some((item: any) => item.resource_type === kind && item.resource_id === resourceId)) return structuredClone(state.project);
      assert.equal(revision, state.project.revision);
      state.project.resources.push({ resource_type: kind, resource_id: resourceId, title: kind }); state.project.revision++;
      if (state.loseLink === kind) { state.loseLink = null; throw new Error("Project link response lost"); }
      return structuredClone(state.project);
    },
    workspaceManifest: async () => ({
      documents: [...state.documents.values()].map((item: any) => ({ document_id: item.id, version_id: item.version_id, version: 1,
        name: item.filename, sha256: item.sha256, available: !item.expired && !item.deleted, trust: "untrusted_source" })),
      artifacts: [], memory: [], truncated: { documents: false, artifacts: false, memory: false },
    }),
    upload: async (file: File, key?: string) => {
      if (key && state.uploadKeys.has(key)) return structuredClone(state.documents.get(state.uploadKeys.get(key)));
      if (options.pauseUpload && !state.uploadPaused) {
        state.uploadPaused = true;
        await new Promise<void>(resolve => { state.releaseUpload = resolve; });
      }
      const text = await file.text();
      const record = { id: randomUUID(), version_id: randomUUID(), filename: file.name, kind: "txt", byte_size: file.size,
        sha256: sha256(text), state: "uploaded", created_at: now, text };
      state.uploads++; state.documents.set(record.id, record); if (key) state.uploadKeys.set(key, record.id);
      if (state.loseUpload) { state.loseUpload = false; throw new Error("Upload response lost"); }
      return structuredClone(record);
    },
    createConversation: async (title: string, key: string) => {
      if (state.createKeys.has(key)) return state.conversations.get(state.createKeys.get(key));
      const record = chat(randomUUID(), title);
      state.createKeys.set(key, record.id); state.conversations.set(record.id, record); state.creates++;
      if (state.loseCreate) { state.loseCreate = false; throw new Error("Conversation response lost"); }
      return structuredClone(record);
    },
    appendConversationMessage: async (id: string, text: string, key: string, sources: string[], intent?: string) => {
      const identity = `${id}:${key}`;
      if (!state.messageKeys.has(identity)) {
        state.appends++;
        const message = { id: randomUUID(), conversation_id: id, text, sources, intent, sequence: 1, selected_sources: sources.map(resource_id => ({ resource_id })), resource_links: [], assistant_reply: null, created_at: now };
        state.messageKeys.set(identity, message); state.messages.set(id, message);
      }
      if (state.loseMessage) { state.loseMessage = false; throw new Error("Message response lost"); }
      return structuredClone(state.messageKeys.get(identity));
    },
    artifact: async (id: string) => {
      assert.equal(id, artifactId); state.metadataReads++;
      if (state.staleMetadata) throw new WorkspaceError("Not Found", 404);
      if (options.unavailableArtifact) throw new WorkspaceError("Artifact origin is unavailable.", 404);
      return { artifact: options.binaryArtifactDetail ? { id, filename: "report.pdf", content_type: "application/pdf", byte_size: 20, sha256: "a".repeat(64), created_at: now } : { id, filename: "old-draft.txt", content_type: "text/plain", byte_size: Buffer.byteLength(state.artifactText), sha256: sha256(state.artifactText), created_at: now },
        task_id: randomUUID(), origin: { conversation_id: conversationId, project_id: projectId } };
    },
    readTextArtifact: async () => state.artifactText,
    download: downloadFile,
    downloadSourceDocument: downloadFile,
  };
  for (const [key, value] of Object.entries(methods)) { originalsByMethod.set(key, proto[key]); proto[key] = value; }
  let tree: ReactTestRenderer;
  const settle = async () => {
    const deadline = Date.now() + 2000;
    while (tree.root.findAllByType("button").some(node => /^(Saving…|Saving version…|Sending…|Verifying…)$/.test(node.children.join("")))) {
      assert.ok(Date.now() < deadline, "editor action completed within two seconds");
      await act(async () => { await delay(1); });
    }
  };
  const mount = async () => { await act(async () => { tree = create(<Editor />); }); await settle(); };
  const click = async (className: string) => { await act(async () => { tree.root.findByProps({ className }).props.onClick(); }); await settle(); };
  const text = async (value: string) => { await act(async () => { tree.root.findByProps({ "aria-label": "Bangla editor" }).props.onChange({ target: { value } }); }); };
  const newDocument = async () => { await act(async () => { tree.root.findAllByType("button").find(node => node.children.some(child => typeof child === "string" && child.includes("New document")))!.props.onClick(); }); };
  try {
    await mount();
    await run({ state, sessionStorage, get tree() { return tree; }, click, text, newDocument, settle,
      async refreshSession() { await act(async () => { for (const callback of authListeners) callback("TOKEN_REFRESHED", session ? { ...session } : null); }); },
      async switchOwner(id: string) {
        await act(async () => {
          session = { user: { id }, access_token: "test-owner-token" };
          for (const callback of authListeners) callback("SIGNED_IN", session);
        });
        await settle();
      },
      async signOut() {
        await act(async () => {
          session = null;
          for (const callback of authListeners) callback("SIGNED_OUT", null);
        });
        await settle();
      },
      async reloadOnly() { await act(async () => tree.unmount()); await mount(); },
      async beginClick(className: string) { await act(async () => { tree.root.findByProps({ className }).props.onClick(); }); },
      async waitForUpload() {
        const deadline = Date.now() + 2000;
        while (!state.uploadPaused) {
          assert.ok(Date.now() < deadline, "upload reached the controlled boundary");
          await act(async () => { await delay(1); });
        }
      },
      async remount() { await act(async () => tree.unmount()); await mount(); await act(async () => { tree.root.findAllByType("button").find(node => node.children.join("") === "Continue editing")!.props.onClick(); }); await settle(); },
    });
  } finally {
    await act(async () => { tree?.unmount(); });
    for (const [key, value] of originalsByMethod) { if (value === undefined) delete proto[key]; else proto[key] = value; }
    globalThis.window = originals.window; globalThis.fetch = originals.fetch; delete (globalThis as any).__writingTestAuth;
  }
}

for (const noAuth of [false, true]) {
  test(`anonymous Writing recovers its local draft after reload with auth ${noAuth ? "unconfigured" : "configured"}`, async () => {
    await withEditor({ anonymous: true, noAuth, search: "" }, async f => {
      await f.newDocument();
      await f.text("আমি ভাত খাই। Local draft retained.");
      await f.click("rukh-editor-back-button");
      await f.reloadOnly();
      const resume = f.tree.root.findAllByType("button").find((node: any) => node.children.join("") === "Continue editing");
      assert.ok(resume, "the restored local draft is reachable from Documents");
      await act(async () => resume.props.onClick());
      assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "আমি ভাত খাই। Local draft retained.");
      assert.match(f.tree.root.findByProps({ className: "rukh-editor-save-status" }).children.join(""), /this tab/);
      assert.equal(f.state.uploads, 0);
      assert.equal(f.state.creates, 0);
      await f.newDocument();
      assert.equal(f.sessionStorage.getItem("rukh-editor-local-draft:v1"), null);
      await f.reloadOnly();
      assert.equal(f.tree.root.findAllByType("button").some((node: any) => node.children.join("") === "Continue editing"), false);
    });
  });
}

test("anonymous Writing waits for the initial auth result before restoring local text", async () => {
  await withEditor({ anonymous: true, localDraft: "Anonymous tab draft", delayInitialSession: true, search: "" }, async f => {
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "");
    assert.ok(f.sessionStorage.getItem("rukh-editor-local-draft:v1"));
    await act(async () => f.state.releaseInitialSession());
    const resume = f.tree.root.findAllByType("button").find((node: any) => node.children.join("") === "Continue editing");
    assert.ok(resume);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Anonymous tab draft");
  });
});

for (const initialSessionFailure of ["error", "reject"] as const) {
  test(`anonymous Writing leaves its checkpoint untouched after an auth ${initialSessionFailure} until a confirmed event`, async () => {
    await withEditor({ anonymous: true, localDraft: "Unconfirmed anonymous checkpoint", initialSessionFailure, search: "" }, async f => {
      const checkpoint = f.sessionStorage.getItem("rukh-editor-local-draft:v1");
      assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "");
      assert.equal(f.tree.root.findAllByType("button").some((node: any) => node.children.join("") === "Continue editing"), false);
      await f.newDocument(); await f.text("New local text while auth is uncertain.");
      assert.equal(f.sessionStorage.getItem("rukh-editor-local-draft:v1"), checkpoint);
      assert.doesNotMatch(f.tree.root.findByProps({ className: "rukh-editor-save-status" }).children.join(""), /Saved in this tab/);
      await f.signOut();
      assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "New local text while auth is uncertain.");
      assert.equal(JSON.parse(f.sessionStorage.getItem("rukh-editor-local-draft:v1")).text, "New local text while auth is uncertain.");
    });
  });
}

test("anonymous Writing preserves typing made during auth when the storage read fails", async () => {
  await withEditor({ anonymous: true, delayInitialSession: true, search: "" }, async f => {
    await f.newDocument(); await f.text("Keep text typed before auth finished.");
    f.sessionStorage.getItem = () => { throw new DOMException("Storage is unavailable", "SecurityError"); };
    await act(async () => f.state.releaseInitialSession());
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Keep text typed before auth finished.");
    assert.match(visibleAlertText(f.tree), /could not restore.*draft.*tab/i);
    assert.doesNotMatch(f.tree.root.findByProps({ className: "rukh-editor-save-status" }).children.join(""), /Saved in this tab/);
    await f.click("rukh-editor-back-button");
    assert.ok(f.tree.root.findAllByType("button").find((node: any) => node.children.join("") === "Continue editing"));
    assert.equal(f.state.uploads, 0);
  });
});

test("anonymous Writing never restores hosted document text after sign-in and sign-out", async () => {
  await withEditor({ anonymous: true, listedTextSource: true, search: "" }, async f => {
    await f.newDocument(); await f.text("Before sign-in local text");
    await f.switchOwner("owner-b");
    assert.equal(f.sessionStorage.getItem("rukh-editor-local-draft:v1"), null);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "");
    await f.click("rukh-document-card__open");
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Original বাংলা document");
    await f.text("PRIVATE_HOSTED_DOCUMENT_EDIT");
    assert.equal(f.sessionStorage.getItem("rukh-editor-local-draft:v1"), null);
    await f.signOut(); await f.reloadOnly();
    assert.equal(f.sessionStorage.getItem("rukh-editor-local-draft:v1"), null);
    assert.equal(f.sessionStorage.getItem("rukh-editor-draft:owner-b"), null);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "");
    assert.equal(f.tree.root.findAllByType("button").some((node: any) => node.children.join("") === "Continue editing"), false);
  });
});

test("anonymous Writing remains editable when its tab storage is unavailable", async () => {
  await withEditor({ anonymous: true, search: "" }, async f => {
    f.sessionStorage.setItem = () => { throw new DOMException("Storage is full", "QuotaExceededError"); };
    await f.newDocument(); await f.text("Keep this local text in memory.");
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Keep this local text in memory.");
    assert.match(visibleAlertText(f.tree), /could not preserve.*draft.*tab/i);
    assert.doesNotMatch(f.tree.root.findByProps({ className: "rukh-editor-save-status" }).children.join(""), /Saved in this tab/);
    assert.equal(f.state.uploads, 0);
  });
});

test("Writing App links the project-only conversation before navigating", async () => {
  await withEditor({}, async f => {
    await f.newDocument(); await f.text("English and বাংলা draft"); await f.click("rukh-handoff-button");
    assert.equal(f.state.destinations.length, 1);
    const target = new URL(f.state.destinations[0].url);
    assert.equal(target.searchParams.get("project"), projectId);
    const id = target.searchParams.get("conversation");
    assert.ok(f.state.destinations[0].resources.some((item: any) => item.resource_type === "conversation" && item.resource_id === id), "new conversation is linked before navigation");
    const saved = [...f.state.documents.values()][0] as any;
    assert.deepEqual(f.state.messages.get(id).sources, [saved.version_id]);
    assert.equal(f.state.messages.get(id).intent, "work");
    assert.ok(f.state.destinations[0].resources.some((item: any) => item.resource_type === "document" && item.resource_id === saved.id));
  });
});

test("Writing saves edits as a new version in the same document and exposes both revisions", async () => {
  await withEditor({ lifecycle: true, listedTextSource: true, search: "" }, async f => {
    await f.click("rukh-document-card__open");
    await f.text("Edited বাংলা document");
    await f.click("rukh-save-version-button");
    assert.equal(f.state.documents.size, 1); assert.equal(f.state.uploads, 0); assert.equal(f.state.versionWrites, 1);
    const saved = [...f.state.documents.values()][0] as any;
    assert.equal(saved.version, 2); assert.equal(saved.text, "Edited বাংলা document");
    await f.click("rukh-editor-back-button");
    await act(async () => f.tree.root.findAllByType("button").find((node: any) => node.props["aria-label"] === "Version history for source.txt")!.props.onClick());
    assert.match(JSON.stringify(f.tree.toJSON()), /Version 2/);
    assert.match(JSON.stringify(f.tree.toJSON()), /Version 1/);
  });
});

test("Writing reload after a lost version response reuses the accepted revision", async () => {
  await withEditor({ lifecycle: true, listedTextSource: true, loseVersion: true, search: "" }, async f => {
    await f.click("rukh-document-card__open"); await f.text("My next revision"); await f.click("rukh-save-version-button");
    assert.match(visibleAlertText(f.tree), /Version response lost/);
    assert.equal(f.state.versionWrites, 1);
    await f.remount();
    await f.click("rukh-save-version-button");
    assert.equal(f.state.versionWrites, 1);
    assert.equal(f.state.documents.size, 1);
    assert.equal(f.tree.root.findByProps({ className: "rukh-editor-save-status" }).children.join(""), "Saved to workspace");
  });
});

test("Writing preserves local edits when another tab has advanced the version", async () => {
  await withEditor({ lifecycle: true, listedTextSource: true, search: "" }, async f => {
    await f.click("rukh-document-card__open"); await f.text("Local unsaved revision");
    const current = [...f.state.documents.values()][0] as any;
    current.version_id = randomUUID(); current.version++;
    await f.click("rukh-save-version-button");
    assert.equal(f.state.versionWrites, 0);
    assert.match(visibleAlertText(f.tree), /document changed/);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Local unsaved revision");
  });
});

test("Writing can move an owned document to Trash and restore it to the active library", async () => {
  await withEditor({ lifecycle: true, listedTextSource: true, search: "" }, async f => {
    await act(async () => f.tree.root.findByProps({ "aria-label": "Move source.txt to Trash" }).props.onClick());
    assert.equal(f.tree.root.findAllByProps({ "aria-label": "Move source.txt to Trash" }).length, 0);
    await act(async () => f.tree.root.findAllByType("button").find((node: any) => node.children.includes("Trash"))!.props.onClick());
    const restore = f.tree.root.findAllByType("button").find((node: any) => node.children.join("") === "Restore source.txt");
    assert.ok(restore); await act(async () => restore.props.onClick());
    await act(async () => f.tree.root.findAllByType("button").find((node: any) => node.children.includes("Documents"))!.props.onClick());
    assert.equal(f.tree.root.findAllByProps({ "aria-label": "Move source.txt to Trash" }).length, 1);
  });
});

test("account replacement aborts a pending new-version save and never restores the old draft", async () => {
  await withEditor({ lifecycle: true, listedTextSource: true, pauseVersion: true, search: "" }, async f => {
    await f.click("rukh-document-card__open"); await f.text("Private previous-owner revision");
    await f.beginClick("rukh-save-version-button");
    assert.equal(f.state.versionPaused, true);
    await f.switchOwner("owner-b");
    assert.equal(f.state.versionSignal.aborted, true);
    await act(async () => f.state.releaseVersion());
    assert.doesNotMatch(JSON.stringify(f.tree.toJSON()), /Private previous-owner revision/);
    assert.equal(f.sessionStorage.getItem("rukh-editor-operation:owner-a:version"), null);
  });
});

test("Writing keeps its loaded library through a same-owner token refresh", async () => {
  await withEditor({ lifecycle: true, listedTextSource: true, search: "" }, async f => {
    assert.equal(f.tree.root.findAllByProps({ "aria-label": "Move source.txt to Trash" }).length, 1);
    await f.refreshSession();
    assert.equal(f.tree.root.findAllByProps({ "aria-label": "Move source.txt to Trash" }).length, 1);
  });
});

test("a late initial session snapshot cannot replace the account currently editing", async () => {
  await withEditor({ delayInitialSession: true, search: "" }, async f => {
    await f.switchOwner("owner-b"); await f.newDocument(); await f.text("Current owner's draft");
    await act(async () => f.state.releaseInitialSession());
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Current owner's draft");
    assert.match(f.sessionStorage.getItem("rukh-editor-draft:owner-b"), /Current owner's draft/);
    assert.equal(f.sessionStorage.getItem("rukh-editor-draft:owner-a"), null);
  });
});

test("Writing App handoff attaches the exact saved edit in the existing project conversation", async () => {
  await withEditor({ existing: true, search: `?conversation=${conversationId}&project=${projectId}` }, async f => {
    await f.newDocument(); await f.text("সম্পাদিত বাংলা খসড়া"); await f.click("rukh-save-workspace-button");
    const saved = [...f.state.documents.values()][0] as any;
    await f.click("rukh-handoff-button");
    assert.equal(f.state.uploads, 1); assert.equal(f.state.creates, 0);
    assert.deepEqual(f.state.messages.get(conversationId).sources, [saved.version_id]);
  });
});

test("Writing App reload after a lost message response replays all accepted identities", async () => {
  await withEditor({ loseMessage: true }, async f => {
    await f.newDocument(); await f.text("Interrupted draft"); await f.click("rukh-handoff-button");
    assert.equal(f.state.appends, 1); assert.equal(f.state.destinations.length, 0);
    assert.match(visibleAlertText(f.tree), /message response lost/i);
    await f.remount(); await f.click("rukh-handoff-button");
    assert.equal(f.state.destinations.length, 1);
    assert.equal(f.state.uploads, 1); assert.equal(f.state.creates, 1); assert.equal(f.state.appends, 1);
  });
});

test("Writing App clears visible handoff feedback after a successful retry", async () => {
  await withEditor({ loseMessage: true }, async f => {
    await f.newDocument(); await f.text("Retry this exact handoff"); await f.click("rukh-handoff-button");
    assert.match(visibleAlertText(f.tree), /message response lost/i);
    assert.equal(f.state.destinations.length, 0);
    await f.click("rukh-handoff-button");
    assert.equal(visibleAlertText(f.tree), "");
    assert.equal(f.state.destinations.length, 1);
    assert.equal(f.state.uploads, 1); assert.equal(f.state.creates, 1); assert.equal(f.state.appends, 1);
  });
});

for (const change of ["edit", "new document", "owner"] as const) {
  test(`Writing App clears a previous handoff error when its ${change} context changes`, async () => {
    await withEditor({ loseMessage: true }, async f => {
      await f.newDocument(); await f.text("Earlier handoff"); await f.click("rukh-handoff-button");
      assert.match(visibleAlertText(f.tree), /message response lost/i);
      if (change === "edit") await f.text("A different draft");
      else if (change === "owner") {
        f.sessionStorage.setItem("rukh-editor-draft:owner-b", JSON.stringify({ text: "Owner B's existing draft" }));
        await f.switchOwner("owner-b");
        await act(async () => { f.tree.root.findAllByType("button").find((node: ReactTestInstance) => node.children.join("") === "Continue editing")!.props.onClick(); });
        assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Owner B's existing draft");
      } else {
        await f.click("rukh-editor-back-button");
        await f.newDocument();
      }
      assert.equal(visibleAlertText(f.tree), "");
      assert.equal(f.state.destinations.length, 0);
    });
  });
}

test("Writing App keeps save failures visible and reuses the accepted version on retry", async () => {
  await withEditor({ loseUpload: true }, async f => {
    await f.newDocument(); await f.text("Retry this exact save"); await f.click("rukh-save-workspace-button");
    assert.match(visibleAlertText(f.tree), /upload response lost/i);
    assert.equal(f.state.destinations.length, 0);
    await f.click("rukh-save-workspace-button");
    assert.equal(visibleAlertText(f.tree), "");
    assert.equal(f.state.uploads, 1); assert.equal(f.state.creates, 0); assert.equal(f.state.appends, 0);
    assert.equal(f.tree.root.findByProps({ className: "rukh-save-workspace-button" }).children.join(""), "Saved");
  });
});

test("Writing App reload after a lost upload response reuses its verified private version", async () => {
  await withEditor({ loseUpload: true }, async f => {
    await f.newDocument(); await f.text("Interrupted upload"); await f.click("rukh-handoff-button");
    assert.equal(f.state.uploads, 1); assert.equal(f.state.destinations.length, 0);
    await f.remount(); await f.click("rukh-handoff-button");
    assert.equal(f.state.uploads, 1); assert.equal(f.state.creates, 1); assert.equal(f.state.appends, 1);
    assert.equal(f.state.destinations.length, 1);
  });
});

test("Writing App checkpoints an accepted upload before failed verification and reload keeps its exact identity", async () => {
  await withEditor({}, async f => {
    await f.newDocument(); await f.text("Accepted draft awaiting verification");
    f.state.failDocumentMetadata = true;
    await f.click("rukh-save-workspace-button");
    assert.match(visibleAlertText(f.tree), /metadata temporarily unavailable/i);
    assert.equal(f.state.uploads, 1);
    const original = [...f.state.documents.values()][0] as any;
    const pending = JSON.parse(f.sessionStorage.getItem("rukh-editor-operation:owner-a:save"));
    assert.equal(pending.uploaded?.id, original.id);
    assert.equal(pending.uploaded?.version_id, original.version_id);
    assert.equal(pending.saved, undefined, "an accepted upload is not yet a verified save");
    const competitor = { ...original, id: randomUUID(), version_id: randomUUID() };
    f.state.documents = new Map([[competitor.id, competitor], ...f.state.documents]);
    await f.remount(); await f.click("rukh-save-workspace-button");
    const verified = JSON.parse(f.sessionStorage.getItem("rukh-editor-operation:owner-a:save"));
    assert.equal(verified.uploadKey, pending.uploadKey);
    assert.equal(verified.saved.documentId, original.id);
    assert.equal(verified.saved.versionId, original.version_id);
    assert.equal(f.state.uploads, 1);
    assert.equal(f.state.documents.size, 2);
    assert.equal(f.state.creates, 0); assert.equal(f.state.appends, 0);
    assert.deepEqual(f.state.project.resources.filter((item: any) => item.resource_type === "document").map((item: any) => item.resource_id), [original.id]);
    assert.equal(visibleAlertText(f.tree), "");
    assert.equal(f.tree.root.findByProps({ className: "rukh-save-workspace-button" }).children.join(""), "Saved");
  });
});

for (const change of ["draft", "owner"] as const) {
  test(`Writing App cannot checkpoint a failed accepted upload after its ${change} changes`, async () => {
    await withEditor({ pauseUpload: true }, async f => {
      await f.newDocument(); await f.text("Earlier private save");
      f.state.failDocumentMetadata = true;
      await f.beginClick("rukh-save-workspace-button"); await f.waitForUpload();
      if (change === "owner") { await f.switchOwner("owner-b"); await f.newDocument(); }
      await f.text("Current draft retained");
      const before = f.sessionStorage.getItem("rukh-editor-operation:owner-a:save");
      await act(async () => f.state.releaseUpload()); await f.settle();
      assert.equal(f.state.uploads, 1);
      assert.equal(f.sessionStorage.getItem("rukh-editor-operation:owner-a:save"), before, "stale failure cannot overwrite or recreate an operation checkpoint");
      assert.equal(f.sessionStorage.getItem("rukh-editor-operation:owner-b:save"), null);
      assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Current draft retained");
    });
  });
}

test("Writing App opens an old artifact absent from its recent tasks and restores exact origin", async () => {
  await withEditor({ existing: true, search: `?artifact_id=${artifactId}` }, async f => {
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, f.state.artifactText);
    assert.ok(f.state.metadataReads > 0);
    await f.text("The edited old artifact."); await f.click("rukh-handoff-button");
    assert.equal(f.state.destinations.length, 1);
    const destination = new URL(f.state.destinations[0].url);
    assert.equal(destination.searchParams.get("conversation"), conversationId);
    assert.equal(destination.searchParams.get("project"), projectId);
  });
});

test("Writing App rejects incorrect origin hints before opening or uploading", async () => {
  await withEditor({ existing: true, search: `?artifact_id=${artifactId}&conversation=${randomUUID()}` }, async f => {
    assert.ok(f.state.metadataReads > 0);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "");
    const errors = f.tree.root.findAllByProps({ role: "alert" }).flatMap((node: any) => node.children).join(" ");
    assert.match(errors, /origin|match/i);
    assert.equal(f.state.uploads, 0);
  });
});

test("Writing App refetches a stale link revision without changing the intended project", async () => {
  await withEditor({ stale: "unrelated" }, async f => {
    await f.newDocument(); await f.text("Project handoff"); await f.click("rukh-handoff-button");
    assert.equal(f.state.stale, null, "project link must cross the optimistic revision boundary");
    assert.equal(f.state.destinations.length, 1); assert.equal(f.state.appends, 1); assert.equal(f.state.uploads, 1);
  });
});

test("Writing App conflicts if a stale revision changed the project context", async () => {
  await withEditor({ stale: "changed" }, async f => {
    await f.newDocument(); await f.text("Project handoff"); await f.click("rukh-handoff-button");
    assert.equal(f.state.appends, 0); assert.equal(f.state.destinations.length, 0);
    assert.match(visibleAlertText(f.tree), /project.*changed|changed.*project/i);
  });
});

test("Writing App retries a completed handoff without duplicating the private version or message", async () => {
  await withEditor({}, async f => {
    await f.newDocument(); await f.text("Exactly one handoff");
    await f.click("rukh-handoff-button"); await f.click("rukh-handoff-button");
    assert.equal(f.state.destinations.length, 2);
    assert.equal(f.state.destinations[0].url, f.state.destinations[1].url);
    assert.equal(f.state.uploads, 1); assert.equal(f.state.creates, 1); assert.equal(f.state.appends, 1);
  });
});

for (const stage of ["create", "document", "conversation"] as const) {
  test(`Writing App reload recovers an accepted ${stage} response without duplicating records`, async () => {
    await withEditor(stage === "create" ? { loseCreate: true } : { loseLink: stage }, async f => {
      await f.newDocument(); await f.text("Recover accepted stage"); await f.click("rukh-handoff-button");
      assert.equal(f.state.destinations.length, 0);
      await f.remount(); await f.click("rukh-handoff-button");
      assert.equal(f.state.destinations.length, 1);
      assert.equal(f.state.uploads, 1); assert.equal(f.state.creates, 1); assert.equal(f.state.appends, 1);
      assert.equal(f.state.project.resources.length, 2);
    });
  });
}

test("Writing App does not relink a conversation removed after an interrupted handoff", async () => {
  await withEditor({ loseMessage: true }, async f => {
    await f.newDocument(); await f.text("Review removed link"); await f.click("rukh-handoff-button");
    f.state.project.resources = f.state.project.resources.filter((item: any) => item.resource_type !== "conversation");
    f.state.project.revision++;
    await f.remount(); await f.click("rukh-handoff-button");
    assert.equal(f.state.destinations.length, 0); assert.equal(f.state.appends, 1);
    assert.equal(f.state.project.resources.filter((item: any) => item.resource_type === "conversation").length, 0);
  });
});

test("Writing App keeps a lost link response ambiguous if the accepted link was subsequently removed", async () => {
  await withEditor({ loseLink: "conversation" }, async f => {
    await f.newDocument(); await f.text("Uncertain removed link"); await f.click("rukh-handoff-button");
    f.state.project.resources = f.state.project.resources.filter((item: any) => item.resource_type !== "conversation");
    f.state.project.revision++;
    await f.remount(); await f.click("rukh-handoff-button");
    assert.equal(f.state.destinations.length, 0); assert.equal(f.state.appends, 0);
    assert.equal(f.state.project.resources.filter((item: any) => item.resource_type === "conversation").length, 0);
  });
});

for (const unavailable of ["deleted", "expired"] as const) {
  test(`Writing App rejects a restored ${unavailable} saved copy without silently replacing it`, async () => {
    await withEditor({ existing: true, search: `?conversation=${conversationId}&project=${projectId}` }, async f => {
      await f.newDocument(); await f.text("The exact saved source"); await f.click("rukh-save-workspace-button");
      ([...f.state.documents.values()][0] as any)[unavailable] = true;
      await f.remount(); await f.click("rukh-handoff-button");
      assert.equal(f.state.uploads, 1); assert.equal(f.state.appends, 0); assert.equal(f.state.destinations.length, 0);
      const errors = f.tree.root.findAllByProps({ role: "alert" }).flatMap((node: any) => node.children).join(" ");
      assert.match(errors, /available|version|source/i);
    });
  });
}

test("stale document metadata route blocks handoff before uploads or project conversation mutations", async () => {
  await withEditor({ staleMetadata: true }, async f => {
    await f.newDocument(); await f.text("A private draft"); await f.click("rukh-handoff-button");
    assert.equal(f.state.uploads, 0);
    assert.equal(f.state.creates, 0);
    assert.equal(f.state.project.resources.length, 0);
    assert.equal(f.state.appends, 0);
    assert.equal(f.state.destinations.length, 0);
    assert.match(visibleAlertText(f.tree), /handoff.*unavailable/i);
    // Saving an independent copy is supported via the existing upload/manifest.
    await f.click("rukh-save-workspace-button");
    assert.equal(f.state.uploads, 1);
    assert.equal(f.state.appends, 0);
  });
});

test("restored saved copy on a stale API requires review without a metadata GET or duplicate upload", async () => {
  await withEditor({}, async f => {
    await f.newDocument(); await f.text("Keep this saved source"); await f.click("rukh-save-workspace-button");
    assert.equal(f.state.uploads, 1);
    const reads = f.state.documentMetadataReads;
    f.state.staleMetadata = true;
    await f.remount();
    assert.equal(f.state.documentMetadataReads, reads);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Keep this saved source");
    assert.match(visibleAlertText(f.tree), /verification.*unavailable/i);
    await f.click("rukh-save-workspace-button");
    assert.equal(f.state.documentMetadataReads, reads);
    assert.equal(f.state.uploads, 1);
    assert.match(visibleAlertText(f.tree), /verification.*unavailable/i);
  });
});

test("stale metadata does not prevent primary downloads of owned listed binary artifacts", async () => {
  await withEditor({ staleMetadata: true, listedBinaryArtifact: true }, async f => {
    const button = f.tree.root.findAllByType("button").find((node: ReactTestInstance) => node.children.includes("Download"));
    assert.ok(button);
    await act(async () => button.props.onClick()); await f.settle();
    assert.equal(f.state.downloads, 1);
    assert.equal(f.state.metadataReads, 0);
  });
});

test("stale artifact-origin verification prevents a provenance-bound save without discarding the edit", async () => {
  await withEditor({ existing: true, search: `?artifact_id=${artifactId}` }, async f => {
    const reads = f.state.metadataReads;
    assert.ok(reads > 0);
    f.state.staleMetadata = true;
    await f.text("Edited private output");
    await f.click("rukh-save-workspace-button");
    assert.equal(f.state.metadataReads, reads);
    assert.equal(f.state.uploads, 0);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "Edited private output");
    assert.match(visibleAlertText(f.tree), /artifact origin verification.*unavailable/i);
  });
});

test("stale artifact metadata route stops open before an unimplemented GET or any draft mutation", async () => {
  await withEditor({ existing: true, search: `?artifact_id=${artifactId}`, staleMetadata: true }, async f => {
    assert.equal(f.state.metadataReads, 0);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "");
    assert.equal(f.state.uploads, 0);
    assert.equal(f.state.appends, 0);
    assert.match(visibleAlertText(f.tree), /artifact.*unavailable/i);
  });
});

test("Writing App fails closed when its artifact or origin is no longer available", async () => {
  await withEditor({ existing: true, search: `?artifact_id=${artifactId}`, unavailableArtifact: true }, async f => {
    assert.ok(f.state.metadataReads > 0);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "");
    assert.equal(f.state.uploads, 0); assert.equal(f.state.appends, 0);
    const errors = f.tree.root.findAllByProps({ role: "alert" }).flatMap((node: any) => node.children).join(" ");
    assert.match(errors, /origin.*unavailable/i);
  });
});

test("Writing App refuses an existing conversation URL hint whose authoritative project link is missing", async () => {
  await withEditor({ existing: true, search: `?conversation=${conversationId}&project=${projectId}` }, async f => {
    f.state.project.resources = [];
    await f.newDocument(); await f.text("Untrusted context hint"); await f.click("rukh-handoff-button");
    assert.equal(f.state.uploads, 0); assert.equal(f.state.appends, 0); assert.equal(f.state.destinations.length, 0);
  });
});

test("Writing App preserves newer text as unsaved when an earlier save finishes", async () => {
  await withEditor({ pauseUpload: true }, async f => {
    await f.newDocument(); await f.text("First immutable version"); await f.beginClick("rukh-save-workspace-button");
    await f.waitForUpload(); await f.text("New user edit while save is pending");
    f.state.releaseUpload(); await f.settle();
    const saveButton = f.tree.root.findByProps({ className: "rukh-save-workspace-button" });
    assert.equal(saveButton.props.disabled, false);
    assert.equal(saveButton.children.join(""), "Save to workspace");
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "New user edit while save is pending");
    assert.equal(([...f.state.documents.values()][0] as any).text, "First immutable version");
    await f.click("rukh-save-workspace-button");
    assert.equal(f.state.uploads, 2);
    assert.equal(([...f.state.documents.values()][1] as any).text, "New user edit while save is pending");
  });
});

test("Writing App pauses a handoff if the editor changes while its immutable upload is pending", async () => {
  await withEditor({ pauseUpload: true }, async f => {
    await f.newDocument(); await f.text("Draft selected for handoff"); await f.beginClick("rukh-handoff-button");
    await f.waitForUpload(); await f.text("New text to review first");
    f.state.releaseUpload(); await f.settle();
    assert.equal(f.state.creates, 0); assert.equal(f.state.appends, 0); assert.equal(f.state.destinations.length, 0);
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "New text to review first");
    assert.equal(f.tree.root.findByProps({ className: "rukh-save-workspace-button" }).props.disabled, false);
    assert.match(visibleAlertText(f.tree), /editor changed during this handoff/i);
  });
});

test("Writing App never restores or writes the previous owner's draft after direct account replacement", async () => {
  await withEditor({}, async f => {
    await f.newDocument(); await f.text("OWNER_A_PRIVATE_DRAFT");
    await f.switchOwner("owner-b");
    assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "");
    assert.equal(f.sessionStorage.getItem("rukh-editor-draft:owner-b"), null);
    assert.equal(f.sessionStorage.getItem("rukh-editor-draft:owner-a"), null);
    await f.newDocument(); await f.text("Owner B's new draft");
    assert.equal(JSON.parse(f.sessionStorage.getItem("rukh-editor-draft:owner-b")).text, "Owner B's new draft");
  });
});


test("Writing App aborts the old owner's artifact download without clearing the new owner's download", async () => {
  await withEditor({ listedBinaryArtifact: true, pauseDownload: true }, async f => {
    const download = () => f.tree.root.findByProps({ "aria-label": "Download report.pdf" });
    await act(async () => { download().props.onClick(); });
    const old = f.state.pendingDownloads[0];
    assert.ok(old.signal, "private artifact download must have a cancellable owner scope");
    await f.switchOwner("owner-b");
    assert.equal(old.signal.aborted, true);
    await act(async () => { download().props.onClick(); });
    const next = f.state.pendingDownloads[1];
    assert.equal(next.signal.aborted, false);
    await act(async () => { old.reject(new Error("Owner A private failure")); });
    assert.equal(visibleAlertText(f.tree), "");
    assert.equal(download().props.disabled, true, "late old response must not release current download");
    await act(async () => { next.resolve(); });
    assert.equal(download().props.disabled, false);
  });
});

test("Writing App cancels a source download on leaving Documents", async () => {
  await withEditor({ listedSourceFile: true, pauseDownload: true }, async f => {
    const download = () => f.tree.root.findByProps({ "aria-label": "Download private-source.pdf" });
    await act(async () => { download().props.onClick(); });
    const pending = f.state.pendingDownloads[0];
    assert.ok(pending.signal, "private source download must have a cancellable navigation scope");
    const history = f.tree.root.findByProps({ "aria-label": "Writing Assistant document sections" })
      .findAllByType("button").find((button: ReactTestInstance) => button.children.includes("Version history"));
    await act(async () => { history.props.onClick(); });
    assert.equal(pending.signal.aborted, true);
    await act(async () => { pending.resolve(); });
    const documents = f.tree.root.findByProps({ "aria-label": "Writing Assistant document sections" })
      .findAllByType("button").find((button: ReactTestInstance) => button.children.includes("Documents"));
    await act(async () => { documents.props.onClick(); });
    assert.equal(download().props.disabled, false);
    assert.equal(f.tree.root.findAllByProps({ role: "status" }).some((node: ReactTestInstance) => node.children.join("").includes("Download started")), false);
  });
});

test("Writing App cancels a deep-linked binary artifact download on owner replacement", async () => {
  await withEditor({ search: `?artifact_id=${artifactId}`, binaryArtifactDetail: true, pauseDownload: true }, async f => {
    const old = f.state.pendingDownloads[0];
    assert.ok(old.signal, "private deep link downloads require the same cancellable owner scope");
    await f.switchOwner("owner-b");
    assert.equal(old.signal.aborted, true);
    await act(async () => { old.resolve(); });
    assert.equal(f.tree.root.findAllByProps({ role: "status" }).some((node: ReactTestInstance) => node.children.join("").includes("Download started")), false);
    if (f.state.pendingDownloads[1]) await act(async () => { f.state.pendingDownloads[1].resolve(); });
  });
});

test("Writing App aborts pending private downloads when the editor unmounts", async () => {
  let pending: { signal: AbortSignal; resolve: () => void } | undefined;
  await withEditor({ listedBinaryArtifact: true, pauseDownload: true }, async f => {
    await act(async () => { f.tree.root.findByProps({ "aria-label": "Download report.pdf" }).props.onClick(); });
    pending = f.state.pendingDownloads[0];
    assert.equal(pending?.signal.aborted, false);
  });
  assert.equal(pending?.signal.aborted, true);
  pending?.resolve();
});

for (const accessTier of ["free", "unknown"] as const) {
  test(`Writing remains locally editable with ${accessTier} access while new workspace writes stay blocked`, async () => {
    await withEditor({ accessTier }, async f => {
      await f.newDocument(); await f.text("বিনামূল্যে স্থানীয় লেখা");
      assert.equal(f.tree.root.findByProps({ "aria-label": "Bangla editor" }).props.value, "বিনামূল্যে স্থানীয় লেখা");
      assert.equal(f.tree.root.findByProps({ className: "rukh-save-workspace-button" }).props.disabled, true);
      assert.equal(f.tree.root.findByProps({ className: "rukh-handoff-button" }).props.disabled, true);
      await f.click("rukh-save-workspace-button");
      await f.click("rukh-handoff-button");
      assert.equal(f.state.uploads, 0);
      assert.equal(f.state.creates, 0);
      assert.equal(f.state.appends, 0);
      assert.equal(f.state.destinations.length, 0);
    });
  });
}
