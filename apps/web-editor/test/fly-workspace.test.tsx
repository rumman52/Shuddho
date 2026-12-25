import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { createHash } from "node:crypto";
import { act, create, type ReactTestInstance, type ReactTestRenderer } from "react-test-renderer";
import { renderToString } from "react-dom/server.browser";
import FlyWorkspace, { buildLineDiff, normalizeStoredDraft } from "../src/coworker/FlyWorkspace";
import type { CoworkerClient } from "../src/coworker/client";
import FlyRepositoryPanel from "../src/coworker/FlyRepositoryPanel";
import FlyCodePanel from "../src/coworker/FlyCodePanel";

function action(root: ReactTestInstance, label: string) {
  const found = root.findAllByType("button").find(item => item.children.includes(label));
  assert.ok(found, `Missing ${label}`); return found;
}

async function repositoryWorkspace(run: (tree: ReactTestRenderer, state: any) => Promise<void>, stale = false) {
  const oldWindow = globalThis.window;
  const storage = new Map<string, string>();
  globalThis.window = { location: { search: "", hostname: "localhost" }, setInterval, clearInterval,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, sessionStorage: {
    getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => storage.set(key, value),
  } } as unknown as Window & typeof globalThis;
  const projectId = "00000000-0000-4000-8000-000000000001";
  const source = "def answer():\n    return 42\n";
  const digest = createHash("sha256").update(source).digest("hex");
  const documents: any[] = [];
  const syncs: any[] = [];
  let workspace: any = { project_id: projectId, revision: 0, sha256: "", repository: "", branch: "", commit_sha: "", files: [] };
  const client = {
    sandboxSessions: async () => ({ enabled: false, sessions: [] }), conversations: async () => ({ items: [] }),
    projects: async () => ({ items: [{ id: projectId, name: "Repository project" }, { id: "00000000-0000-4000-8000-000000000099", name: "Other project" }] }),
    githubStatus: async () => ({ enabled: true }), githubInstallations: async () => ({ items: [] }),
    githubRepository: async () => ({ repository: { project_id: projectId, full_name: "acme/demo", default_branch: "main", can_read_contents: true } }),
    githubRepositoryTree: async () => ({ repository: "acme/demo", branch: "main", commit_sha: "a".repeat(40), files: [], truncated: false }),
    flyCodeStatus: async () => ({ generation_enabled: true, repository_execution_enabled: false, automated_repair_enabled: false, supported_test_profiles: ["python_unittest"] }),
    flyWorkspace: async () => workspace, flyPatchProposals: async () => [], flyRepositoryTests: async () => ({ items: [] }),
    workspaceManifest: async () => ({ documents }),
    project: async () => ({ id: projectId, revision: 1, resources: [] }), linkProjectResource: async () => undefined,
    upload: async (file: File) => {
      const content = await file.text(); const id = "00000000-0000-4000-8000-" + String(documents.length + 1).padStart(12, "0");
      documents.push({ document_id: id, version_id: id, name: file.name, available: true, sha256: createHash("sha256").update(content).digest("hex"), content });
      return { id };
    },
    syncFlyWorkspace: async (_id: string, payload: any) => {
      syncs.push(payload);
      if (stale) throw new Error("The Fly workspace changed. Reload it before syncing.");
      workspace = { ...payload, project_id: projectId, revision: 1, sha256: "b".repeat(64), files: payload.files.map((file: any) => ({ ...file,
        content: documents.find(item => item.document_id === file.document_id).content })) };
      return workspace;
    },
  };
  let tree!: ReactTestRenderer;
  try {
    await act(async () => { tree = create(<FlyWorkspace client={client as unknown as CoworkerClient} accountId="owner" />); });
    await act(async () => tree.root.findByProps({ "aria-label": "Attach saved files to project" }).props.onChange({ target: { value: projectId } }));
    await act(async () => tree.root.findByType(FlyRepositoryPanel).props.onImportFiles([{ repository: "acme/demo", branch: "main", commit_sha: "a".repeat(40),
      path: "src/answer.py", content: source, byte_size: new TextEncoder().encode(source).length, sha256: digest, blob_sha: "c".repeat(40) }]));
    await act(async () => action(tree.root, "Tests").props.onClick());
    await run(tree, { projectId, source, digest, syncs, documents, storage, client });
  } finally { if (tree) await act(async () => tree.unmount()); globalThis.window = oldWindow; }
}

async function holdRepositoryImport(tree: ReactTestRenderer, state: any, boundary: "download" | "integrity") {
  const originOwner = tree.root.findByType(FlyWorkspace).props.accountId;
  const content = "def imported_helper():\n    return 7\n";
  const incoming = { repository: "acme/demo", branch: "main", commit_sha: "a".repeat(40), path: "src/extra.py", content,
    byte_size: new TextEncoder().encode(content).length, sha256: createHash("sha256").update(content).digest("hex"), blob_sha: "e".repeat(40) };
  state.client.githubRepositoryTree = async () => ({ repository: incoming.repository, branch: incoming.branch, commit_sha: incoming.commit_sha,
    files: [{ path: incoming.path, size: incoming.byte_size, sha: incoming.blob_sha }], truncated: false });
  await act(async () => { action(tree.root, "Refresh files").props.onClick(); });
  await act(async () => {
    tree.root.findByType(FlyRepositoryPanel).findByProps({ type: "checkbox" }).props.onChange({ target: { checked: true } });
  });
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let entered!: () => void;
  const started = new Promise<void>(resolve => { entered = resolve; });
  const wait = async () => { entered(); await held; };
  const digest = globalThis.crypto.subtle.digest;
  const pendingHashes: Promise<ArrayBuffer>[] = [];
  state.client.githubRepositoryFile = async (projectId: string, path: string, commit: string) => {
    assert.equal(projectId, state.projectId);
    assert.equal(path, "src/extra.py");
    assert.equal(commit, "a".repeat(40));
    if (boundary === "download") await wait();
    return incoming;
  };
  globalThis.crypto.subtle.digest = (algorithm, data) => {
    const pending = (async () => {
      if (boundary === "integrity") await wait();
      return digest.call(globalThis.crypto.subtle, algorithm, data);
    })();
    pendingHashes.push(pending);
    return pending;
  };
  await act(async () => { action(tree.root, "Add 1 file(s) to Fly").props.onClick(); await started; });
  let completion: Promise<void> | undefined;
  const finish = () => completion ??= (async () => {
    try {
      await act(async () => { release(); });
      await act(async () => { await Promise.all(pendingHashes); });
      // CoworkerGate remounts the workspace for a different authenticated owner;
      // an old child has no visible completion notice in the replacement tree.
      if (tree.root.findByType(FlyWorkspace).props.accountId !== originOwner) return;
      const deadline = Date.now() + 2000;
      while (true) {
        const panel = tree.root.findByType(FlyRepositoryPanel);
        const done = panel.findAllByProps({ role: "alert" }).length > 0 ||
          panel.findAllByProps({ role: "status" }).some(node => node.children.some(text => typeof text === "string" && text.startsWith("Imported ")));
        if (done) return;
        assert.ok(Date.now() < deadline, "the real repository import must finish");
        await act(async () => { await new Promise(resolve => setTimeout(resolve, 1)); });
      }
    } finally { globalThis.crypto.subtle.digest = digest; }
  })();
  return { incoming, finish };
}

for (const boundary of ["download", "integrity"] as const) {
  for (const change of ["draft", "project", "owner", "repository"] as const) {
    test(`Fly repository import keeps the current draft when the ${change} changes during ${boundary}`, async () => {
      await repositoryWorkspace(async (tree, state) => {
        const originalKey = "rukh-fly-workspace:v1:owner:project:" + state.projectId;
        const originalDraft = JSON.parse(state.storage.get(originalKey));
        const { finish } = await holdRepositoryImport(tree, state, boundary);
        try {
          let currentKey = originalKey;
          if (change === "draft") {
            const editor = tree.root.findByProps({ "aria-label": "Code editor" });
            assert.equal(editor.props.disabled, false, "typing remains available while the repository import awaits");
            await act(async () => editor.props.onChange({ target: { value: "def answer():\n    return 999 # NEWER_EDIT\n" } }));
          } else if (change === "project") {
            const project = tree.root.findByProps({ "aria-label": "Attach saved files to project" });
            assert.equal(project.props.disabled, false, "project switching remains available while the repository import awaits");
            const other = "00000000-0000-4000-8000-000000000099";
            await act(async () => project.props.onChange({ target: { value: other } }));
            await act(async () => tree.root.findByProps({ "aria-label": "Code editor" }).props.onChange({ target: { value: "# OTHER_PROJECT_PRIVATE_DRAFT\n" } }));
            currentKey = "rukh-fly-workspace:v1:owner:project:" + other;
          } else if (change === "owner") {
            currentKey = "rukh-fly-workspace:v1:other-owner";
            state.storage.set(currentKey, JSON.stringify({ activeId: "other-source", files: [
              { id: "other-source", name: "other.py", language: "python", content: "# OTHER_OWNER_PRIVATE_DRAFT\n" },
            ] }));
            await act(async () => tree.update(<FlyWorkspace key="other-owner" client={state.client as CoworkerClient} accountId="other-owner" />));
          } else {
            // A refreshed binding can arrive independently of the held import.
            // Keep owner, project and the exact draft unchanged in this case.
            const refreshed = { ...state.client,
              githubRepository: async () => ({ repository: { project_id: state.projectId, full_name: "acme/other", default_branch: "main", can_read_contents: true } }),
              githubRepositoryTree: async () => ({ repository: "acme/other", branch: "main", commit_sha: "f".repeat(40), files: [], truncated: false }),
            };
            await act(async () => tree.update(<FlyWorkspace client={refreshed as CoworkerClient} accountId="owner" />));
            assert.ok(JSON.stringify(tree.toJSON()).includes("acme/other"));
          }
          const expected = JSON.parse(state.storage.get(currentKey));
          await finish();
          assert.deepEqual(JSON.parse(state.storage.get(currentKey)), expected,
            "a late import must not restore old bytes or insert another scope's source");
          if (change === "project" || change === "owner") {
            assert.deepEqual(JSON.parse(state.storage.get(originalKey)), originalDraft, "the originating draft is preserved too");
          }
          const panel = tree.root.findByType(FlyRepositoryPanel);
          if (change === "owner") {
            assert.equal(panel.findAllByProps({ role: "alert" }).length, 0,
              "an old owner's import notice must not leak into the remounted workspace");
          } else {
            assert.ok(panel.findAllByProps({ role: "alert" }).some(node => /changed.*import|import.*changed/i.test(node.children.join(""))),
              "a discarded import must show a retryable error in the repository panel");
          }
          assert.deepEqual(state.documents, [], "import must remain read-only until an explicit save or sync");
          assert.deepEqual(state.syncs, []);
        } finally { await finish(); }
      });
    });
  }
}

test("Fly repository import appends a verified pinned file when its originating scope stays current", async () => {
  await repositoryWorkspace(async (tree, state) => {
    const key = "rukh-fly-workspace:v1:owner:project:" + state.projectId;
    const before = JSON.parse(state.storage.get(key));
    const { incoming, finish } = await holdRepositoryImport(tree, state, "download");
    await finish();
    const after = JSON.parse(state.storage.get(key));
    assert.equal(after.files.length, 2);
    assert.deepEqual(after.files[0], before.files[0], "import preserves the existing file and its provenance");
    assert.equal(after.files[1].content, "def imported_helper():\n    return 7\n");
    assert.deepEqual(after.files[1].origin, { repository: "acme/demo", path: "src/extra.py", branch: "main",
      commitSha: "a".repeat(40), repositorySha: "e".repeat(40), sourceSha256: incoming.sha256 });
    assert.equal(after.activeId, after.files[1].id);
    assert.equal(tree.root.findByType(FlyRepositoryPanel).findAllByProps({ role: "alert" }).length, 0);
    assert.deepEqual(state.documents, []);
    assert.deepEqual(state.syncs, []);
  });
});

test("Fly sync preserves repository paths and hydrates the editor from the verified server manifest", async () => {
  await repositoryWorkspace(async (tree, state) => {
    await act(async () => { await action(tree.root, "Sync workspace").props.onClick(); });
    assert.equal(state.syncs.length, 1);
    assert.equal(state.syncs[0].expected_revision, 0);
    assert.equal(state.syncs[0].files.length, 1, "the untouched starter file is replaced by the imported repository snapshot");
    const imported = state.syncs[0].files.find((item: any) => item.path === "src/answer.py");
    assert.ok(imported, "repository directories must survive sync");
    assert.equal(imported.origin.source_sha256, state.digest);
    assert.equal(tree.root.findByProps({ "aria-label": "Code editor" }).props.value, state.source);
    assert.ok(JSON.stringify(tree.toJSON()).includes("Saved revision"));
  });
});

test("Fly sync preserves imported empty package files without adding placeholder bytes", async () => {
  await repositoryWorkspace(async (tree, state) => {
    const emptyDigest = createHash("sha256").update("").digest("hex");
    await act(async () => tree.root.findByType(FlyRepositoryPanel).props.onImportFiles([{
      repository: "acme/demo", branch: "main", commit_sha: "a".repeat(40),
      path: "src/__init__.py", content: "", byte_size: 0, sha256: emptyDigest, blob_sha: "d".repeat(40),
    }]));
    assert.equal(action(tree.root, "Save").props.disabled, false);
    await act(async () => { await action(tree.root, "Save").props.onClick(); });
    assert.equal(state.documents.at(-1).content, "");
    await act(async () => { await action(tree.root, "Sync workspace").props.onClick(); });
    assert.equal(state.syncs.length, 1);
    const saved = state.syncs[0].files.find((item: any) => item.path === "src/__init__.py");
    assert.ok(saved, "empty package files remain part of the reviewed snapshot");
    assert.equal(saved.byte_size, 0);
    assert.equal(saved.sha256, emptyDigest);
    assert.equal(saved.origin.source_sha256, emptyDigest);
    assert.equal(state.documents.find((item: any) => item.document_id === saved.document_id).content, "");
    assert.equal(tree.root.findByProps({ "aria-label": "Code editor" }).props.value, "");
    assert.equal(tree.root.findByType(FlyCodePanel).props.localChanges, false);
  });
});

test("Fly stale sync keeps edited code and project switching restores each local draft", async () => {
  await repositoryWorkspace(async (tree, state) => {
    const changed = "def answer():\n    return 43\n";
    await act(async () => tree.root.findByProps({ "aria-label": "Code editor" }).props.onChange({ target: { value: changed } }));
    await act(async () => { await action(tree.root, "Sync workspace").props.onClick(); });
    assert.equal(tree.root.findByProps({ "aria-label": "Code editor" }).props.value, changed);
    assert.ok(JSON.stringify(tree.toJSON()).includes("workspace changed"));
    await act(async () => tree.root.findByProps({ "aria-label": "Attach saved files to project" }).props.onChange({ target: { value: "00000000-0000-4000-8000-000000000099" } }));
    assert.ok(!tree.root.findByProps({ "aria-label": "Code editor" }).props.value.includes("return 43"));
    await act(async () => tree.root.findByProps({ "aria-label": "Attach saved files to project" }).props.onChange({ target: { value: state.projectId } }));
    assert.equal(tree.root.findByProps({ "aria-label": "Code editor" }).props.value, changed);
  }, true);
});

test("Fly gives distinct editor identities to paths sharing one immutable version", async () => {
  await repositoryWorkspace(async (tree, state) => {
    const saved = { project_id: state.projectId, revision: 1, sha256: "b".repeat(64), repository: "acme/demo", branch: "main", commit_sha: "a".repeat(40),
      files: ["src/a.py", "src__a.py"].map(path => ({ path, content: state.source, sha256: state.digest,
        byte_size: new TextEncoder().encode(state.source).length, document_id: "shared-document", version_id: "shared-version", origin: null })) };
    await act(async () => { await tree.root.findByType(FlyCodePanel).props.onWorkspaceLoaded(saved); });
    const changed = "def answer():\n    return 99\n";
    await act(async () => tree.root.findByProps({ "aria-label": "Code editor" }).props.onChange({ target: { value: changed } }));
    const other = tree.root.findAllByType("button").find(button => button.findAllByType("span").some(span => span.children.includes("src__a.py")));
    assert.ok(other, "the second path remains a separate editor file");
    await act(async () => other.props.onClick());
    assert.equal(tree.root.findByProps({ "aria-label": "Code editor" }).props.value, state.source,
      "editing a different path must not replace this file's bytes");
  });
});

test("Fly panel refresh cannot clear a pending save or attach saved metadata to newer edits", async () => {
  await repositoryWorkspace(async (tree, state) => {
    await act(async () => { await action(tree.root, "Sync workspace").props.onClick(); });
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    let entered!: () => void;
    const started = new Promise<void>(resolve => { entered = resolve; });
    state.client.workspaceManifest = async () => { entered(); await held; return { documents: state.documents }; };
    let saving!: Promise<void>;
    await act(async () => { saving = action(tree.root, "Save").props.onClick(); await started; });
    try {
      assert.equal(action(tree.root, "Refresh status").props.disabled, true,
        "panel actions must respect the active parent save");
      await act(async () => { await action(tree.root, "Refresh status").props.onClick(); });
      assert.equal(tree.root.findByProps({ "aria-label": "Code editor" }).props.disabled, true,
        "finishing a panel action cannot release another operation's editor lock");
      // Simulate a queued editor event even while the control is disabled.
      const changed = "def answer():\n    return 101\n";
      await act(async () => tree.root.findByProps({ "aria-label": "Code editor" }).props.onChange({ target: { value: changed } }));
      await act(async () => { release(); await saving; });
      assert.equal(tree.root.findByProps({ "aria-label": "Code editor" }).props.value, changed);
      assert.equal(tree.root.findByType(FlyCodePanel).props.localChanges, true,
        "completion for the old bytes cannot mark newer bytes synchronized");
    } finally { await act(async () => { release(); await saving; }); }
  });
});

test("Fly ignores saved metadata from an earlier owner even when editor identities coincide", async () => {
  await repositoryWorkspace(async (tree, state) => {
    const key = "rukh-fly-workspace:v1:owner:project:" + state.projectId;
    const draft = JSON.parse(state.storage.get(key));
    const changed = "def answer():\n    return 207\n";
    state.storage.set("rukh-fly-workspace:v1:other-owner", JSON.stringify({ ...draft,
      files: draft.files.map((file: any) => ({ ...file, content: changed, saved: undefined })) }));
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    let entered!: () => void;
    const started = new Promise<void>(resolve => { entered = resolve; });
    state.client.workspaceManifest = async () => { entered(); await held; return { documents: state.documents }; };
    let saving!: Promise<void>;
    await act(async () => { saving = action(tree.root, "Save").props.onClick(); await started; });
    try {
      await act(async () => { tree.update(<FlyWorkspace client={state.client as CoworkerClient} accountId="other-owner" />); });
      await act(async () => { release(); await saving; });
      assert.equal(tree.root.findByProps({ "aria-label": "Code editor" }).props.value, changed);
      const stored = JSON.parse(state.storage.get("rukh-fly-workspace:v1:other-owner"));
      assert.equal(stored.files[0].saved, undefined, "another owner's save cannot attach its private document version");
    } finally { await act(async () => { release(); await saving; }); }
  });
});

for (const boundary of ["catalog", "project"] as const) {
  for (const change of ["draft", "owner"] as const) {
    test(`Fly sync stops before further writes when the ${change} changes during the ${boundary} read`, async () => {
      await repositoryWorkspace(async (tree, state) => {
        let release!: () => void;
        const held = new Promise<void>(resolve => { release = resolve; });
        let entered!: () => void;
        const started = new Promise<void>(resolve => { entered = resolve; });
        const method = boundary === "catalog" ? "workspaceManifest" : "project";
        const original = state.client[method];
        state.client[method] = async (...args: any[]) => { entered(); await held; return original(...args); };
        const uploads: string[] = [];
        const links: string[] = [];
        const upload = state.client.upload;
        state.client.upload = async (file: File) => { uploads.push(await file.text()); return upload(file); };
        state.client.linkProjectResource = async (...args: string[]) => { links.push(args.join(":")); };
        let syncing!: Promise<void>;
        await act(async () => { syncing = action(tree.root, "Sync workspace").props.onClick(); await started; });
        try {
          if (change === "owner") {
            await act(async () => tree.update(<FlyWorkspace client={state.client as CoworkerClient} accountId="other-owner" />));
          } else {
            // An editor event can already be queued when the sync disables its control.
            await act(async () => tree.root.findByProps({ "aria-label": "Code editor" }).props.onChange({
              target: { value: "def answer():\n    return 9001\n" },
            }));
          }
          await act(async () => { release(); await syncing; });
          assert.equal(uploads.length, boundary === "catalog" ? 0 : 1,
            "a superseded sync cannot upload more source snapshots");
          assert.deepEqual(links, [], "a superseded sync cannot attach obsolete files to the project");
          assert.deepEqual(state.syncs, [], "the obsolete snapshot cannot become the saved workspace");
          if (change === "draft") {
            assert.equal(tree.root.findByProps({ "aria-label": "Code editor" }).props.value, "def answer():\n    return 9001\n");
          }
        } finally { await act(async () => { release(); await syncing; }); }
      });
    });
  }
}

test("Fly renders an agent-first Codex-style workspace with explicit runtime boundaries", () => {
  const html = renderToString(<FlyWorkspace client={{} as CoworkerClient} accountId="test-account" />);
  assert.match(html, /Fly code workspace/);
  assert.match(html, /Fly file explorer/);
  assert.match(html, /Recent coding tasks/);
  assert.match(html, /What are we building/);
  assert.match(html, /Code &amp; changes/);
  assert.match(html, /Code editor/);
  assert.match(html, /Run Python 3\.11/);
  assert.match(html, /Ask Rukh to review/);
  assert.match(html, /Terminal output/);
  assert.match(html, /Rukh Agent/);
  assert.match(html, /Ask Rukh about this code/);
  assert.match(html, /GitHub repository browsing and multi-file source context/);
  assert.match(html, /aria-label="GitHub repository"/);
  assert.match(html, /REPOSITORY/);
  assert.match(html, />Tests</);
});


test("Fly restores only valid source files and falls back to a valid active file", () => {
  const draft = normalizeStoredDraft({
    activeId: "missing-file",
    files: [
      {
        id: "valid-html",
        name: "../index.html",
        language: "html",
        content: "<h1>Saved source</h1>",
        saved: { documentId: "doc-1", versionId: "version-1", sha256: "abc123", filename: "index.html" },
        origin: {
          repository: "acme/demo",
          path: "src/index.html",
          branch: "main",
          commitSha: "a".repeat(40),
          repositorySha: "b".repeat(40),
        },
      },
      { id: "invalid-language", name: "bad.exe", language: "exe", content: "not executable" },
      { id: "oversized", name: "large.txt", language: "text", content: "x".repeat(512 * 1024 + 1) },
    ],
  });

  assert.equal(draft.files.length, 1);
  assert.equal(draft.files[0].id, "valid-html");
  assert.equal(draft.files[0].name, "index.html");
  assert.equal(draft.files[0].saved?.documentId, "doc-1");
  assert.equal(draft.files[0].origin?.repository, "acme/demo");
  assert.equal(draft.files[0].origin?.path, "src/index.html");
  assert.equal(draft.activeId, "valid-html");
});

test("Fly malformed stored drafts safely restore the starter file", () => {
  const draft = normalizeStoredDraft({ files: "not-an-array", activeId: "missing" });
  assert.equal(draft.files.length, 1);
  assert.equal(draft.files[0].id, "fly-main");
  assert.equal(draft.files[0].name, "main.py");
  assert.equal(draft.activeId, "fly-main");
});


test("Fly local diff reports added and removed lines without claiming repository history", () => {
  assert.deepEqual(buildLineDiff("before", "after"), [
    { kind: "remove", text: "before" },
    { kind: "add", text: "after" },
  ]);
  assert.deepEqual(buildLineDiff("same\nline", "same\nline"), []);
  assert.equal(buildLineDiff(Array(301).fill("x").join("\n"), "small"), null);
});

async function withGitHubSetup(
  search: string,
  run: (tree: ReactTestRenderer, state: {
    ownProject: string;
    otherProject: string;
    releaseProjects: (items: Array<{ id: string; name: string }>) => void;
    scopedReads: string[];
    writes: string[];
    focused: string[];
  }) => Promise<void>,
) {
  const oldWindow = globalThis.window;
  const storage = new Map<string, string>();
  globalThis.window = {
    location: { search, pathname: "/fly", hostname: "localhost", href: "http://localhost/fly" + search },
    setInterval, clearInterval,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    sessionStorage: { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => { storage.set(key, value); } },
  } as unknown as Window & typeof globalThis;
  const ownProject = "00000000-0000-4000-8000-000000000001";
  const otherProject = "00000000-0000-4000-8000-000000000099";
  let releaseProjects!: (items: Array<{ id: string; name: string }>) => void;
  const projectList = new Promise<{ items: Array<{ id: string; name: string }> }>(resolve => { releaseProjects = items => resolve({ items }); });
  const scopedReads: string[] = [];
  const writes: string[] = [];
  const focused: string[] = [];
  const client = {
    sandboxSessions: async () => ({ enabled: false, sessions: [] }),
    conversations: async () => ({ items: [] }),
    projects: async () => projectList,
    githubStatus: async () => ({ enabled: true }),
    githubInstallations: async () => ({ items: [] }),
    githubRepository: async (projectId: string) => { scopedReads.push(projectId); return { repository: null }; },
    githubStart: async () => { writes.push("githubStart"); },
    flyCodeStatus: async () => ({ generation_enabled: false, repository_execution_enabled: false, automated_repair_enabled: false }),
    flyWorkspace: async (projectId: string) => { scopedReads.push(projectId); return { project_id: projectId, revision: 0, sha256: "", files: [] }; },
    flyPatchProposals: async () => [],
  } as unknown as CoworkerClient;
  let tree!: ReactTestRenderer;
  try {
    await act(async () => {
      tree = create(<FlyWorkspace client={client} accountId="owner" />, { createNodeMock: node =>
        node.props["aria-label"] === "GitHub repository" ? { focus() { focused.push("GitHub repository"); }, scrollIntoView() {} } : null });
    });
    await run(tree, { ownProject, otherProject, releaseProjects, scopedReads, writes, focused });
  } finally {
    if (tree) await act(async () => tree.unmount());
    globalThis.window = oldWindow;
  }
}

test("GitHub plugin handoff validates the owned project before selecting and focuses setup once", async () => {
  await withGitHubSetup("?setup=github&project=00000000-0000-4000-8000-000000000001", async (tree, state) => {
    assert.equal(tree.root.findByProps({ "aria-label": "Attach saved files to project" }).props.value, "");
    assert.deepEqual(state.scopedReads, [], "the query must not trigger a scoped repository read before the project list resolves");
    assert.deepEqual(state.focused, []);
    await act(async () => state.releaseProjects([{ id: state.ownProject, name: "Owned project" }, { id: state.otherProject, name: "Another owned project" }]));
    assert.equal(tree.root.findByProps({ "aria-label": "Attach saved files to project" }).props.value, state.ownProject);
    assert.equal(tree.root.findByType(FlyRepositoryPanel).props.projectId, state.ownProject);
    assert.equal(tree.root.findByProps({ "aria-label": "GitHub repository" }).props.id, "github-repository");
    assert.ok(state.scopedReads.length > 0);
    assert.ok(state.scopedReads.every(id => id === state.ownProject));
    assert.deepEqual(state.focused, ["GitHub repository"]);
    assert.deepEqual(state.writes, [], "visiting setup must not start GitHub authorization");
    await act(async () => tree.root.findByProps({ "aria-label": "Attach saved files to project" }).props.onChange({ target: { value: state.otherProject } }));
    assert.equal(tree.root.findByProps({ "aria-label": "Attach saved files to project" }).props.value, state.otherProject);
    assert.deepEqual(state.focused, ["GitHub repository"], "later updates must not steal keyboard focus");
  });
});

test("GitHub setup rejects a project absent from the signed-in account without scoped reads", async () => {
  await withGitHubSetup("?setup=github&project=00000000-0000-4000-8000-000000000099", async (tree, state) => {
    await act(async () => state.releaseProjects([{ id: state.ownProject, name: "Owned project" }]));
    assert.equal(tree.root.findByProps({ "aria-label": "Attach saved files to project" }).props.value, "");
    assert.deepEqual(state.scopedReads, []);
    assert.deepEqual(state.writes, []);
    assert.deepEqual(state.focused, ["GitHub repository"]);
    assert.match(JSON.stringify(tree.toJSON()), /requested project is not available in this account/);
    assert.ok(tree.root.findByType(FlyRepositoryPanel).findAllByType("a").some(link => link.props.href === "/coworker?view=projects"));
  });
});

test("ordinary Fly navigation does not treat an unrelated project query as GitHub setup", async () => {
  await withGitHubSetup("?project=00000000-0000-4000-8000-000000000001", async (tree, state) => {
    await act(async () => state.releaseProjects([{ id: state.ownProject, name: "Owned project" }]));
    assert.equal(tree.root.findByProps({ "aria-label": "Attach saved files to project" }).props.value, "");
    assert.deepEqual(state.scopedReads, []);
    assert.deepEqual(state.focused, []);
    assert.deepEqual(state.writes, []);
  });
});
