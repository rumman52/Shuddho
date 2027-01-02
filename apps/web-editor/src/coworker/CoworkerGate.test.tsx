import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import CoworkerGate from "./CoworkerGate";
import CoworkerWorkspace from "./CoworkerWorkspace";
import { authCallbackError, authDestination, authModeFromPath, authPageUrl, safeAuthReturnTo } from "./authNavigation";

type AuthCallback = (event: string, session: unknown) => void;

function callbackUrl(destination: string) {
  const url = new URL("/auth/callback", "https://rukh.test");
  if (destination !== "/coworker") url.searchParams.set("returnTo", destination);
  return url.href;
}

function authFixture() {
  let listener: AuthCallback | undefined;
  const calls = {
    signIns: 0, oauthProviders: [] as string[], redirectUrls: [] as string[],
    signUps: [] as { email: string; password: string; options: { emailRedirectTo: string } }[],
    resets: [] as { email: string; options: { redirectTo: string } }[],
    resends: [] as { type: string; email: string; options: { emailRedirectTo: string } }[],
    passwords: [] as string[],
  };
  const client = {
    auth: {
      getSession: async (): Promise<{ data: { session: unknown }; error: Error | null }> => ({ data: { session: null }, error: null }),
      onAuthStateChange: (callback: AuthCallback) => {
        listener = callback;
        return { data: { subscription: { unsubscribe() {} } } };
      },
      signInWithPassword: async (): Promise<{ data: { session: unknown }; error: Error | null }> => { calls.signIns++; return { data: { session: null }, error: null }; },
      signInWithOAuth: async ({ provider, options }: { provider: string; options?: { redirectTo?: string } }) => {
        calls.oauthProviders.push(provider);
        if (options?.redirectTo) calls.redirectUrls.push(options.redirectTo);
        return { error: null };
      },
      signUp: async (input: { email: string; password: string; options: { emailRedirectTo: string } }) => { calls.signUps.push(input); return { error: null, data: { session: null } }; },
      resetPasswordForEmail: async (email: string, options: { redirectTo: string }) => { calls.resets.push({ email, options }); return { error: null }; },
      resend: async (input: { type: string; email: string; options: { emailRedirectTo: string } }) => { calls.resends.push(input); return { error: null }; },
      updateUser: async ({ password }: { password: string }): Promise<{ error: Error | null }> => { calls.passwords.push(password); return { error: null }; },
      signOut: async () => ({ error: null }),
    },
  };
  return { client, calls, emit: (session: unknown, event = "SIGNED_IN") => listener?.(event, session) };
}

const TestableGate = CoworkerGate as unknown as React.ComponentType<{ authClientFactory?: () => unknown }>;

async function withGate(factory: (() => unknown) | undefined, run: (tree: ReactTestRenderer, auth: ReturnType<typeof authFixture> | null) => Promise<void>, pathname?: string, search = "", options: { hash?: string; configure?: (auth: ReturnType<typeof authFixture>) => void } = {}) {
  const previousWindow = globalThis.window;
  const sessionValues = new Map<string, string>();
  const localValues = new Map<string, string>();
  const location = {
    origin: "https://rukh.test", pathname: pathname ?? "/", search, hash: options.hash ?? "",
    assign: (url: string) => navigate(url), replace: (url: string) => navigate(url),
  };
  function navigate(url: string | URL) {
    const next = new URL(String(url), location.origin);
    location.pathname = next.pathname; location.search = next.search; location.hash = next.hash;
  }
  globalThis.window = {
    location,
    history: {
      pushState: (_state: unknown, _title: string, url?: string | URL | null) => {
        if (url) navigate(url);
      },
      replaceState: (_state: unknown, _title: string, url?: string | URL | null) => {
        if (!url) return;
        navigate(url);
      },
    },
    sessionStorage: {
      getItem: (key: string) => sessionValues.get(key) ?? null,
      setItem: (key: string, value: string) => { sessionValues.set(key, value); },
      removeItem: (key: string) => { sessionValues.delete(key); },
    },
    localStorage: {
      getItem: (key: string) => localValues.get(key) ?? null,
      setItem: (key: string, value: string) => { localValues.set(key, value); },
      removeItem: (key: string) => { localValues.delete(key); },
    },
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
  } as unknown as Window & typeof globalThis;
  const auth = factory ? authFixture() : null;
  if (auth) options.configure?.(auth);
  let tree: ReactTestRenderer | undefined;
  try {
    await act(async () => {
      tree = create(React.createElement(TestableGate, factory ? { authClientFactory: () => auth!.client } : {}));
    });
    await act(async () => { await Promise.resolve(); });
    await run(tree!, auth);
  } finally {
    if (tree) await act(async () => tree!.unmount());
    globalThis.window = previousWindow;
  }
}

test("unauthenticated Coworker entry shows a message composer before account access", async () => {
  await withGate(undefined, async tree => {
    assert.ok(tree.root.findByProps({ id: "rukh-first-message" }));
    assert.ok(tree.root.findByProps({ "aria-label": "Start a conversation" }));
    assert.ok(tree.root.findByProps({ "aria-label": "Start with a research brief" }));
  });
});

test("missing public auth configuration blocks send without clearing the draft", async () => {
  await withGate(undefined, async tree => {
    const input = tree.root.findByProps({ id: "rukh-first-message" });
    await act(async () => input.props.onChange({ target: { value: "My first Rukh message" } }));
    await act(async () => tree.root.findByProps({ "aria-label": "Start a conversation" }).props.onSubmit({ preventDefault() {} }));
    assert.equal(tree.root.findByProps({ id: "rukh-first-message" }).props.value, "My first Rukh message");
    assert.match(tree.root.findByProps({ role: "alert" }).children.join(""), /not configured/i);
  });
});

test("unsent Coworker drafts are preserved in the current tab session for OAuth returns", async () => {
  await withGate(undefined, async tree => {
    const input = tree.root.findByProps({ id: "rukh-first-message" });
    await act(async () => input.props.onChange({ target: { value: "Preserve this across Google sign-in" } }));
    assert.equal(globalThis.window.sessionStorage.getItem("rukh-coworker-entry-draft:v1"), "Preserve this across Google sign-in");
  });
});

test("configured auth opens the Figma split-screen sign-in and returning preserves the typed message", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    const input = tree.root.findByProps({ id: "rukh-first-message" });
    await act(async () => input.props.onChange({ target: { value: "Keep this draft through sign-in" } }));
    await act(async () => tree.root.findByProps({ "aria-label": "Start a conversation" }).props.onSubmit({ preventDefault() {} }));
    assert.ok(tree.root.findByProps({ className: "rukh-login-page" }));
    assert.ok(tree.root.findByProps({ id: "rukh-login-title" }));
    assert.ok(tree.root.findByProps({ "aria-label": "Account access" }));
    assert.equal(tree.root.findByProps({ id: "rukh-login-email" }).props.value, "");
    await act(async () => tree.root.findByProps({ className: "rukh-login-back" }).props.onClick());
    assert.equal(tree.root.findByProps({ id: "rukh-first-message" }).props.value, "Keep this draft through sign-in");
    assert.equal(auth!.calls.signIns, 0);
  });
});

test("Google sign-in uses the configured Supabase OAuth provider", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    const input = tree.root.findByProps({ id: "rukh-first-message" });
    await act(async () => input.props.onChange({ target: { value: "Open my workspace" } }));
    await act(async () => tree.root.findByProps({ "aria-label": "Start a conversation" }).props.onSubmit({ preventDefault() {} }));
    await act(async () => tree.root.findByProps({ className: "rukh-login-google" }).props.onClick());
    assert.deepEqual(auth!.calls.oauthProviders, ["google"]);
    assert.deepEqual(auth!.calls.redirectUrls, [callbackUrl("/coworker")]);
    assert.equal(tree.root.findByProps({ id: "rukh-login-email" }).props.value, "");
  });
});

test("Fly sign-in returns OAuth callbacks to the Fly workspace", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    await act(async () => tree.root.findByProps({ className: "rukh-fly-entry-primary" }).props.onClick());
    await act(async () => tree.root.findByProps({ className: "rukh-login-google" }).props.onClick());
    assert.deepEqual(auth!.calls.oauthProviders, ["google"]);
    assert.deepEqual(auth!.calls.redirectUrls, [callbackUrl("/fly")]);
  }, "/fly");
});



test("signed-out Projects entry opens sign-in and preserves the Projects destination through OAuth", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    const projects = tree.root.findAllByProps({ className: "rukh-design-nav-link" }).find(item => item.children.includes("Projects"));
    assert.ok(projects, "Projects must remain available in signed-out navigation");
    assert.equal(projects!.props.disabled, false);
    await act(async () => projects!.props.onClick());
    assert.ok(tree.root.findByProps({ className: "rukh-login-page" }));
    assert.equal(window.location.pathname, "/login");
    assert.equal(new URLSearchParams(window.location.search).get("returnTo"), "/coworker?view=projects");
    await act(async () => tree.root.findByProps({ className: "rukh-login-google" }).props.onClick());
    assert.deepEqual(auth!.calls.redirectUrls, [callbackUrl("/coworker?view=projects")]);
  });
});

test("direct Projects deep links open Projects sign-in and preserve the destination through OAuth", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    assert.ok(tree.root.findByProps({ className: "rukh-login-page" }));
    assert.match(tree.root.findByProps({ id: "rukh-login-description" }).children.join(""), /Projects/);
    assert.equal(tree.root.findAllByProps({ id: "rukh-first-message" }).length, 0);
    await act(async () => tree.root.findByProps({ className: "rukh-login-google" }).props.onClick());
    assert.deepEqual(auth!.calls.redirectUrls, [callbackUrl("/coworker?view=projects")]);
  }, "/coworker", "?view=projects");
});

test("Projects deep links without auth configuration show a Projects access screen, not Coworker", async () => {
  await withGate(undefined, async tree => {
    assert.ok(tree.root.findByProps({ "aria-label": "Rukh AI Projects" }));
    assert.ok(tree.root.findByProps({ id: "rukh-project-entry-title" }));
    assert.equal(tree.root.findAllByProps({ id: "rukh-first-message" }).length, 0);
    await act(async () => tree.root.findByProps({ className: "rukh-project-entry-primary" }).props.onClick());
    assert.match(tree.root.findByProps({ role: "alert" }).children.join(""), /projects remain private/i);
  }, "/coworker", "?view=projects");
});

test("Back from Projects sign-in returns to the Projects entry without losing the deep link", async () => {
  await withGate(() => ({}), async tree => {
    assert.ok(tree.root.findByProps({ className: "rukh-login-page" }));
    await act(async () => tree.root.findByProps({ className: "rukh-login-back" }).props.onClick());
    assert.ok(tree.root.findByProps({ "aria-label": "Rukh AI Projects" }));
    assert.ok(tree.root.findByProps({ id: "rukh-project-entry-title" }));
    assert.equal(window.location.pathname, "/coworker");
    assert.equal(window.location.search, "?view=projects");
  }, "/coworker", "?view=projects");
});

test("prompt starters populate the first-message composer without sending", async () => {
  await withGate(undefined, async tree => {
    await act(async () => tree.root.findByProps({ "aria-label": "Start with a research brief" }).props.onClick());
    assert.match(tree.root.findByProps({ id: "rukh-first-message" }).props.value, /Research this topic/);
  });
});


test("signed-out Coworker uses the approved workspace navigation and New chat clears only its draft", async () => {
  await withGate(undefined, async tree => {
    assert.ok(tree.root.findByProps({ "aria-label": "Primary workspace navigation" }));
    assert.ok(tree.root.findByProps({ className: "rukh-welcome" }));
    assert.equal(tree.root.findByProps({ href: "/fly", className: "rukh-design-nav-link" }).children.length > 0, true);
    assert.equal(tree.root.findByProps({ href: "/writing", className: "rukh-design-nav-link" }).children.length > 0, true);
    assert.equal(tree.root.findAllByProps({ href: "/editor" }).length, 0);
    await act(async () => tree.root.findByProps({ id: "rukh-first-message" }).props.onChange({ target: { value: "Unsent draft" } }));
    await act(async () => tree.root.findByProps({ "aria-label": "New chat" }).props.onClick());
    assert.equal(tree.root.findByProps({ id: "rukh-first-message" }).props.value, "");
  });
});

test("private signed-in drafts do not return to the public entry or another session", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    await act(async () => tree.root.findByProps({ id: "rukh-first-message" }).props.onChange({ target: { value: "Before sign-in" } }));
    await act(async () => tree.root.findByProps({ "aria-label": "Sign in" }).props.onClick());
    await fill(tree, "rukh-login-email", "first@example.test");
    await act(async () => auth!.emit({ user: { id: "first", email: "first@example.test" } }));
    const draft = tree.root.findByProps({ id: "cw-conversation-message" });
    assert.equal(draft.props.value, "Before sign-in");
    await act(async () => draft.props.onChange({ target: { value: "Private document question" } }));
    assert.equal(window.sessionStorage.getItem("rukh-coworker-entry-draft:v1"), null);
    await act(async () => auth!.emit({ user: { id: "second" } }));
    assert.equal(tree.root.findByProps({ id: "cw-conversation-message" }).props.value, "");
    await act(async () => auth!.emit(null));
    assert.equal(tree.root.findByProps({ id: "rukh-first-message" }).props.value, "");
    await act(async () => tree.root.findByProps({ "aria-label": "Sign in" }).props.onClick());
    assert.equal(tree.root.findByProps({ id: "rukh-login-email" }).props.value, "");
  });
});

function buttonWithText(tree: ReactTestRenderer, text: string) {
  const button = tree.root.findAllByType("button").find(item => item.children.filter(child => typeof child === "string").join("") === text);
  assert.ok(button, `Expected button: ${text}`);
  return button;
}
async function fill(tree: ReactTestRenderer, id: string, value: string) {
  await act(async () => tree.root.findByProps({ id }).props.onChange({ target: { value } }));
}
async function submitAccount(tree: ReactTestRenderer) {
  await act(async () => tree.root.findByProps({ "aria-label": "Account access" }).props.onSubmit({ preventDefault() {} }));
}

test("auth destinations only retain same-origin app paths and known resource context", () => {
  const origin = "https://rukh.test";
  const accepted = [
    ["/coworker?view=library&project=project-1&conversation=conversation-1&next=https://evil.test", "/coworker?view=library&conversation=conversation-1&project=project-1"],
    ["https://rukh.test/coworker/conversations/conversation-1?project=project-1#access_token=discard", "/coworker?conversation=conversation-1&project=project-1"],
    ["/fly?setup=github&project=project-1", "/fly?project=project-1&setup=github"],
    ["/coworker?view=plugins&setup=github", "/coworker?view=actions"],
    ["/coworker?view=unknown&project=bad%2Freference", "/coworker"],
    ["/writing", "/writing"],
    ["/workspaces", "/workspaces"],
  ];
  for (const [input, expected] of accepted) assert.equal(safeAuthReturnTo(input, origin), expected);
  for (const input of ["https://evil.test/fly", "//evil.test/fly", "javascript:alert(1)", "/\\evil.test/fly", "/login", "/api/delete", "/%2f%2fevil.test", "https://owner@rukh.test/fly", "/fly\n", "/coworker?project=" + "x".repeat(2050)]) {
    assert.equal(safeAuthReturnTo(input, origin), "/coworker", input);
  }
  assert.equal(authDestination("/login", "?returnTo=%2Ffly%3Fsetup%3Dgithub", origin), "/fly?setup=github");
  assert.equal(authPageUrl("recovery", "https://evil.test"), "/reset-password");
  assert.equal(authModeFromPath("/signup/"), "signup");
  assert.equal(authModeFromPath("/forgot-password"), "reset");
  assert.equal(authModeFromPath("/reset-password"), "recovery");
  assert.equal(authModeFromPath("/verify-email"), "confirm");
});

test("account callback errors use fixed copy and leave workspace connector callbacks alone", () => {
  assert.match(authCallbackError("/reset-password", "", "#error=access_denied&error_code=otp_expired&error_description=private-unsafe-text") ?? "", /invalid or has expired/);
  assert.doesNotMatch(authCallbackError("/auth/callback", "?error=bad&error_description=private-unsafe-text", "") ?? "", /private-unsafe-text/);
  assert.equal(authCallbackError("/oauth/google/callback", "?error=access_denied", ""), null);
});

test("explicit login and signup routes show complete disabled forms when auth is unavailable", async () => {
  for (const pathname of ["/login", "/signup"]) {
    await withGate(undefined, async tree => {
      assert.equal(tree.root.findByProps({ id: "rukh-login-email" }).props.disabled, true);
      assert.equal(tree.root.findByProps({ className: "rukh-login-google" }).props.disabled, true);
      assert.equal(tree.root.findByProps({ type: "submit" }).props.disabled, true);
      assert.ok(tree.root.findByProps({ className: "rukh-login-unavailable", role: "alert" }));
      assert.equal(tree.root.findAllByProps({ id: "rukh-first-message" }).length, 0);
      assert.equal(tree.root.findAllByProps({ id: "rukh-login-confirmation" }).length, pathname === "/signup" ? 1 : 0);
      assert.ok(tree.root.findByProps({ href: "/terms" }));
      assert.ok(tree.root.findByProps({ href: "/privacy" }));
    }, pathname);
  }
});

test("public Sign up opens registration directly without losing the conversation draft", async () => {
  await withGate(() => ({}), async tree => {
    await fill(tree, "rukh-first-message", "Keep my first idea");
    await act(async () => buttonWithText(tree, "Sign up").props.onClick());
    assert.equal(window.location.pathname, "/signup");
    assert.equal(tree.root.findByProps({ id: "rukh-login-title" }).children.join(""), "Create your account");
    assert.ok(tree.root.findByProps({ id: "rukh-login-confirmation" }));
    await act(async () => tree.root.findByProps({ className: "rukh-login-back" }).props.onClick());
    assert.equal(tree.root.findByProps({ id: "rukh-first-message" }).props.value, "Keep my first idea");
  });
});

test("Plugins, Files, Goals and Automations retain their selected view through Google sign-in", async () => {
  for (const [label, view] of [["Plugins", "actions"], ["Files", "library"], ["Goals", "goals"], ["Automations", "automations"]]) {
    await withGate(() => ({}), async (tree, auth) => {
      await act(async () => buttonWithText(tree, label).props.onClick());
      await act(async () => tree.root.findByProps({ className: "rukh-login-google" }).props.onClick());
      assert.deepEqual(auth!.calls.redirectUrls, [callbackUrl(`/coworker?view=${view}`)]);
    });
  }
});

test("Google signup retains a conversation, project and Fly GitHub setup destination", async () => {
  for (const [destination, expected] of [["/coworker/conversations/conversation-1?project=project-1", "/coworker?conversation=conversation-1&project=project-1"], ["/fly?project=project-1&setup=github", "/fly?project=project-1&setup=github"]]) {
    await withGate(() => ({}), async (tree, auth) => {
      await act(async () => tree.root.findByProps({ className: "rukh-login-google" }).props.onClick());
      assert.deepEqual(auth!.calls.redirectUrls, [callbackUrl(expected)]);
    }, "/signup", "?" + new URLSearchParams({ returnTo: destination }));
  }
});

test("unsafe login return URLs fall back to Coworker for Google", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    await act(async () => tree.root.findByProps({ className: "rukh-login-google" }).props.onClick());
    assert.deepEqual(auth!.calls.redirectUrls, [callbackUrl("/coworker")]);
  }, "/login", "?returnTo=https%3A%2F%2Fevil.test%2Fsteal");
});

test("signup checks matching passwords and offers a confirmation email with a bounded resend cooldown", async context => {
  context.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1_000_000 });
  await withGate(() => ({}), async (tree, auth) => {
    await fill(tree, "rukh-login-email", "person@example.test");
    await fill(tree, "rukh-login-password", "A long test password");
    await fill(tree, "rukh-login-confirmation", "A different password");
    await submitAccount(tree);
    assert.match(tree.root.findByProps({ role: "alert" }).children.join(""), /do not match/);
    assert.equal(auth!.calls.signUps.length, 0);
    await fill(tree, "rukh-login-confirmation", "A long test password");
    await submitAccount(tree);
    assert.equal(auth!.calls.signUps.length, 1);
    assert.equal(auth!.calls.signUps[0].options.emailRedirectTo, callbackUrl("/coworker?view=library&project=project-1"));
    assert.ok(tree.root.findByProps({ "aria-label": "Email link requested" }));
    assert.equal(tree.root.findAllByProps({ id: "rukh-login-password" }).length, 0);
    const resend = buttonWithText(tree, "Resend email in 60s");
    assert.equal(resend.props.disabled, true);
    await act(async () => resend.props.onClick());
    assert.equal(auth!.calls.resends.length, 0);
    await act(async () => context.mock.timers.tick(60_000));
    assert.equal(buttonWithText(tree, "Resend email").props.disabled, false);
    await act(async () => buttonWithText(tree, "Resend email").props.onClick());
    assert.equal(auth!.calls.resends.length, 1);
    assert.equal(auth!.calls.resends[0].options.emailRedirectTo, callbackUrl("/coworker?view=library&project=project-1"));
    assert.equal(buttonWithText(tree, "Resend email in 60s").props.disabled, true);
    await act(async () => buttonWithText(tree, "Back to sign in").props.onClick());
    assert.equal(tree.root.findByProps({ id: "rukh-login-password" }).props.value, "");
  }, "/signup", "?" + new URLSearchParams({ returnTo: "/coworker?view=library&project=project-1" }));
});

test("forgot password sends a recovery-route link preserving context and prevents resend bypass", async context => {
  context.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 2_000_000 });
  await withGate(() => ({}), async (tree, auth) => {
    assert.equal(tree.root.findAllByProps({ id: "rukh-login-password" }).length, 0);
    await fill(tree, "rukh-login-email", "person@example.test");
    await submitAccount(tree);
    assert.equal(auth!.calls.resets.length, 1);
    const redirect = new URL(auth!.calls.resets[0].options.redirectTo);
    assert.equal(redirect.pathname, "/reset-password");
    assert.equal(redirect.searchParams.get("returnTo"), "/coworker?view=goals&project=project-1");
    assert.match(tree.root.findByProps({ id: "rukh-login-description" }).children.join(""), /If this address has an account/);
    assert.equal(buttonWithText(tree, "Resend email in 60s").props.disabled, true);
    await act(async () => buttonWithText(tree, "Use a different email").props.onClick());
    assert.equal(tree.root.findByProps({ "aria-label": "Send reset link" }).props.disabled, true);
    await submitAccount(tree);
    assert.equal(auth!.calls.resets.length, 1);
    await act(async () => context.mock.timers.tick(60_000));
    await submitAccount(tree);
    assert.equal(auth!.calls.resets.length, 2);
  }, "/forgot-password", "?" + new URLSearchParams({ returnTo: "/coworker?view=goals&project=project-1" }));
});

test("expired recovery links show safe recovery actions and clear untrusted provider URL text", async () => {
  await withGate(() => ({}), async tree => {
    assert.ok(tree.root.findByProps({ "aria-label": "Account link recovery" }));
    assert.equal(tree.root.findAllByProps({ "aria-label": "Save password" }).length, 0);
    assert.match(tree.root.findByProps({ role: "alert" }).children.join(""), /invalid or has expired/);
    assert.doesNotMatch(JSON.stringify(tree.toJSON()), /provider-secret-text/);
    assert.equal(window.location.hash, "");
    await act(async () => buttonWithText(tree, "Request a new reset link").props.onClick());
    assert.equal(window.location.pathname, "/forgot-password");
    assert.equal(new URLSearchParams(window.location.search).get("returnTo"), "/fly?project=project-1");
    assert.ok(tree.root.findByProps({ "aria-label": "Send reset link" }));
  }, "/reset-password", "?" + new URLSearchParams({ returnTo: "/fly?project=project-1" }), { hash: "#error=access_denied&error_code=otp_expired&error_description=provider-secret-text" });
});

test("password recovery requires a recovery event and matching confirmation before saving", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    assert.ok(tree.root.findByProps({ "aria-label": "Account link recovery" }));
    assert.equal(auth!.calls.passwords.length, 0);
    await act(async () => auth!.emit({ user: { id: "recovering-owner", email: "person@example.test" } }, "PASSWORD_RECOVERY"));
    await fill(tree, "rukh-login-password", "New strong test password");
    await fill(tree, "rukh-login-confirmation", "Nonmatching password");
    await submitAccount(tree);
    assert.equal(auth!.calls.passwords.length, 0);
    await fill(tree, "rukh-login-confirmation", "New strong test password");
    await submitAccount(tree);
    assert.deepEqual(auth!.calls.passwords, ["New strong test password"]);
    assert.equal(tree.root.findByProps({ id: "rukh-login-title" }).children.join(""), "Password updated");
    assert.equal(tree.root.findAllByProps({ id: "rukh-login-password" }).length, 0);
    await act(async () => buttonWithText(tree, "Continue to Coworker").props.onClick());
    assert.equal(window.location.pathname, "/coworker");
    assert.equal(window.location.search, "?view=goals");
  }, "/reset-password", "?" + new URLSearchParams({ returnTo: "/coworker?view=goals" }));
});

test("an ordinary existing session cannot authorize a direct password reset route", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    assert.ok(tree.root.findByProps({ "aria-label": "Account link recovery" }));
    assert.equal(tree.root.findAllByProps({ "aria-label": "Save password" }).length, 0);
    assert.equal(auth!.calls.passwords.length, 0);
  }, "/reset-password", "", { configure: auth => {
    auth.client.auth.getSession = async () => ({ data: { session: { user: { id: "existing-owner" } } }, error: null });
  } });
});

test("switching accounts invalidates the recovery form and a late password update", async () => {
  let complete!: (result: { error: Error | null }) => void;
  await withGate(() => ({}), async (tree, auth) => {
    await act(async () => auth!.emit({ user: { id: "first-owner" } }, "PASSWORD_RECOVERY"));
    await fill(tree, "rukh-login-password", "New strong test password");
    await fill(tree, "rukh-login-confirmation", "New strong test password");
    await act(async () => { void tree.root.findByProps({ "aria-label": "Account access" }).props.onSubmit({ preventDefault() {} }); });
    assert.equal(tree.root.findByProps({ "aria-label": "Save password" }).props.disabled, true);
    await act(async () => auth!.emit({ user: { id: "second-owner" } }));
    assert.ok(tree.root.findByProps({ "aria-label": "Account link recovery" }));
    await act(async () => complete({ error: null }));
    assert.equal(tree.root.findAllByProps({ id: "rukh-login-password" }).length, 0);
    assert.notEqual(tree.root.findByProps({ id: "rukh-login-title" }).children.join(""), "Password updated");
  }, "/reset-password", "", { configure: auth => {
    auth.client.auth.updateUser = () => new Promise(resolve => { complete = resolve; });
  } });
});

test("email sign-in returns to the allowlisted destination without waiting for a duplicate auth event", async () => {
  await withGate(() => ({}), async tree => {
    await fill(tree, "rukh-login-email", "person@example.test");
    await fill(tree, "rukh-login-password", "Existing password");
    await submitAccount(tree);
    assert.equal(window.location.pathname, "/coworker");
    assert.equal(window.location.search, "?view=library&project=project-1");
    assert.equal(tree.root.findByType(CoworkerWorkspace).props.email, "person@example.test");
  }, "/login", "?" + new URLSearchParams({ returnTo: "/coworker?view=library&project=project-1" }), { configure: auth => {
    auth.client.auth.signInWithPassword = async () => ({ data: { session: { user: { id: "signed-in-owner", email: "person@example.test" } } }, error: null });
  } });
});

test("a later auth event takes precedence over a stale session restoration", async () => {
  let restore!: (value: { data: { session: unknown }; error: Error | null }) => void;
  const pending = new Promise<{ data: { session: unknown }; error: Error | null }>(resolve => { restore = resolve; });
  await withGate(() => ({}), async (tree, auth) => {
    await act(async () => auth!.emit({ user: { id: "current-owner", email: "current@example.test" } }));
    await act(async () => restore({ data: { session: { user: { id: "old-owner", email: "old@example.test" } } }, error: null }));
    assert.equal(tree.root.findByType(CoworkerWorkspace).props.email, "current@example.test");
  }, "/login", "", { configure: auth => { auth.client.auth.getSession = () => pending; } });
});

test("duplicate submits are fenced and late sign-in failures cannot leak into another session", async () => {
  let complete!: (result: { data: { session: unknown }; error: Error | null }) => void;
  await withGate(() => ({}), async (tree, auth) => {
    await fill(tree, "rukh-login-email", "first@example.test");
    await fill(tree, "rukh-login-password", "Existing password");
    const submit = tree.root.findByProps({ "aria-label": "Account access" }).props.onSubmit;
    await act(async () => { void submit({ preventDefault() {} }); void submit({ preventDefault() {} }); });
    assert.equal(auth!.calls.signIns, 1);
    assert.equal(tree.root.findByProps({ "aria-label": "Sign in", type: "submit" }).props.disabled, true);
    await act(async () => auth!.emit({ user: { id: "second-owner", email: "second@example.test" } }));
    await act(async () => complete({ data: { session: null }, error: new Error("Stale first-account failure") }));
    assert.equal(tree.root.findByType(CoworkerWorkspace).props.email, "second@example.test");
    assert.doesNotMatch(JSON.stringify(tree.toJSON()), /Stale first-account failure/);
  }, "/login", "", { configure: auth => {
    auth.client.auth.signInWithPassword = () => { auth.calls.signIns++; return new Promise(resolve => { complete = resolve; }); };
  } });
});

test("password visibility is controlled inside its field and signin puts recovery before registration", async () => {
  await withGate(() => ({}), async tree => {
    const show = tree.root.findByProps({ "aria-label": "Show password" });
    assert.equal(show.parent?.props.className, "rukh-login-password-field");
    assert.equal(tree.root.findByProps({ id: "rukh-login-password" }).props.type, "password");
    await act(async () => show.props.onClick());
    assert.equal(tree.root.findByProps({ id: "rukh-login-password" }).props.type, "text");
    assert.equal(tree.root.findByProps({ "aria-label": "Hide password" }).props["aria-pressed"], true);
    const links = tree.root.findByProps({ className: "rukh-login-links" }).findAllByType("button");
    assert.equal(links[0].children.join(""), "Forgot password?");
    assert.equal(links[1].children.join(""), "New here? Create an account");
  }, "/login");
});

test("unconfirmed accounts can request another confirmation email directly from the sign-in error", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    await fill(tree, "rukh-login-email", "unconfirmed@example.test");
    await fill(tree, "rukh-login-password", "Existing password");
    await submitAccount(tree);
    assert.ok(tree.root.findByProps({ "aria-label": "Account link recovery" }));
    await act(async () => buttonWithText(tree, "Resend confirmation email").props.onClick());
    assert.equal(window.location.pathname, "/verify-email");
    assert.equal(tree.root.findByProps({ id: "rukh-login-email" }).props.value, "unconfirmed@example.test");
    await submitAccount(tree);
    assert.deepEqual(auth!.calls.resends.map(call => ({ type: call.type, email: call.email })), [{ type: "signup", email: "unconfirmed@example.test" }]);
    assert.ok(tree.root.findByProps({ "aria-label": "Email link requested" }));
  }, "/login", "", { configure: auth => {
    auth.client.auth.signInWithPassword = async () => ({ data: { session: null }, error: Object.assign(new Error("Email not confirmed"), { code: "email_not_confirmed" }) });
  } });
});

test("an expired recovery session cannot keep presenting an enabled password update", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    await act(async () => auth!.emit({ user: { id: "recovering-owner" } }, "PASSWORD_RECOVERY"));
    await fill(tree, "rukh-login-password", "New strong test password");
    await fill(tree, "rukh-login-confirmation", "New strong test password");
    await submitAccount(tree);
    assert.ok(tree.root.findByProps({ "aria-label": "Account link recovery" }));
    assert.equal(tree.root.findAllByProps({ "aria-label": "Save password" }).length, 0);
  }, "/reset-password", "", { configure: auth => {
    auth.client.auth.updateUser = async () => ({ error: Object.assign(new Error("Session expired"), { code: "session_not_found" }) });
  } });
});

test("restored sessions open the requested conversation path through its canonical query route", async () => {
  const conversationId = "00000000-0000-4000-8000-000000000003";
  const projectId = "00000000-0000-4000-8000-000000000004";
  await withGate(() => ({}), async tree => {
    assert.ok(tree.root.findByType(CoworkerWorkspace));
    assert.equal(window.location.pathname, "/coworker");
    assert.equal(new URLSearchParams(window.location.search).get("conversation"), conversationId);
    assert.equal(new URLSearchParams(window.location.search).get("project"), projectId);
  }, "/coworker/conversations/" + conversationId, "?project=" + projectId, { configure: auth => {
    auth.client.auth.getSession = async () => ({ data: { session: { user: { id: "restored-owner" } } }, error: null });
  } });
});

test("a late logout response cannot clear a more recent account session", async () => {
  let complete!: (result: { error: null }) => void;
  await withGate(() => ({}), async (tree, auth) => {
    await act(async () => auth!.emit({ user: { id: "first-owner", email: "first@example.test" } }));
    let pending!: Promise<void>;
    await act(async () => { pending = tree.root.findByType(CoworkerWorkspace).props.signOut(); });
    await act(async () => auth!.emit(null, "SIGNED_OUT"));
    await act(async () => auth!.emit({ user: { id: "second-owner", email: "second@example.test" } }));
    await act(async () => { complete({ error: null }); await pending; });
    assert.equal(tree.root.findByType(CoworkerWorkspace).props.email, "second@example.test");
  }, "/login", "", { configure: auth => {
    auth.client.auth.signOut = () => new Promise(resolve => { complete = resolve; });
  } });
});

test("signing out after workspace navigation keeps the current destination for the next login", async () => {
  await withGate(() => ({}), async (tree, auth) => {
    await act(async () => auth!.emit({ user: { id: "first-owner", email: "first@example.test" } }));
    assert.equal(window.location.pathname, "/fly");
    // This is the same same-document navigation used by the signed-in sidebar.
    window.history.pushState({}, "", "/coworker?view=projects");
    await act(async () => auth!.emit(null, "SIGNED_OUT"));
    assert.match(tree.root.findByProps({ id: "rukh-login-description" }).children.join(""), /Projects/);
    await act(async () => tree.root.findByProps({ className: "rukh-login-google" }).props.onClick());
    assert.deepEqual(auth!.calls.redirectUrls, [callbackUrl("/coworker?view=projects")]);
  }, "/login", "?returnTo=%2Ffly");
});

test("signing in with malformed resource context keeps the workspace available with a safe project error", async () => {
  const returnTo = "/coworker?project=invalid-project&conversation=invalid-conversation";
  await withGate(() => ({}), async (tree, auth) => {
    await act(async () => auth!.emit({ user: { id: "current-owner" } }));
    assert.ok(tree.root.findByType(CoworkerWorkspace));
    const context = tree.root.findByProps({ "aria-label": "Project context" });
    assert.equal(context.props["aria-busy"], false);
    assert.equal(context.findByType("strong").children.join(""), "Project unavailable");
    assert.equal(context.findByProps({ role: "alert" }).children.join(""), "This workspace item is invalid.");
    assert.ok(context.findByProps({ className: "cw-text-button rukh-project-chat-back" }));
  }, "/login", "?" + new URLSearchParams({ returnTo }));
});

test("session restoration permits drafting without starting sign-in or submitting", async () => {
  await withGate(authFixture, async (tree, auth) => {
    const entry = () => tree.root.findByProps({ id: "rukh-first-message" });
    assert.ok(!entry().props.disabled);
    await act(async () => entry().props.onChange({ target: { value: "নতুন বার্তা" } }));
    assert.equal(tree.root.findByProps({ "aria-label": "Continue to sign in" }).props.disabled, true);
    await act(async () => tree.root.findByProps({ "aria-label": "Start a conversation" }).props.onSubmit({ preventDefault() {} }));
    assert.equal(auth!.calls.signIns, 0);
    await act(async () => auth!.emit(null, "INITIAL_SESSION"));
    assert.equal(entry().props.value, "নতুন বার্তা");
    assert.equal(tree.root.findByProps({ "aria-label": "Continue to sign in" }).props.disabled, false);
  }, "/", "", { configure: auth => { auth.client.auth.getSession = () => new Promise(() => {}); } });
});
