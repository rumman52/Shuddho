import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { act, create, type ReactTestInstance, type ReactTestRenderer } from "react-test-renderer";
import PluginsWorkspace from "./PluginsWorkspace";
import ActionWorkspace from "./ActionWorkspace";
import { type CoworkerClient } from "./client";
import { githubSetupHref, readGitHubSetup } from "./pluginNavigation";

const client = {
  connections: async () => ({
    enabled: true, social_publishing_enabled: false, document_sharing_enabled: true, connections: [],
  }),
  githubStatus: async () => ({ enabled: true }),
} as unknown as CoworkerClient;

function plugin(root: ReactTestInstance, name: string) {
  const card = root.findAllByProps({ className: "rukh-project-card" }).find(item => item.findByType("strong").children.join("") === name);
  assert.ok(card, `Missing plugin ${name}`);
  return card;
}

function button(root: ReactTestInstance, label: string) {
  const control = root.findAllByType("button").find(item => item.children.join("") === label);
  assert.ok(control, `Missing button ${label}`);
  return control;
}

function view(openForReview: boolean) {
  return <PluginsWorkspace client={client} openForReview={openForReview}>
    {() => <section aria-label="Action review"><h2>Needs your approval</h2></section>}
  </PluginsWorkspace>;
}

test("Agent proposal navigation exposes its approval preview without granting approval", async () => {
  // Test the real component's ref/effect contract: the rendered preview
  // remains in the native details disclosure and opens only on focused entry.
  const management = { open: false };
  let tree!: ReactTestRenderer;
  try {
    await act(async () => {
      tree = create(view(true), {
        createNodeMock: node =>
          node.type === "details" && node.props.className === "rukh-plugin-management"
            ? management : null,
      });
    });
    assert.equal(management.open, true);
    assert.equal(
      tree.root.findByProps({ "aria-label": "Action review" }).findByType("h2").children.join(""),
      "Needs your approval",
    );
    // Clearing the focused action after loading must not collapse the preview.
    await act(async () => { tree.update(view(false)); });
    assert.equal(management.open, true);
    // The user can still close the disclosure manually; no controlled
    // open={true} prop prevents closing and no action is approved or sent.
    management.open = false;
    await act(async () => { tree.update(view(false)); });
    assert.equal(management.open, false);
  } finally {
    if (tree) await act(async () => { tree.unmount(); });
  }
});

test("ordinary Plugins navigation leaves approvals collapsed", async () => {
  const management = { open: false };
  let tree!: ReactTestRenderer;
  try {
    await act(async () => {
      tree = create(view(false), {
        createNodeMock: node =>
          node.type === "details" && node.props.className === "rukh-plugin-management"
            ? management : null,
      });
    });
    assert.equal(management.open, false);
    // A focused Agent review navigates into a newly mounted Plugins workspace.
    // This intentionally opens on entry; a later prop update cannot override
    // a user's choice to close the native details disclosure.
    await act(async () => { tree.unmount(); });
    await act(async () => {
      tree = create(view(true), {
        createNodeMock: node =>
          node.type === "details" && node.props.className === "rukh-plugin-management"
            ? management : null,
      });
    });
    assert.equal(management.open, true);
  } finally {
    if (tree) await act(async () => { tree.unmount(); });
  }
});

test("selecting an available plugin opens its actual connection controls", async () => {
  const management = { open: false, scrollIntoView() {} };
  let tree!: ReactTestRenderer;
  try {
    await act(async () => {
      tree = create(view(false), {
        createNodeMock: node => node.type === "details" && node.props.className === "rukh-plugin-management" ? management : null,
      });
    });
    const gmail = tree.root.findAllByProps({ className: "rukh-project-card" }).find(card => card.findByType("strong").children.join("") === "Gmail")!;
    await act(async () => { gmail.props.onClick(); });
    assert.equal(management.open, true);
  } finally {
    if (tree) await act(async () => { tree.unmount(); });
  }
});

test("GitHub opens the existing Fly repository workflow instead of a coming-soon placeholder", async () => {
  let tree!: ReactTestRenderer;
  try {
    await act(async () => { tree = create(view(false)); });
    const github = tree.root.findAllByProps({ className: "rukh-project-card" }).find(card => card.findByType("strong").children.join("") === "GitHub")!;
    assert.equal(github.findByType("small").children.join(""), "Available in Fly");
    await act(async () => { github.props.onClick(); });
    assert.ok(tree.root.findAllByType("a").some(link => link.props.href.startsWith("/fly")));
  } finally {
    if (tree) await act(async () => { tree.unmount(); });
  }
});

test("plugin setup focuses its connection without retargeting a draft or authorizing an action", async () => {
  const writes: string[] = [];
  const focused: string[] = [];
  const scrolled: string[] = [];
  const management = { open: false, scrollIntoView() { scrolled.push("management"); } };
  const liveClient = {
    ...client,
    connections: async () => ({ enabled: true, social_publishing_enabled: true, document_sharing_enabled: true, connections: [] }),
    actions: async () => ({ actions: [] }),
    actionArtifacts: async () => ({ attachments_enabled: false, document_sharing_enabled: true, artifacts: [] }),
    actionRecipients: async () => ({ enabled: false, recipients: [] }),
    connectGoogle: async () => { writes.push("connectGoogle"); },
    connectLinkedIn: async () => { writes.push("connectLinkedIn"); },
    prepareAction: async () => { writes.push("prepareAction"); },
    approveAction: async () => { writes.push("approveAction"); },
  } as unknown as CoworkerClient;
  let tree!: ReactTestRenderer;
  try {
    await act(async () => {
      tree = create(<PluginsWorkspace client={liveClient}>
        {(onConnectionsChanged, connectionFocus) => <ActionWorkspace client={liveClient} account="account-one" emailDraft={{ subject: "Keep this draft", body: "Keep this message" }} socialDraft={null} onConnectionsChanged={onConnectionsChanged} connectionFocus={connectionFocus} />}
      </PluginsWorkspace>, {
        createNodeMock: node => node.props.className === "rukh-plugin-management" ? management
          : node.props.className === "cw-connection" ? {
            focus() { focused.push(node.props["aria-label"]); },
            scrollIntoView() { scrolled.push(node.props["aria-label"]); },
          } : null,
      });
    });
    await act(async () => { plugin(tree.root, "LinkedIn").props.onClick(); });
    assert.equal(management.open, true);
    assert.equal(tree.root.findByProps({ "aria-label": "Connection provider" }).props.value, "linkedin");
    assert.equal(tree.root.findByProps({ "aria-label": "Action provider" }).props.value, "google");
    assert.equal(tree.root.findByProps({ "aria-label": "Action type" }).props.value, "email");
    assert.equal(tree.root.findByProps({ value: "Keep this draft" }).type, "input");
    assert.equal(tree.root.findByProps({ value: "Keep this message" }).type, "textarea");
    assert.deepEqual(focused, ["LinkedIn connection"]);
    assert.equal(button(tree.root, "Connect LinkedIn").props.disabled, false);
    assert.equal(plugin(tree.root, "LinkedIn").props["aria-pressed"], true);
    await act(async () => { plugin(tree.root, "Gmail").props.onClick(); });
    await act(async () => { plugin(tree.root, "Gmail").props.onClick(); });
    assert.deepEqual(focused, ["LinkedIn connection", "Gmail connection", "Gmail connection"]);
    assert.deepEqual(scrolled, ["management", "LinkedIn connection", "management", "Gmail connection", "management", "Gmail connection"]);
    assert.deepEqual(writes, [], "opening settings must not start OAuth, prepare or approve an action");
  } finally { if (tree) await act(async () => tree.unmount()); }
});

test("unavailable connection flags keep setup disabled while existing connections remain manageable", async () => {
  const disabledClient = {
    ...client,
    connections: async () => ({ enabled: true, social_publishing_enabled: false, document_sharing_enabled: false, connections: [
      { id: "old", provider: "google", capability: "email", email: "old@example.com", active: false },
      { id: "existing", provider: "linkedin", capability: "social", email: "", active: true },
    ] }),
    actions: async () => ({ actions: [] }),
    actionArtifacts: async () => ({ attachments_enabled: false, document_sharing_enabled: false, artifacts: [] }),
    actionRecipients: async () => ({ enabled: false, recipients: [] }),
  } as unknown as CoworkerClient;
  let tree!: ReactTestRenderer;
  try {
    await act(async () => {
      tree = create(<PluginsWorkspace client={disabledClient}>
        {(onConnectionsChanged, connectionFocus) => <ActionWorkspace client={disabledClient} account="account-one" emailDraft={null} socialDraft={null} onConnectionsChanged={onConnectionsChanged} connectionFocus={connectionFocus} />}
      </PluginsWorkspace>);
    });
    assert.equal(plugin(tree.root, "Gmail").findByType("small").children.join(""), "Not connected");
    assert.equal(plugin(tree.root, "Google Drive").findByType("small").children.join(""), "Unavailable in this workspace");
    assert.equal(plugin(tree.root, "LinkedIn").findByType("small").children.join(""), "Connected");
    await act(async () => { plugin(tree.root, "Microsoft 365").props.onClick(); });
    assert.equal(button(tree.root, "Connect Outlook / Microsoft Mail").props.disabled, true);
    assert.equal(tree.root.findByProps({ "aria-label": "Connection provider" }).props.value, "microsoft");
    await act(async () => { plugin(tree.root, "LinkedIn").props.onClick(); });
    assert.equal(button(tree.root, "Disconnect LinkedIn").props.disabled, false);
    await act(async () => { plugin(tree.root, "Google Drive").props.onClick(); });
    assert.equal(button(tree.root, "Connect Google Drive").props.disabled, true);
  } finally { if (tree) await act(async () => tree.unmount()); }
});

test("Notion and Slack explain their availability and offer Files without opening connection controls", async () => {
  let detailFocusCount = 0;
  const management = { open: false, scrollIntoView() { assert.fail("Unavailable plugins must not expose unrelated connection controls"); } };
  let tree!: ReactTestRenderer;
  try {
    await act(async () => {
      tree = create(view(false), { createNodeMock: node => node.props.className === "rukh-plugin-management" ? management
        : node.props.className === "rukh-plugin-detail" ? { focus() { detailFocusCount += 1; }, scrollIntoView() {} } : null });
    });
    for (const name of ["Notion", "Slack"]) {
      assert.equal(plugin(tree.root, name).findByType("small").children.join(""), "Not available yet");
      await act(async () => { plugin(tree.root, name).props.onClick(); });
      const detail = tree.root.findByProps({ "aria-label": `${name} details` });
      assert.match(detail.findByType("p").children.join(""), /direct .* connection is not available yet/);
      assert.equal(detail.findByType("a").props.href, "/coworker?view=library");
      assert.equal(management.open, false);
    }
    assert.equal(detailFocusCount, 2);
  } finally { if (tree) await act(async () => tree.unmount()); }
});

test("failed connection and GitHub status reads can be retried independently", async () => {
  let connectionReads = 0;
  let githubReads = 0;
  const retryClient = {
    connections: async () => {
      if (++connectionReads === 1) throw new Error("Connection status is temporarily unavailable.");
      return { enabled: true, social_publishing_enabled: false, document_sharing_enabled: true, connections: [] };
    },
    githubStatus: async () => {
      if (++githubReads === 1) throw new Error("GitHub status is temporarily unavailable.");
      return { enabled: false };
    },
  } as unknown as CoworkerClient;
  let tree!: ReactTestRenderer;
  try {
    await act(async () => { tree = create(<PluginsWorkspace client={retryClient}>{() => null}</PluginsWorkspace>); });
    assert.equal(plugin(tree.root, "Gmail").findByType("small").children.join(""), "Status unavailable");
    assert.equal(plugin(tree.root, "GitHub").findByType("small").children.join(""), "Status unavailable");
    await act(async () => { button(tree.root, "Retry connections").props.onClick(); });
    assert.equal(plugin(tree.root, "Gmail").findByType("small").children.join(""), "Not connected");
    assert.equal(plugin(tree.root, "GitHub").findByType("small").children.join(""), "Status unavailable");
    assert.equal(githubReads, 1);
    await act(async () => { button(tree.root, "Retry GitHub status").props.onClick(); });
    assert.equal(plugin(tree.root, "GitHub").findByType("small").children.join(""), "Unavailable in this workspace");
    assert.equal(connectionReads, 2);
    assert.equal(tree.root.findAllByProps({ role: "alert" }).length, 0);
  } finally { if (tree) await act(async () => tree.unmount()); }
});

test("plugin search trims whitespace, finds secondary integrations, and recovers from no results", async () => {
  let tree!: ReactTestRenderer;
  try {
    await act(async () => { tree = create(view(false)); });
    await act(async () => tree.root.findByProps({ "aria-label": "Search plugins" }).props.onChange({ target: { value: "  microsoft  " } }));
    assert.equal(tree.root.findAllByProps({ className: "rukh-project-card" }).length, 1);
    assert.equal(plugin(tree.root, "Microsoft 365").findByType("strong").children.join(""), "Microsoft 365");
    await act(async () => tree.root.findByProps({ "aria-label": "Search plugins" }).props.onChange({ target: { value: "No matching integration" } }));
    assert.equal(tree.root.findAllByProps({ className: "rukh-project-card" }).length, 0);
    assert.ok(tree.root.findByProps({ role: "status" }).findByType("h2").children.includes("No plugins found"));
    await act(async () => button(tree.root, "Clear search").props.onClick());
    assert.equal(tree.root.findAllByProps({ className: "rukh-project-card" }).length, 8);
  } finally { if (tree) await act(async () => tree.unmount()); }
});

test("late status responses from a previous client cannot restore another account's connections", async () => {
  let resolveConnections!: (value: any) => void;
  let resolveGitHub!: (value: { enabled: boolean }) => void;
  const previousClient = {
    connections: () => new Promise(resolve => { resolveConnections = resolve; }),
    githubStatus: () => new Promise(resolve => { resolveGitHub = resolve; }),
  } as unknown as CoworkerClient;
  let tree!: ReactTestRenderer;
  try {
    await act(async () => { tree = create(<PluginsWorkspace client={previousClient}>{() => null}</PluginsWorkspace>); });
    assert.equal(plugin(tree.root, "Gmail").findByType("small").children.join(""), "Checking…");
    await act(async () => { tree.update(<PluginsWorkspace client={client}>{() => null}</PluginsWorkspace>); });
    await act(async () => {
      resolveConnections({ enabled: true, social_publishing_enabled: true, connections: [{ provider: "google", capability: "email", active: true }] });
      resolveGitHub({ enabled: false });
    });
    assert.equal(plugin(tree.root, "Gmail").findByType("small").children.join(""), "Not connected");
    assert.equal(plugin(tree.root, "GitHub").findByType("small").children.join(""), "Available in Fly");
  } finally { if (tree) await act(async () => tree.unmount()); }
});

test("GitHub setup carries only validated project intent into the internal Fly route", () => {
  const project = "00000000-0000-4000-8000-000000000001";
  assert.equal(githubSetupHref(`?view=actions&project=${project}&code=private&returnTo=https://untrusted.example`), `/fly?setup=github&project=${project}#github-repository`);
  assert.equal(githubSetupHref("?project=../../other"), "/fly?setup=github#github-repository");
  assert.equal(githubSetupHref(`?project=${project}&project=${project}`), "/fly?setup=github#github-repository");
  assert.deepEqual(readGitHubSetup(`?setup=github&project=${project}`), { requested: true, projectId: project });
  assert.deepEqual(readGitHubSetup(`?project=${project}`), { requested: false, projectId: "" });
  assert.deepEqual(readGitHubSetup(`?setup=github&setup=other&project=${project}`), { requested: false, projectId: "" });
});
