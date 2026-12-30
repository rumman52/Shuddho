import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import CoworkerWorkspace from "./CoworkerWorkspace";
import type { CoworkerClient } from "./client";

const profile = {
  account_only: true, workspace_name: "My workspace",
  access: { enabled: true, can_start_work: false, allowed_reply_modes: [] },
};

test("account view requests only the profile, denies mixed deployments and permits sign out", async () => {
  let calls = 0, signedOut = false;
  const client = { me: async () => ++calls === 1 ? { ...profile, account_only: false } : profile } as unknown as CoworkerClient;
  let page!: ReactTestRenderer;
  await act(async () => {
    page = create(<CoworkerWorkspace client={client} email="example@example.test" signOut={async () => { signedOut = true; }} />);
  });
  const button = (label: string) => page.root.find(node => node.type === "button" && node.children[0] === label);
  try {
    assert.ok(page.root.findByProps({ role: "alert" }));
    assert.doesNotMatch(JSON.stringify(page.toJSON()), /My workspace/);
    await act(async () => { button("Try again").props.onClick(); });
    assert.match(JSON.stringify(page.toJSON()), /My workspace/);
    assert.equal(page.root.findAllByType("textarea").length, 0);
    assert.equal(calls, 2);
    await act(async () => { await button("Sign out").props.onClick(); });
    assert.equal(signedOut, true);
  } finally { await act(async () => page.unmount()); }
});

test("a late profile cannot replace another account", async () => {
  let finish!: (value: unknown) => void;
  let firstSignal!: AbortSignal;
  const first = { me: (signal: AbortSignal) => { firstSignal = signal; return new Promise(resolve => { finish = resolve; }); } } as unknown as CoworkerClient;
  const next = { me: async () => profile } as unknown as CoworkerClient;
  const render = (client: CoworkerClient, email: string) => <CoworkerWorkspace client={client} email={email} signOut={async () => {}} />;
  let page!: ReactTestRenderer;
  await act(async () => { page = create(render(first, "first@example.test")); });
  try {
    await act(async () => page.update(render(next, "second@example.test")));
    assert.equal(firstSignal.aborted, true);
    await act(async () => finish({ ...profile, workspace_name: "Other owner" }));
    assert.match(JSON.stringify(page.toJSON()), /second@example.test/);
    assert.doesNotMatch(JSON.stringify(page.toJSON()), /first@example.test|Other owner/);
  } finally { await act(async () => page.unmount()); }
});
