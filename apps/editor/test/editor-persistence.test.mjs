import assert from "node:assert/strict";
import test from "node:test";
import { webcrypto } from "node:crypto";
import {
  clearEditorDraft,
  editorDraftStorageKey,
  persistEditorCopy,
  readEditorDraft,
  readLocalEditorDraft,
  sha256Hex,
  writeEditorDraft,
  writeLocalEditorDraft,
} from "../src/persistence.mjs";

function memoryStorage() {
  const values = new Map();
  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  };
}

test("local draft recovery round-trips the supported text bound after JSON escaping", () => {
  const storage = memoryStorage();
  for (const escaped of ["\n", "\u0000"]) {
    const text = "A" + escaped.repeat(1024 * 1024 - 1);
    writeLocalEditorDraft(storage, text);
    assert.equal(readLocalEditorDraft(storage) === text, true, "every accepted local checkpoint can be restored");
  }
});

test("editor drafts are isolated by authenticated user", () => {
  const storage = memoryStorage();
  writeEditorDraft(storage, "user-a", {
    text: "A private draft",
    openedArtifact: "",
    openedArtifactId: "",
    originConversationId: "conversation-a",
    originProjectId: null,
    savedDocumentId: null,
    savedSha256: null,
    savedDocumentName: "",
  });
  assert.equal(editorDraftStorageKey("user-a"), "rukh-editor-draft:user-a");
  assert.equal(readEditorDraft(storage, "user-a")?.text, "A private draft");
  assert.equal(readEditorDraft(storage, "user-b"), null);
  clearEditorDraft(storage, "user-a");
  assert.equal(readEditorDraft(storage, "user-a"), null);
});

test("editor draft reader rejects malformed or structurally invalid storage", () => {
  const storage = memoryStorage();
  storage.setItem(editorDraftStorageKey("user-a"), "{broken");
  assert.equal(readEditorDraft(storage, "user-a"), null);
  storage.setItem(editorDraftStorageKey("user-a"), JSON.stringify({ text: 42 }));
  assert.equal(readEditorDraft(storage, "user-a"), null);
});

test("editor draft writer removes an empty draft", () => {
  const storage = memoryStorage();
  writeEditorDraft(storage, "user-a", {
    text: " ",
    openedArtifact: "",
    openedArtifactId: "",
    originConversationId: null,
    originProjectId: null,
    savedDocumentId: null,
    savedSha256: null,
    savedDocumentName: "",
  });
  assert.equal(readEditorDraft(storage, "user-a"), null);
});

test("SHA-256 helper produces the standard digest", async () => {
  assert.equal(
    await sha256Hex("abc", webcrypto),
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
  );
});

test("workspace copy persistence verifies an existing exact-content document without uploading", async () => {
  const digest = await sha256Hex("existing text", webcrypto);
  let uploads = 0;
  const client = {
    workspaceManifest: async () => ({ documents: [{ document_id: "doc-1", version_id: "version-1", name: "draft.txt", sha256: digest, available: true }] }),
    upload: async () => { uploads += 1; throw new Error("should not upload"); },
    documents: async () => ({ documents: [] }),
  };
  const result = await persistEditorCopy(client, "existing text", "draft.txt", {}, webcrypto);
  assert.deepEqual(result, { documentId: "doc-1", versionId: "version-1", sha256: digest, name: "draft.txt" });
  assert.equal(uploads, 0);
});

test("workspace copy retry verifies the accepted upload without creating a duplicate", async () => {
  const digest = await sha256Hex("new text", webcrypto);
  let uploads = 0;
  let uploaded;
  let verified = false;
  const client = {
    workspaceManifest: async () => ({
      documents: verified ? [{ document_id: "doc-2", version_id: "version-2", name: "draft.txt", sha256: digest, available: true }] : [],
    }),
    upload: async file => {
      uploads += 1;
      uploaded = { id: "doc-2", version_id: "version-2", filename: file.name };
      return uploaded;
    },
    documents: async () => ({ documents: verified ? [{ id: "doc-2", filename: "draft.txt", state: "available" }] : [] }),
  };
  const attempt = {};
  await assert.rejects(persistEditorCopy(client, "new text", "draft.txt", attempt, webcrypto), /could not be verified/);
  assert.equal(uploads, 1);
  verified = true;
  const result = await persistEditorCopy(client, "new text", "draft.txt", attempt, webcrypto);
  assert.deepEqual(result, { documentId: "doc-2", versionId: "version-2", sha256: digest, name: "draft.txt" });
  assert.equal(uploads, 1);
});

test("workspace save cannot be verified by a filename-only catalog with different bytes", async () => {
  const client = {
    workspaceManifest: async () => ({ documents: [] }),
    upload: async () => ({ id: "doc-3", version_id: "version-3", filename: "draft.txt" }),
    documents: async () => ({ documents: [{ id: "doc-3", filename: "draft.txt", state: "available", sha256: "a".repeat(64) }] }),
  };
  await assert.rejects(persistEditorCopy(client, "exact bytes", "draft.txt", {}, webcrypto), /could not be verified/);
});

test("save passes the persisted upload key when retrying a response lost after the server commit", async () => {
  const keys = [];
  let first = true;
  const contentHash = await sha256Hex("private draft", webcrypto);
  const client = {
    workspaceManifest: async () => ({ documents: first ? [] : [{ document_id: "doc-4", version_id: "version-4", name: "draft.txt", sha256: contentHash, available: true }] }),
    upload: async (_file, key) => { keys.push(key); first = false; throw new Error("response lost"); },
    documents: async () => ({ documents: [] }),
  };
  const attempt = { uploadKey: "durable-upload-request" };
  await assert.rejects(persistEditorCopy(client, "private draft", "draft.txt", attempt, webcrypto), /response lost/);
  const saved = await persistEditorCopy(client, "private draft", "draft.txt", attempt, webcrypto);
  assert.deepEqual(keys, ["durable-upload-request"]);
  assert.equal(saved.versionId, "version-4");
});

test("a known historical byte match cannot replace a requested separate workspace save", async () => {
  const digest = await sha256Hex("older draft", webcrypto);
  const newer = await sha256Hex("newer draft", webcrypto);
  const rows = [
    { document_id: "doc-old", version_id: "old-v1", version: 1, name: "draft.txt", sha256: digest, available: true },
    { document_id: "doc-old", version_id: "old-v2", version: 2, name: "draft.txt", sha256: newer, available: true },
  ];
  const calls = { uploads: 0, metadata: [] };
  const client = {
    runtimeManifest: async () => ({ editor_route_support: { document_metadata: true } }),
    workspaceManifest: async () => ({ documents: rows }),
    upload: async (_file, key) => {
      assert.equal(key, "keep-separate-save-key"); calls.uploads++;
      return { id: "doc-new", version_id: "new-v1", filename: "draft.txt" };
    },
    document: async id => {
      calls.metadata.push(id);
      return { id, version_id: id === "doc-new" ? "new-v1" : "old-v2", filename: "draft.txt", state: "uploaded",
        byte_size: new TextEncoder().encode(id === "doc-new" ? "older draft" : "newer draft").byteLength,
        sha256: id === "doc-new" ? digest : newer };
    },
  };
  const result = await persistEditorCopy(client, "older draft", "draft.txt", { uploadKey: "keep-separate-save-key" }, webcrypto);
  assert.equal(result.documentId, "doc-new");
  assert.equal(result.versionId, "new-v1");
  assert.equal(calls.uploads, 1);
  assert.ok(calls.metadata.includes("doc-new"));
});

test("advertised metadata rechecks current bytes before reusing an incomplete manifest candidate", async () => {
  const digest = await sha256Hex("older draft", webcrypto);
  const newestDigest = await sha256Hex("newer draft", webcrypto);
  let uploads = 0;
  const ids = [];
  const client = {
    runtimeManifest: async () => ({ editor_route_support: { document_metadata: true } }),
    workspaceManifest: async () => ({ truncated: { documents: true }, documents: [
      { document_id: "doc-old", version_id: "old-v1", version: 1, name: "draft.txt", sha256: digest, available: true },
    ] }),
    document: async id => {
      ids.push(id);
      return { id, version_id: id === "doc-old" ? "old-v2" : "new-v1", filename: "draft.txt", state: "uploaded",
        byte_size: 11, sha256: id === "doc-old" ? newestDigest : digest };
    },
    upload: async () => { uploads++; return { id: "doc-new", version_id: "new-v1", filename: "draft.txt" }; },
  };
  const result = await persistEditorCopy(client, "older draft", "draft.txt", {}, webcrypto);
  assert.equal(result.documentId, "doc-new");
  assert.deepEqual(ids, ["doc-old", "doc-new"]);
  assert.equal(uploads, 1);
});

test("accepted uploads use advertised document metadata when the workspace manifest is truncated", async () => {
  const text = "বাংলা versioned draft";
  const digest = await sha256Hex(text, webcrypto);
  let uploads = 0;
  const client = {
    runtimeManifest: async () => ({ editor_route_support: { document_metadata: true } }),
    workspaceManifest: async () => ({ documents: [], truncated: { documents: true } }),
    upload: async () => { uploads++; return { id: "doc-accepted", version_id: "accepted-v1", filename: "draft.txt" }; },
    document: async id => ({ id, version_id: "accepted-v1", filename: "draft.txt", state: "uploaded",
      sha256: digest, byte_size: new TextEncoder().encode(text).byteLength }),
  };
  const attempt = { uploadKey: "truncated-manifest-save" };
  const result = await persistEditorCopy(client, text, "draft.txt", attempt, webcrypto);
  assert.equal(result.documentId, "doc-accepted");
  assert.equal(result.versionId, "accepted-v1");
  assert.equal(attempt.uploaded.id, "doc-accepted");
  assert.equal(uploads, 1);
});

test("metadata failure after upload retains the accepted identity and retry only verifies it", async () => {
  const digest = await sha256Hex("retained draft", webcrypto);
  let uploads = 0;
  let fail = true;
  let manifestReads = 0;
  const ids = [];
  const client = {
    runtimeManifest: async () => ({ editor_route_support: { document_metadata: true } }),
    workspaceManifest: async () => { manifestReads++; return { documents: [] }; },
    upload: async (_file, key) => { assert.equal(key, "stable-accepted-key"); uploads++; return { id: "doc-accepted", version_id: "accepted-v1", filename: "draft.txt" }; },
    document: async id => {
      ids.push(id);
      if (fail) throw Object.assign(new Error("Metadata temporarily unavailable"), { status: 503 });
      return { id, version_id: "accepted-v1", filename: "draft.txt", state: "uploaded", sha256: digest, byte_size: 14 };
    },
  };
  const attempt = { uploadKey: "stable-accepted-key" };
  await assert.rejects(persistEditorCopy(client, "retained draft", "draft.txt", attempt, webcrypto), /metadata.*unavailable|could not be verified/i);
  assert.equal(attempt.uploaded.id, "doc-accepted");
  fail = false;
  const saved = await persistEditorCopy(client, "retained draft", "draft.txt", attempt, webcrypto);
  assert.equal(saved.versionId, "accepted-v1");
  assert.equal(uploads, 1);
  assert.equal(manifestReads, 1, "accepted-upload retry must not dedupe against another catalog entry");
  assert.deepEqual(ids, ["doc-accepted", "doc-accepted"]);
});

test("accepted upload verification rejects changed version metadata without creating a replacement", async () => {
  const digest = await sha256Hex("same bytes", webcrypto);
  const attempt = { uploadKey: "accepted-before-change", uploaded: { id: "doc-accepted", version_id: "accepted-v1", filename: "draft.txt" } };
  let uploads = 0;
  const client = {
    runtimeManifest: async () => ({ editor_route_support: { document_metadata: true } }),
    workspaceManifest: async () => ({ documents: [] }),
    upload: async () => { uploads++; throw new Error("must not upload again"); },
    document: async id => ({ id, version_id: "changed-v2", filename: "draft.txt", state: "uploaded", sha256: digest, byte_size: 10 }),
  };
  await assert.rejects(persistEditorCopy(client, "same bytes", "draft.txt", attempt, webcrypto), /could not be verified|changed/i);
  assert.equal(uploads, 0);
  assert.equal(attempt.uploaded.version_id, "accepted-v1");
});

test("legacy save skips known historical matches without probing an unsupported metadata route", async () => {
  const digest = await sha256Hex("legacy draft", webcrypto);
  let uploaded = false;
  let metadataReads = 0;
  const client = {
    runtimeManifest: async () => ({ editor_route_support: { document_metadata: false } }),
    workspaceManifest: async () => ({ documents: [
      { document_id: "doc-old", version_id: "old-v1", version: 1, name: "draft.txt", sha256: digest, available: true },
      { document_id: "doc-old", version_id: "old-v2", version: 2, name: "draft.txt", sha256: "a".repeat(64), available: true },
      ...(uploaded ? [{ document_id: "doc-new", version_id: "new-v1", version: 1, name: "draft.txt", sha256: digest, available: true }] : []),
    ] }),
    document: async () => { metadataReads++; throw new Error("unsupported metadata route"); },
    upload: async () => { uploaded = true; return { id: "doc-new", version_id: "new-v1", filename: "draft.txt" }; },
  };
  const saved = await persistEditorCopy(client, "legacy draft", "draft.txt", {}, webcrypto);
  assert.equal(saved.documentId, "doc-new");
  assert.equal(uploaded, true);
  assert.equal(metadataReads, 0);
});

test("legacy truncated manifests fail before upload and retain accepted attempts for verification", async () => {
  let uploads = 0;
  let metadataReads = 0;
  const client = {
    runtimeManifest: async () => ({}),
    workspaceManifest: async () => ({ documents: [], truncated: { documents: true } }),
    document: async () => { metadataReads++; throw new Error("unsupported metadata route"); },
    upload: async () => { uploads++; return { id: "unexpected", filename: "draft.txt" }; },
  };
  await assert.rejects(persistEditorCopy(client, "legacy draft", "draft.txt", {}, webcrypto), /truncated|first.*page|complete.*document/i);
  const attempt = { uploadKey: "already-accepted-key", uploaded: { id: "doc-accepted", version_id: "accepted-v1", filename: "draft.txt" } };
  await assert.rejects(persistEditorCopy(client, "legacy draft", "draft.txt", attempt, webcrypto), /truncated|first.*page|complete.*document/i);
  assert.equal(uploads, 0);
  assert.equal(metadataReads, 0);
  assert.equal(attempt.uploaded.id, "doc-accepted");
});

test("missing route discovery preserves legacy standalone saves while discovery outages remain visible", async () => {
  const digest = await sha256Hex("legacy draft", webcrypto);
  let discoveryStatus = 404;
  let metadataReads = 0;
  let uploads = 0;
  const client = {
    runtimeManifest: async () => { throw Object.assign(new Error("Discovery unavailable"), { status: discoveryStatus }); },
    workspaceManifest: async () => ({ documents: [{ document_id: "legacy", version_id: "v1", name: "draft.txt", sha256: digest, available: true }] }),
    document: async () => { metadataReads++; throw new Error("must not probe"); },
    upload: async () => { uploads++; throw new Error("must not upload"); },
  };
  assert.equal((await persistEditorCopy(client, "legacy draft", "draft.txt", {}, webcrypto)).documentId, "legacy");
  discoveryStatus = 503;
  await assert.rejects(persistEditorCopy(client, "legacy draft", "draft.txt", {}, webcrypto), /Discovery unavailable/);
  assert.equal(metadataReads, 0);
  assert.equal(uploads, 0);
});
