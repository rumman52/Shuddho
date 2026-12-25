import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import DocumentLifecyclePanel from "../src/DocumentLifecyclePanel";
import { type CoworkerClient, type SourceDocument } from "../../web-editor/src/coworker/client";

const id = "00000000-0000-4000-8000-000000000011";
const versionId = "00000000-0000-4000-8000-000000000012";
const oldId = "00000000-0000-4000-8000-000000000013";
const source: SourceDocument = { id, version_id: versionId, filename: "বাংলা.txt", kind: "txt", state: "uploaded",
  version: 2, current_version: true, revision: 4, byte_size: 40, created_at: new Date().toISOString(),
  expires_at: new Date(Date.now() + 3600000).toISOString(), restorable: true, sha256: "a".repeat(64) };
const earlier = { ...source, version_id: oldId, version: 1, current_version: false };

async function withPanel(overrides: Record<string, unknown>, run: (f: any) => Promise<void>) {
  const oldWindow = globalThis.window;
  const listeners = new Map<string, Set<() => void>>();
  globalThis.window = { confirm: () => true,
    addEventListener: (name: string, fn: () => void) => { if (!listeners.has(name)) listeners.set(name, new Set()); listeners.get(name)!.add(fn); },
    removeEventListener: (name: string, fn: () => void) => listeners.get(name)?.delete(fn),
  } as unknown as Window & typeof globalThis;
  const calls: any[] = [];
  const changed: string[] = [];
  let retries = 0;
  const client = {
    documentVersions: async (...args: any[]) => { calls.push(["versions", ...args]); return { document_id: id, versions: [source, earlier] }; },
    trashedDocuments: async (...args: any[]) => { calls.push(["trash", ...args]); return { documents: [{ ...source, trashed_at: new Date().toISOString() }] }; },
    readTextDocumentVersion: async (...args: any[]) => { calls.push(["preview", ...args]); return "আগের খসড়া"; },
    downloadDocumentVersion: async (...args: any[]) => { calls.push(["download", ...args]); },
    restoreDocumentVersion: async (...args: any[]) => { calls.push(["restoreVersion", ...args]); return { ...source, version: 3 }; },
    restoreTrashedDocument: async (...args: any[]) => { calls.push(["restoreTrash", ...args]); return { ...source, trashed_at: null }; },
    ...overrides,
  } as unknown as CoworkerClient;
  let props: React.ComponentProps<typeof DocumentLifecyclePanel> = {
    mode: "history", client, support: { versions: true, trash: true }, supportError: "", documents: [source],
    selectedDocumentId: id, onSelectDocument() {}, canStartWork: true, revision: 0,
    onChanged: value => changed.push(value), onRetry: () => { retries++; },
  };
  let tree: ReactTestRenderer;
  try {
    await act(async () => { tree = create(<DocumentLifecyclePanel {...props} />); });
    await run({ client, calls, changed, listeners, get retries() { return retries; }, get tree() { return tree; },
      text: () => JSON.stringify(tree.toJSON()),
      button: (label: string) => tree.root.findAllByType("button").find(node => node.children.join("") === label),
      update: async (next: Partial<typeof props>) => { props = { ...props, ...next }; await act(async () => tree.update(<DocumentLifecyclePanel {...props} />)); },
      unmount: async () => act(async () => tree.unmount()),
    });
  } finally { if (tree!) await act(async () => tree.unmount()); globalThis.window = oldWindow; }
}

test("document history previews immutable bytes and restores with the reviewed current version", async () => {
  await withPanel({}, async f => {
    assert.match(f.text(), /Version 2/);
    assert.match(f.text(), /Current/);
    await act(async () => f.button("Preview version 1").props.onClick());
    assert.equal(f.calls.find((call: any[]) => call[0] === "preview")[1].version_id, oldId);
    assert.match(f.text(), /আগের খসড়া/);
    await act(async () => f.button("Restore version 1").props.onClick());
    const restore = f.calls.find((call: any[]) => call[0] === "restoreVersion");
    assert.deepEqual(restore.slice(1, 4), [id, oldId, versionId]);
    assert.ok(restore[4].length > 8);
    assert.equal(f.changed.length, 1);
  });
});

test("version restoration retries a lost response with the same operation key", async () => {
  const keys: string[] = [];
  await withPanel({ restoreDocumentVersion: async (_id: string, _version: string, _current: string, key: string) => {
    keys.push(key); if (keys.length === 1) throw new Error("Connection interrupted. Try again."); return { ...source, version: 3 };
  } }, async f => {
    await act(async () => f.button("Restore version 1").props.onClick());
    assert.match(f.text(), /Connection interrupted/);
    await act(async () => f.button("Restore version 1").props.onClick());
    assert.equal(keys.length, 2); assert.equal(keys[0], keys[1]); assert.equal(f.changed.length, 1);
  });
});

test("expired content cannot be previewed, downloaded, or restored even with a stale available flag", async () => {
  await withPanel({ documentVersions: async () => ({ document_id: id, versions: [source,
    { ...earlier, expires_at: new Date(Date.now() - 1000).toISOString(), restorable: true }] }) }, async f => {
    assert.equal(f.button("Preview version 1"), undefined);
    assert.equal(f.button("Download version 1").props.disabled, true);
    assert.equal(f.button("Restore version 1").props.disabled, true);
    assert.match(f.text(), /No longer available/);
  });
});

test("Trash restore uses the document revision and remains available without new-work entitlement", async () => {
  await withPanel({}, async f => {
    await f.update({ mode: "trash", canStartWork: false });
    assert.equal(f.button("Restore বাংলা.txt").props.disabled, false);
    await act(async () => f.button("Restore বাংলা.txt").props.onClick());
    const call = f.calls.find((entry: any[]) => entry[0] === "restoreTrash");
    assert.equal(call[1].revision, 4); assert.equal(call[1].version_id, versionId);
    assert.equal(f.changed.length, 1);
    assert.match(f.text(), /does not extend its expiry/);
  });
});

test("free access permits history reads while disabling a new restored revision", async () => {
  await withPanel({}, async f => {
    await f.update({ canStartWork: false });
    assert.equal(f.button("Restore version 1").props.disabled, true);
    assert.equal(f.button("Preview version 1").props.disabled, false);
    assert.match(f.text(), /Restoring a version requires verified paid access/);
  });
});

test("history cannot restore over an unavailable current version even when older bytes remain retained", async () => {
  await withPanel({ documentVersions: async () => ({ document_id: id, versions: [
    { ...source, state: "revoked", restorable: false }, earlier,
  ] }) }, async f => {
    assert.equal(f.button("Restore version 1").props.disabled, true);
    assert.equal(f.button("Preview version 1").props.disabled, false);
    assert.match(f.text(), /current version is no longer available/);
  });
});

test("capability, sign-in, empty and retry states do not submit document mutations", async () => {
  await withPanel({}, async f => {
    await f.update({ support: { versions: false, trash: false } });
    assert.match(f.text(), /not enabled for this workspace/);
    await act(async () => f.button("Check availability again").props.onClick());
    assert.equal(f.retries, 1);
    await f.update({ support: null, supportError: "Workspace unavailable" });
    assert.match(f.text(), /Workspace unavailable/);
    await f.update({ client: null });
    assert.equal(f.tree.root.findByType("a").props.href, "/login?returnTo=%2Fwriting");
    assert.equal(f.calls.filter((call: any[]) => call[0].startsWith("restore")).length, 0);
  });
});

test("leaving private version history aborts a pending preview and discards its late text", async () => {
  let release!: (value: string) => void;
  let signal: AbortSignal | undefined;
  await withPanel({ readTextDocumentVersion: async (_source: SourceDocument, supplied: AbortSignal) => {
    signal = supplied; return new Promise<string>(resolve => { release = resolve; });
  } }, async f => {
    await act(async () => { f.button("Preview version 1").props.onClick(); });
    await f.update({ client: null });
    assert.equal(signal?.aborted, true);
    await act(async () => release("Old owner's private text"));
    assert.doesNotMatch(f.text(), /Old owner's private text/);
    assert.equal(f.changed.length, 0);
  });
});

test("changing document selection aborts a pending restore before its late result reaches the parent", async () => {
  let release!: (value: SourceDocument) => void;
  let signal: AbortSignal | undefined;
  await withPanel({ restoreDocumentVersion: async (_id: string, _version: string, _current: string, _key: string, supplied: AbortSignal) => {
    signal = supplied; return new Promise<SourceDocument>(resolve => { release = resolve; });
  } }, async f => {
    await act(async () => { f.button("Restore version 1").props.onClick(); });
    await f.update({ selectedDocumentId: oldId, documents: [{ ...source, id: oldId }] });
    assert.equal(signal?.aborted, true);
    await act(async () => release({ ...source, version: 3 }));
    assert.equal(f.changed.length, 0);
  });
});

test("history navigation cancellation releases controls and ignores a late private preview", async () => {
  let release!: (value: string) => void;
  let count = 0;
  let firstSignal: AbortSignal | undefined;
  await withPanel({ readTextDocumentVersion: async (_source: SourceDocument, signal: AbortSignal) => {
    count++;
    if (count > 1) return "Current preview";
    firstSignal = signal; return new Promise<string>(resolve => { release = resolve; });
  } }, async f => {
    await act(async () => { f.button("Preview version 1").props.onClick(); });
    await act(async () => { for (const listener of f.listeners.get("popstate")) listener(); });
    assert.equal(firstSignal?.aborted, true);
    assert.equal(f.button("Preview version 1").props.disabled, false);
    await act(async () => f.button("Preview version 1").props.onClick());
    await act(async () => release("Interrupted preview"));
    assert.match(f.text(), /Current preview/); assert.doesNotMatch(f.text(), /Interrupted preview/);
  });
});
