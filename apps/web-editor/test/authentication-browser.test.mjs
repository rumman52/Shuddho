import assert from "node:assert/strict";
import { before, after, test } from "node:test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import { chromium } from "playwright";

// Exercise the real route, React forms, CSS and Supabase client. Only the
// identity HTTP boundary is replaced; no live account or email is required.
let browser, configured, unavailable, cacheRoot;
const identity = "https://identity.example.test";
const userId = "00000000-0000-4000-8000-000000000001";
const projectId = "00000000-0000-4000-8000-000000000002";
const conversationId = "00000000-0000-4000-8000-000000000003";
const account = {
  id: userId, email: "account@example.test", aud: "authenticated",
  app_metadata: {}, user_metadata: {}, created_at: "2026-12-26T00:00:00Z",
};

async function startServer(authConfigured, issuer = identity) {
  const server = await createServer({
    root: fileURLToPath(new URL("..", import.meta.url)),
    configFile: fileURLToPath(new URL("../vite.config.ts", import.meta.url)),
    cacheDir: join(cacheRoot, issuer !== identity ? "pilot" : authConfigured ? "configured" : "unavailable"),
    server: { host: "127.0.0.1", port: 0, strictPort: false, ...(issuer !== identity ? { hmr: false } : {}) },
    define: {
      "import.meta.env.VITE_COWORKER_ENABLED": '"true"',
      "import.meta.env.VITE_SUPABASE_URL": JSON.stringify(authConfigured ? issuer : ""),
      "import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY": JSON.stringify(authConfigured ? "sb_publishable_auth_browser_test" : ""),
      "import.meta.env.VITE_COWORKER_API_BASE_URL": '"/backend"',
      "import.meta.env.VITE_COWORKER_APP_URL": '"/coworker"',
      "import.meta.env.VITE_API_BASE_URL": '"/backend"',
    },
  });
  await server.listen();
  return { server, base: `http://127.0.0.1:${server.httpServer.address().port}` };
}

before(async () => {
  browser = await chromium.launch({ headless: true,
    ...(process.env.SHUDDHO_TEST_BROWSER ? { executablePath: process.env.SHUDDHO_TEST_BROWSER } : {}),
  });
  cacheRoot = await mkdtemp(join(tmpdir(), "rukh-auth-browser-"));
  configured = await startServer(true);
  unavailable = await startServer(false);
});
after(async () => {
  await browser?.close();
  await configured?.server.close();
  await unavailable?.server.close();
  if (cacheRoot) await rm(cacheRoot, { recursive: true, force: true });
});

async function fixture(viewport = { width: 1440, height: 900 }, pilot, touch = false) {
  const context = await browser.newContext({ viewport, hasTouch: touch, isMobile: touch });
  if (pilot) {
    // Route this origin exclusively to local Vite. Block every other request
    // except the synthetic endpoints registered below.
    await context.route("**/*", route => route.abort());
    await context.route(pilot.origin + "/**", async route => {
      const url = new URL(route.request().url());
      const response = await route.fetch({ url: pilot.local + url.pathname + url.search, maxRedirects: 0 });
      return route.fulfill({ response });
    });
  }
  const state = { owner: account, refreshes: 0, exchanges: [], failure: "", signIns: [], signUps: [], resets: [], resends: [], updates: [], unexpected: [] };
  const session = () => ({
    access_token: "auth-browser-owner-token", refresh_token: "auth-browser-refresh-token", token_type: "bearer",
    expires_in: 3600, expires_at: Math.floor(Date.now() / 1000) + 3600, user: state.owner,
  });
  await context.route((pilot?.issuer ?? identity) + "/auth/v1/**", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const headers = {
      "access-control-allow-origin": request.headers().origin ?? "*",
      "access-control-allow-headers": request.headers()["access-control-request-headers"] ?? "apikey, authorization, content-type, x-client-info, x-supabase-api-version",
      "access-control-allow-methods": "GET, POST, PUT, OPTIONS",
    };
    if (request.method() === "OPTIONS") return route.fulfill({ status: 204, headers });
    const record = { payload: request.postDataJSON(), redirectTo: url.searchParams.get("redirect_to") };
    const json = (value, status = 200) => route.fulfill({ status, headers, contentType: "application/json", body: JSON.stringify(value) });
    if (url.pathname === "/auth/v1/authorize") return route.fulfill({ status: 200, contentType: "text/html", body: "Synthetic authorization" });
    if (url.pathname === "/auth/v1/logout") return json({});
    if (url.searchParams.get("grant_type") === "refresh_token") {
      state.refreshes++;
      return json({ error_code: "refresh_token_not_found", message: "expired fixture" }, 400);
    }
    if (state.failure === "offline") return route.abort("failed");
    if (state.failure) return json({ error_code: state.failure, message: "private-provider error" }, 400);
    if (url.pathname === "/auth/v1/token" && url.searchParams.get("grant_type") === "pkce") {
      state.exchanges.push(record); return json(session());
    }
    if (url.pathname === "/auth/v1/token" && url.searchParams.get("grant_type") === "password") {
      state.signIns.push(record); return json(session());
    }
    if (url.pathname === "/auth/v1/signup") { state.signUps.push(record); return json(account); }
    if (url.pathname === "/auth/v1/recover") { state.resets.push(record); return json({}); }
    if (url.pathname === "/auth/v1/resend") { state.resends.push(record); return json({}); }
    if (url.pathname === "/auth/v1/user") {
      if (request.method() === "PUT") state.updates.push(record);
      return json(state.owner);
    }
    state.unexpected.push(request.method() + " " + url.pathname);
    return json({ message: "Unexpected identity request in auth browser test" }, 400);
  });
  // Isolate identity tests from any API a developer may have running locally.
  await context.route("**/backend/**", route => route.fulfill({ status: 503, json: { error: { code: "workspace_unavailable" } } }));
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  return { page, state, errors, async close() {
    if (pilot) await context.unrouteAll({ behavior: "wait" });
    await context.close();
  } };
}

const authUrl = (path, returnTo) => configured.base + path + (returnTo ? "?" + new URLSearchParams({ returnTo }) : "");

async function fillAccount(page, confirmation = false) {
  await page.getByLabel("Email address", { exact: true }).fill(account.email);
  await page.getByLabel("Password", { exact: true }).fill("A long browser test password");
  if (confirmation) await page.getByLabel("Confirm password", { exact: true }).fill("A long browser test password");
}

async function checkLayout(page, width) {
  const dimensions = await page.evaluate(() => ({ width: window.innerWidth, scroll: document.documentElement.scrollWidth }));
  assert.equal(dimensions.width, width);
  assert.ok(dimensions.scroll <= dimensions.width, "account access must not overflow horizontally");
  const panel = await page.locator(".rukh-login-form-panel").boundingBox();
  const email = await page.getByLabel("Email address", { exact: true }).boundingBox();
  const password = await page.getByLabel("Password", { exact: true }).boundingBox();
  const eye = await page.getByRole("button", { name: "Show password", exact: true }).boundingBox();
  assert.ok(panel && email && password && eye);
  assert.ok(email.width >= 240 && email.x >= 0 && email.x + email.width <= width, "form fields fit their viewport");
  assert.ok(eye.x >= password.x && eye.x + eye.width <= password.x + password.width, "visibility toggle stays inside the password field");
  assert.ok(eye.width >= 44 && eye.height >= 44, "password toggle provides a usable touch target");
  assert.equal(await page.locator(".rukh-login-story").isVisible(), width > 900);
  await page.getByRole("link", { name: "Privacy Policy", exact: true }).scrollIntoViewIfNeeded();
  assert.ok(await page.getByRole("link", { name: "Privacy Policy", exact: true }).isVisible());
}

test("direct login and signup keep usable desktop, tablet and mobile layouts", async () => {
  for (const viewport of [
    { width: 375, height: 812 },
    { width: 390, height: 844 },
    { width: 768, height: 1024 },
    { width: 1024, height: 768 },
    { width: 1366, height: 768 },
    { width: 1440, height: 900 },
  ]) {
    const f = await fixture(viewport);
    try {
      for (const path of ["/login", "/signup"]) {
        await f.page.goto(authUrl(path));
        await f.page.getByRole("heading", { name: path === "/login" ? "Welcome back" : "Create your account", exact: true }).waitFor();
        assert.ok(await f.page.getByRole("button", { name: "Continue with Google", exact: true }).isVisible());
        assert.equal(await f.page.getByLabel("Confirm password", { exact: true }).count(), path === "/signup" ? 1 : 0);
        await checkLayout(f.page, viewport.width);
        await f.page.getByRole("button", { name: "Show password", exact: true }).click();
        assert.equal(await f.page.getByLabel("Password", { exact: true }).getAttribute("type"), "text");
        await f.page.getByRole("button", { name: "Hide password", exact: true }).click();
        assert.equal(await f.page.getByLabel("Password", { exact: true }).getAttribute("type"), "password");
      }
      assert.deepEqual(f.errors, []);
      assert.deepEqual(f.state.unexpected, []);
    } finally { await f.close(); }
  }
});

test("email sign-in retains the selected view, project and conversation through the real client", async () => {
  const f = await fixture();
  try {
    await f.page.goto(authUrl("/login", `/coworker?view=goals&project=${projectId}&conversation=${conversationId}`));
    await fillAccount(f.page);
    await f.page.getByLabel("Password", { exact: true }).press("Enter");
    await f.page.waitForURL(url => url.pathname === "/coworker");
    const result = new URL(f.page.url());
    assert.equal(result.searchParams.get("view"), "goals");
    assert.equal(result.searchParams.get("project"), projectId);
    assert.equal(result.searchParams.get("conversation"), conversationId);
    assert.equal(f.state.signIns.length, 1);
    assert.equal(f.state.signIns[0].payload.email, account.email);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("email sign-in rejects an external return URL", async () => {
  const f = await fixture();
  try {
    await f.page.goto(authUrl("/login", "https://outside.example.test/account"));
    await fillAccount(f.page);
    await f.page.getByRole("button", { name: "Sign in", exact: true }).click();
    await f.page.waitForURL(url => url.pathname === "/coworker");
    assert.equal(new URL(f.page.url()).origin, configured.base);
    assert.equal(new URL(f.page.url()).search, "");
    assert.equal(f.state.signIns.length, 1);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("restored sessions retain the selected conversation deep link across refresh", async () => {
  const f = await fixture();
  try {
    await f.page.goto(authUrl("/login"));
    await fillAccount(f.page);
    await f.page.getByRole("button", { name: "Sign in", exact: true }).click();
    await f.page.waitForURL(url => url.pathname === "/coworker");
    await f.page.goto(configured.base + `/coworker/conversations/${conversationId}?project=${projectId}`);
    await f.page.waitForURL(url => url.pathname === "/coworker" && url.searchParams.get("conversation") === conversationId);
    assert.equal(new URL(f.page.url()).searchParams.get("project"), projectId);
    await f.page.reload();
    await f.page.getByRole("button", { name: "Sign out", exact: true }).waitFor();
    const restored = new URL(f.page.url());
    assert.equal(restored.pathname, "/coworker");
    assert.equal(restored.searchParams.get("conversation"), conversationId);
    assert.equal(restored.searchParams.get("project"), projectId);
    assert.equal(f.state.signIns.length, 1);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("unsupported routes show a recovery page and retain the documented editor fallback", async () => {
  const f = await fixture({ width: 375, height: 812 });
  try {
    for (const path of ["/unknown", "/login/missing", "/coworker/missing"]) {
      await f.page.goto(configured.base + path);
      await f.page.getByRole("heading", { name: "Page not found", exact: true }).waitFor();
      assert.equal(await f.page.getByRole("link", { name: "Writing Assistant", exact: true }).getAttribute("href"), "/writing");
      await f.page.getByRole("link", { name: "Sign in", exact: true }).click();
      await f.page.getByRole("heading", { name: "Welcome back", exact: true }).waitFor();
      await f.page.goBack();
      await f.page.getByRole("heading", { name: "Page not found", exact: true }).waitFor();
    }
    await f.page.goto(configured.base + "/editor");
    await f.page.getByRole("heading", { name: "Think clearly. Move work forward.", exact: true }).waitFor();
    assert.equal(await f.page.getByRole("heading", { name: "Page not found", exact: true }).count(), 0);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("signup validates confirmation and enables email resend only after its cooldown", async () => {
  const f = await fixture({ width: 390, height: 844 });
  try {
    await f.page.clock.install();
    await f.page.goto(authUrl("/signup", "/coworker?view=library"));
    await fillAccount(f.page, true);
    await f.page.getByLabel("Confirm password", { exact: true }).fill("A different browser password");
    await f.page.getByRole("button", { name: "Create account", exact: true }).click();
    await f.page.getByRole("alert").filter({ hasText: "The passwords do not match" }).waitFor();
    assert.equal(f.state.signUps.length, 0);
    await f.page.getByLabel("Confirm password", { exact: true }).fill("A long browser test password");
    await f.page.getByRole("button", { name: "Create account", exact: true }).click();
    await f.page.getByRole("heading", { name: "Check your inbox", exact: true }).waitFor();
    assert.equal(f.state.signUps.length, 1);
    const signupCallback = new URL(f.state.signUps[0].redirectTo);
    assert.equal(signupCallback.origin + signupCallback.pathname, configured.base + "/auth/callback");
    assert.equal(signupCallback.searchParams.get("returnTo"), "/coworker?view=library");
    assert.equal(f.state.signUps[0].payload.code_challenge_method, "s256");
    assert.ok(await f.page.getByRole("button", { name: /Resend email in \d+s/ }).isDisabled());
    assert.equal(await f.page.getByLabel("Password", { exact: true }).count(), 0);
    await f.page.clock.fastForward(60_000);
    await f.page.getByRole("button", { name: "Resend email", exact: true }).click();
    // The click starts an asynchronous PKCE challenge before the HTTP request.
    await f.page.getByRole("button", { name: /Resend email in \d+s/ }).waitFor();
    assert.equal(f.state.resends.length, 1);
    assert.equal(f.state.resends[0].payload.type, "signup");
    assert.equal(f.state.resends[0].payload.email, account.email);
    const resendCallback = new URL(f.state.resends[0].redirectTo);
    assert.equal(resendCallback.origin + resendCallback.pathname, configured.base + "/auth/callback");
    assert.equal(resendCallback.searchParams.get("returnTo"), "/coworker?view=library");
    assert.equal(f.state.resends[0].payload.code_challenge_method, "s256");
    assert.ok(await f.page.getByRole("button", { name: /Resend email in \d+s/ }).isDisabled());
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("forgot-password links return to the recovery screen with the Fly project context", async () => {
  const f = await fixture();
  try {
    await f.page.goto(authUrl("/forgot-password", `/fly?project=${projectId}&setup=github`));
    await f.page.getByRole("heading", { name: "Reset your password", exact: true }).waitFor();
    assert.equal(await f.page.getByLabel("Password", { exact: true }).count(), 0);
    await f.page.getByLabel("Email address", { exact: true }).fill(account.email);
    await f.page.getByRole("button", { name: "Send reset link", exact: true }).click();
    await f.page.getByRole("heading", { name: "Check your inbox", exact: true }).waitFor();
    assert.equal(f.state.resets.length, 1);
    const recovery = new URL(f.state.resets[0].redirectTo);
    assert.equal(recovery.origin, configured.base);
    assert.equal(recovery.pathname, "/reset-password");
    assert.equal(recovery.searchParams.get("returnTo"), `/fly?project=${projectId}&setup=github`);
    assert.ok(await f.page.getByText("If this address has an account, a password reset link is on its way.", { exact: true }).isVisible());
    assert.ok(await f.page.getByRole("button", { name: /Resend email in \d+s/ }).isDisabled());
    await f.page.getByRole("button", { name: "Use a different email", exact: true }).click();
    assert.ok(await f.page.getByRole("button", { name: "Send reset link", exact: true }).isDisabled());
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("a recovery callback unlocks confirmed password saving and keeps its final destination", async () => {
  const f = await fixture({ width: 390, height: 844 });
  try {
    const fragment = new URLSearchParams({ access_token: "auth-browser-owner-token", refresh_token: "auth-browser-refresh-token",
      expires_in: "3600", token_type: "bearer", type: "recovery" });
    await f.page.goto(authUrl("/reset-password", `/fly?project=${projectId}&setup=github`) + "#" + fragment);
    await f.page.getByRole("heading", { name: "Choose a new password", exact: true }).waitFor();
    await f.page.waitForFunction(() => document.querySelector('button[aria-label="Save password"]')?.disabled === false);
    await f.page.getByLabel("New password", { exact: true }).fill("A new browser test password");
    await f.page.getByLabel("Confirm password", { exact: true }).fill("A new browser test password");
    await f.page.getByRole("button", { name: "Save password", exact: true }).click();
    await f.page.getByRole("heading", { name: "Password updated", exact: true }).waitFor();
    assert.equal(f.state.updates.length, 1);
    assert.equal(f.state.updates[0].payload.password, "A new browser test password");
    assert.equal(await f.page.getByLabel("New password", { exact: true }).count(), 0);
    await f.page.getByRole("button", { name: "Continue to Fly", exact: true }).click();
    await f.page.waitForURL(url => url.pathname === "/fly");
    assert.equal(new URL(f.page.url()).searchParams.get("project"), projectId);
    assert.equal(new URL(f.page.url()).searchParams.get("setup"), "github");
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("invalid and missing recovery links never offer a password mutation", async () => {
  const f = await fixture();
  try {
    for (const fragment of ["#error=access_denied&error_code=otp_expired&error_description=untrusted-provider-text", ""]) {
      await f.page.goto(authUrl("/reset-password", "/coworker?view=goals") + fragment);
      await f.page.getByRole("region", { name: "Account link recovery", exact: true }).waitFor();
      assert.equal(await f.page.getByRole("button", { name: "Save password", exact: true }).count(), 0);
      assert.doesNotMatch(await f.page.locator("body").innerText(), /untrusted-provider-text/);
      assert.equal(new URL(f.page.url()).hash, "");
      await f.page.getByRole("button", { name: "Request a new reset link", exact: true }).click();
      await f.page.getByRole("button", { name: "Send reset link", exact: true }).waitFor();
      assert.equal(new URL(f.page.url()).pathname, "/forgot-password");
      assert.equal(new URL(f.page.url()).searchParams.get("returnTo"), "/coworker?view=goals");
    }
    assert.equal(f.state.updates.length, 0);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("missing public auth configuration shows complete disabled login and signup forms", async () => {
  const f = await fixture({ width: 390, height: 844 });
  try {
    for (const path of ["/login", "/signup"]) {
      await f.page.goto(unavailable.base + path);
      await f.page.getByRole("alert").filter({ hasText: "Account access is temporarily unavailable." }).waitFor();
      assert.ok(await f.page.getByLabel("Email address", { exact: true }).isDisabled());
      assert.ok(await f.page.getByRole("button", { name: path === "/login" ? "Sign in" : "Create account", exact: true }).isDisabled());
      assert.ok(await f.page.getByRole("button", { name: "Continue with Google", exact: true }).isDisabled());
      assert.equal(await f.page.getByLabel("Confirm password", { exact: true }).count(), path === "/signup" ? 1 : 0);
      await checkLayout(f.page, 390);
    }
    assert.equal(f.state.signIns.length + f.state.signUps.length + f.state.resets.length, 0);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("account navigation survives reload, back and forward without retaining passwords", async () => {
  const f = await fixture({ width: 390, height: 844 });
  try {
    const { page } = f;
    await page.goto(configured.base + "/fly");
    await page.getByRole("button", { name: "Sign in to open Fly" }).click();
    assert.equal(page.url(), authUrl("/login", "/fly"));
    await fillAccount(page);
    await page.getByRole("button", { name: "Forgot password?" }).click();
    assert.equal(page.url(), authUrl("/forgot-password", "/fly"));
    await page.goBack();
    assert.equal(await page.getByLabel("Password", { exact: true }).inputValue(), "");
    await page.goForward();
    await page.getByRole("heading", { name: "Reset your password" }).waitFor();
    await page.reload();
    await page.getByRole("button", { name: "Send reset link" }).waitFor();
    await page.getByRole("button", { name: "New here? Create an account" }).click();
    await page.goBack();
    await page.getByRole("heading", { name: "Reset your password" }).waitFor();
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("Google PKCE callback is exchanged once by the originating browser before returning to the directory", async () => {
  const f = await fixture();
  try {
    const { page, state } = f;
    await page.goto(authUrl("/login", "/workspaces"));
    const request = page.waitForRequest(request => new URL(request.url()).pathname === "/auth/v1/authorize");
    await page.getByRole("button", { name: "Continue with Google" }).click();
    const authorize = new URL((await request).url());
    assert.equal(authorize.searchParams.get("provider"), "google");
    assert.equal(authorize.searchParams.get("code_challenge_method"), "s256");
    const callback = new URL(authorize.searchParams.get("redirect_to"));
    assert.equal(callback.origin, configured.base);
    assert.equal(callback.pathname, "/auth/callback");
    assert.equal(callback.searchParams.get("returnTo"), "/workspaces");
    callback.searchParams.set("code", "short-lived-test-code");
    await page.goto(callback.href);
    await page.getByRole("heading", { name: "Think clearly. Move work forward." }).waitFor();
    assert.equal(page.url(), configured.base + "/workspaces");
    await page.getByText("Open your conversations and available workspace services.", { exact: true }).waitFor();
    assert.equal(await page.getByRole("link", { name: "Sign in", exact: true }).count(), 0);
    assert.equal(state.exchanges.length, 1);
    assert.equal(state.exchanges[0].payload.auth_code, "short-lived-test-code");
    assert.ok(state.exchanges[0].payload.code_verifier);
    await page.goto(authUrl("/login"));
    await page.waitForURL(configured.base + "/coworker");
    assert.equal(state.signIns.length, 0);
    assert.deepEqual(state.unexpected, []);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("the live pilot keeps exact Google returns, per-tab PKCE and safe workspace navigation", async () => {
  const issuer = "https://bsmbvjenpvcyfjzwtuax.supabase.co";
  const origin = "https://rukhai.vercel.app";
  const local = await startServer(true, issuer);
  const f = await fixture(undefined, { issuer, origin, local: local.base });
  try {
    const { page, state } = f;
    await page.goto(origin + "/coworker?code=unsolicited");
    await page.waitForURL(origin + "/coworker");
    assert.equal(state.exchanges.length, 0);
    await page.goto(origin + "/login?returnTo=%2Fworkspaces");
    const request = page.waitForRequest(issuer + "/auth/v1/authorize**");
    await page.getByRole("button", { name: "Continue with Google" }).click();
    const authorize = new URL((await request).url());
    assert.equal(authorize.searchParams.get("code_challenge_method"), "s256");
    assert.equal(authorize.searchParams.get("provider"), "google");
    assert.equal(authorize.searchParams.get("redirect_to"), origin + "/coworker");
    await page.goto(origin + "/coworker?code=synthetic&returnTo=https://untrusted.example");
    await page.waitForURL(origin + "/workspaces");
    assert.equal(state.exchanges.length, 1);
    assert.ok(state.exchanges[0].payload.code_verifier);
    await page.goto(origin + "/coworker?code=replay");
    await page.waitForURL(origin + "/coworker");
    assert.equal(state.exchanges.length, 1);
    assert.deepEqual(state.unexpected, []);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); await local.server.close(); }
});

test("recovery code needs its own verifier and is removed before password update", async () => {
  const f = await fixture();
  try {
    const { page, state } = f;
    await page.goto(authUrl("/forgot-password", "/writing"));
    await page.getByLabel("Email address").fill(account.email);
    await page.getByRole("button", { name: "Send reset link" }).click();
    await page.getByRole("heading", { name: "Check your inbox" }).waitFor();
    const callback = new URL(state.resets[0].redirectTo);
    assert.equal(state.resets[0].payload.code_challenge_method, "s256");
    callback.searchParams.set("code", "recovery-fixture");
    await page.goto(callback.href);
    await page.getByLabel("New password", { exact: true }).waitFor();
    assert.equal(page.url(), authUrl("/reset-password", "/writing"));
    assert.equal(state.exchanges.length, 1);
    await page.reload();
    await page.getByRole("region", { name: "Account link recovery" }).waitFor();
    assert.equal(await page.getByLabel("New password", { exact: true }).count(), 0);
    assert.equal(state.exchanges.length, 1);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("cancelled OAuth and unusable codes are scrubbed and never show raw provider details", async () => {
  const f = await fixture();
  try {
    const { page } = f;
    for (const query of ["error=access_denied&error_description=private-text", "code=private-code"]) {
      await page.goto(authUrl("/auth/callback", "/fly") + "&" + query);
      await page.getByRole("alert").waitFor();
      assert.equal(page.url(), authUrl("/login", "/fly"));
      assert.doesNotMatch(await page.locator("body").innerText(), /private-text|private-code/);
      assert.ok(await page.getByRole("button", { name: "Continue with Google" }).isEnabled());
    }
    assert.deepEqual(f.state.exchanges, []);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("account failures do not echo server text or disclose an existing registration", async () => {
  const f = await fixture();
  try {
    const { page, state } = f;
    await page.goto(authUrl("/login"));
    for (const [code, message] of [["invalid_credentials", /email or password/i], ["over_request_rate_limit", /try again later/i], ["unknown_error", /try again/i]]) {
      state.failure = code;
      await fillAccount(page);
      await page.getByRole("button", { name: "Sign in", exact: true }).click();
      await page.getByRole("alert").filter({ hasText: message }).waitFor();
      assert.doesNotMatch(await page.locator("body").innerText(), /private-provider/);
      assert.equal(await page.getByLabel("Password", { exact: true }).inputValue(), "");
    }
    state.failure = "user_already_exists";
    await page.goto(authUrl("/signup"));
    await fillAccount(page, true);
    await page.getByRole("button", { name: "Create account" }).click();
    await page.getByRole("heading", { name: "Check your inbox" }).waitFor();
    assert.doesNotMatch(await page.locator("body").innerText(), /private-provider|already registered/);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("logout and account switching propagate across Coworker and Writing tabs", async () => {
  const f = await fixture();
  const { page, state } = f;
  try {
    await page.goto(authUrl("/login"));
    await fillAccount(page);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    const logout = page.getByRole("button", { name: "Sign out", exact: true });
    await logout.waitFor();
    const writing = await page.context().newPage();
    writing.setDefaultTimeout(10000);
    await writing.goto(authUrl("/writing"));
    const firstOwner = writing.getByTitle(account.email, { exact: true });
    await firstOwner.waitFor({ state: "attached" });
    const directory = await page.context().newPage();
    directory.setDefaultTimeout(10000);
    await directory.goto(authUrl("/workspaces"));
    const login = directory.getByRole("link", { name: "Sign in", exact: true });
    await logout.click();
    await login.waitFor();
    assert.equal(await login.getAttribute("href"), "/login");
    await firstOwner.waitFor({ state: "detached" });
    await writing.getByRole("link", { name: "Sign in", exact: true }).waitFor();
    await writing.getByRole("link", { name: "Create account", exact: true }).waitFor();
    await page.goto(authUrl("/login"));
    state.owner = { ...account, id: "00000000-0000-4000-8000-000000000004", email: "second@example.test" };
    await fillAccount(page);
    await page.getByLabel("Email address", { exact: true }).fill(state.owner.email);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await writing.getByTitle(state.owner.email, { exact: true }).waitFor({ state: "attached" });
    await login.waitFor({ state: "detached" });
    assert.equal(await firstOwner.count(), 0);
    assert.doesNotMatch(await writing.locator("body").innerText(), /account@example\.test/);
    assert.deepEqual(state.unexpected, []);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("an expired session and offline identity service leave the form safe to retry", async () => {
  const f = await fixture();
  const { page, state } = f;
  try {
    await page.goto(authUrl("/login"));
    await fillAccount(page);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("button", { name: "Sign out", exact: true }).waitFor();
    await page.evaluate(() => {
      const key = Object.keys(localStorage).find(name => name.endsWith("-auth-token"));
      const prior = JSON.parse(localStorage.getItem(key));
      localStorage.setItem(key, JSON.stringify({ ...prior, expires_at: 1 }));
    });
    await page.goto(authUrl("/login"));
    await page.getByLabel("Email address", { exact: true }).waitFor();
    assert.equal(state.refreshes, 1);
    assert.equal(await page.getByRole("button", { name: "Sign out", exact: true }).count(), 0);
    state.failure = "offline";
    await fillAccount(page);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("alert").filter({ hasText: "Check your connection" }).waitFor();
    assert.equal(await page.getByLabel("Password", { exact: true }).inputValue(), "");
    state.failure = "";
    await fillAccount(page);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("button", { name: "Sign out", exact: true }).waitFor();
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("unexpected credential parameters cannot initialize workspace sessions or remain in the URL", async () => {
  const f = await fixture();
  try {
    const fragment = "#access_token=private-fixture&refresh_token=private-fixture&type=recovery&expires_in=3600&token_type=bearer";
    for (const destination of [authUrl("/workspaces"), authUrl("/writing"), authUrl("/login"), unavailable.base + "/reset-password"]) {
      await f.page.goto(destination + "?token_hash=private-fixture" + fragment);
      await f.page.locator("#root > :first-child").waitFor();
      assert.doesNotMatch(f.page.url(), /private-fixture/);
      assert.equal(await f.page.evaluate(() => Object.keys(localStorage).some(key => key.endsWith("-auth-token"))), false);
    }
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("keyboard focus can reach the login controls with a reduced mobile viewport", async () => {
  const f = await fixture({ width: 375, height: 440 });
  const { page } = f;
  try {
    await page.goto(authUrl("/login"));
    await page.getByLabel("Email address").waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.id), "rukh-login-title");
    for (const selector of [".rukh-login-google", "#rukh-login-email", "#rukh-login-password", ".rukh-login-password-field button", ".rukh-login-submit"]) {
      await page.keyboard.press("Tab");
      const focused = page.locator(selector + ":focus");
      await focused.waitFor();
      const bounds = await focused.boundingBox();
      assert.ok(bounds.y >= 0 && bounds.y + bounds.height <= 440);
    }
    await checkLayout(page, 375);
  } finally { await f.close(); }
});

test("double registration submits once and the signup code returns to Writing in the original browser", async () => {
  const f = await fixture();
  const { page, state } = f;
  try {
    await page.goto(authUrl("/signup", "/writing"));
    await fillAccount(page, true);
    await page.getByLabel("Email address").fill("  Account@EXAMPLE.test  ");
    await page.getByRole("form", { name: "Account access" }).evaluate(form => {
      form.requestSubmit();
      form.requestSubmit();
    });
    await page.getByRole("heading", { name: "Check your inbox" }).waitFor();
    assert.equal(state.signUps.length, 1);
    assert.equal(state.signUps[0].payload.email, account.email);
    const callback = new URL(state.signUps[0].redirectTo);
    callback.searchParams.set("code", "signup-test-code");
    await page.goto(callback.href);
    await page.getByTitle(account.email, { exact: true }).waitFor({ state: "attached" });
    assert.equal(page.url(), authUrl("/writing"));
    assert.equal(state.exchanges.length, 1);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("Chat and Work keep a draft on phone and desktop, including a free account without Work execution", async () => {
  for (const [width, tier] of [[320, "free"], [360, "free"], [390, "paid"], [768, "paid"], [1280, "paid"]]) {
    const touch = width < 500;
    const f = await fixture({ width, height: width === 320 ? 568 : 830 }, undefined, touch);
    try {
      const { page } = f;
      const writes = [];
      const canWork = tier === "paid";
      await page.route("**/backend/api/v1/**", async route => {
        const request = route.request();
        if (request.method() !== "GET") writes.push(request.method());
        const path = new URL(request.url()).pathname;
        const json = path.endsWith("/me") ? {
          account_id: "workspace-test", workspace_name: "Test", preferences: {},
          usage: { tasks_today: 0 }, limits: { daily_tasks: 12, upload_bytes: 1024 },
          free_chat: { models: ["gemini", "openrouter"], daily_limit: 20, daily_remaining: 12, reset_at: "2099-01-01T00:00:00+00:00" },
          access: { enabled: true, status: "known", tier, allowed_reply_modes: canWork ? ["free", "premium"] : ["free"],
            default_reply_mode: "free", can_start_work: canWork },
        } : path.endsWith("/runtime-manifest") ? {
          capabilities: { conversation_replies: true, agent_runtime: true, runtime_v3: true },
          editor_route_support: { conversation_task_briefs: true },
        } : path.endsWith("/workspace-manifest") ? { documents: [], artifacts: [], memory: [],
          revision_sha256: "a".repeat(64), truncated: { documents: false, artifacts: false, memory: false } }
          : path.endsWith("/memory") ? { enabled: false, facts: [] }
          : { items: [], skills: [], documents: [], tasks: [] };
        await route.fulfill({ status: 200, json });
      });
      await page.goto(authUrl("/login", "/coworker"));
      await fillAccount(page);
      await page.getByRole("button", { name: "Sign in", exact: true }).click();
      const draft = page.getByRole("textbox", { name: "New message" });
      await draft.fill("ঢাকায় একটি মিটিং");
      const work = page.getByRole("button", { name: "Work", exact: true });
      const chat = page.getByRole("button", { name: "Chat with Rukh", exact: true });
      const picker = page.getByLabel("Free Chat model", { exact: true });
      await picker.waitFor({ state: "visible", timeout: 10000 });
      assert.deepEqual(await picker.locator("option").evaluateAll(options =>
        options.filter(option => option.disabled).map(option => option.value)), ["groq", "grok"]);
      await picker.selectOption("gemini");
      await page.getByText(/12 of 20/).waitFor();
      for (const control of [work, chat, work, chat]) {
        if (touch) {
          const bounds = await control.boundingBox();
          assert.ok(bounds.width >= 44 && bounds.height >= 44, "mode provides a usable touch target");
          await control.tap();
        } else await control.click();
        assert.equal(await control.getAttribute("aria-pressed"), "true");
        assert.equal(await draft.inputValue(), "ঢাকায় একটি মিটিং");
        const submit = page.getByRole("button", { name: control === work ? "Prepare work" : "Send message", exact: true });
        assert.equal(await submit.isEnabled(), control !== work || canWork);
        if (control === work && !canWork) await page.getByText(/Work requires a paid account/).waitFor();
        const box = await submit.boundingBox();
        assert.ok(box && box.x >= 0 && box.x + box.width <= width, "submit stays in the viewport");
        assert.ok(box.x + box.width >= width * 0.75, "submit stays on the right at " + width);
        if (touch && !canWork && control === chat) {
          const target = await chat.boundingBox();
          assert.ok(Math.abs(box.y - target.y) < 12, "free mode switch and submit fit on one row at " + width);
        }
        assert.ok(await page.locator(".rukh-composer-controls").evaluate(el => el.scrollWidth <= el.clientWidth + 1),
          "mode and submission controls fit their container at " + width);
      }
      if (canWork) assert.equal(await page.getByLabel("Chat reply mode").inputValue(), "free");
      else assert.equal(await page.getByLabel("Chat reply mode").count(), 0, "no redundant one-item menu");
      assert.equal(await picker.inputValue(), "gemini");
      await picker.selectOption("openrouter");
      assert.equal(await picker.inputValue(), "openrouter");
      await page.getByText(/12 of 20/).waitFor();
      assert.deepEqual(writes, []);
      assert.deepEqual(f.errors, []);
    } finally { await f.close(); }
  }
});

test("touch switch still responds when the conversation API fails, and sends nothing", async () => {
  const f = await fixture({ width: 375, height: 640 }, undefined, true);
  try {
    const { page } = f;
    const writes = [];
    await page.route("**/backend/api/v1/**", async route => {
      if (route.request().method() !== "GET") writes.push(route.request().method());
      await route.fulfill({ status: 503, json: { error: { code: "unavailable" } } });
    });
    await page.goto(authUrl("/login", "/coworker"));
    await fillAccount(page);
    await page.getByRole("button", { name: "Sign in", exact: true }).tap();
    await page.getByRole("button", { name: "Retry conversations" }).waitFor();
    for (const name of ["Work", "Chat with Rukh"]) {
      const mode = page.getByRole("button", { name, exact: true });
      assert.ok(await mode.isEnabled(), "switching a local mode does not require the API");
      await mode.tap();
      assert.equal(await mode.getAttribute("aria-pressed"), "true");
      assert.ok(await page.getByRole("button", { name: name === "Work" ? "Prepare work" : "Send message", exact: true }).isDisabled());
    }
    assert.deepEqual(writes, []);
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});

test("slow fonts and a waking workspace do not block drafting or send a message on reconnect", async () => {
  for (const width of [360, 1280]) {
    const f = await fixture({ width, height: 780 }, undefined, width < 500);
    const profile = Promise.withResolvers();
    const history = Promise.withResolvers();
    const fonts = Promise.withResolvers();
    try {
      const { page } = f;
      const requests = [];
      await page.route("https://fonts.googleapis.com/**", async route => {
        await fonts.promise;
        await route.abort();
      });
      await page.route("**/backend/api/v1/**", async route => {
        const path = new URL(route.request().url()).pathname;
        requests.push(route.request().method() + " " + path);
        if (path.endsWith("/me")) {
          await profile.promise;
          return route.fulfill({ json: {
            account_id: "owner", workspace_name: "Test", preferences: {},
            usage: { tasks_today: 0 }, limits: { daily_tasks: 10, upload_bytes: 1024 },
            access: { enabled: true, status: "known", tier: "free", allowed_reply_modes: ["free"],
              default_reply_mode: "free", can_start_work: false },
          } });
        }
        if (path.endsWith("/conversations")) {
          await history.promise;
          return route.fulfill({ json: { items: [{ id: conversationId, title: "Older thread",
            message_sequence: 4, updated_at: account.created_at, created_at: account.created_at }] } });
        }
        return route.fulfill({ status: 503, json: {} });
      });
      await page.goto(authUrl("/login", "/coworker"), { waitUntil: "commit" });
      await fillAccount(page);
      await page.getByRole("button", { name: "Sign in", exact: true }).click();
      const draft = page.getByRole("textbox", { name: "New message" });
      const send = page.getByRole("button", { name: "Send message", exact: true });
      await draft.fill("বাংলায় একটি নতুন খসড়া");
      await draft.press("Enter");
      await page.evaluate(() => window.dispatchEvent(new Event("focus")));
      assert.ok(await send.isDisabled());
      if (width < 500) {
        profile.resolve();
        await page.getByText(/You can keep typing/).waitFor();
      } else {
        history.resolve();
        await page.getByText("Older thread", { exact: true }).waitFor();
      }
      assert.ok(await send.isDisabled());
      profile.resolve();
      history.resolve();
      await page.locator('button[aria-label="Send message"]:enabled').waitFor();
      assert.equal(await draft.inputValue(), "বাংলায় একটি নতুন খসড়া");
      assert.equal(new URL(page.url()).searchParams.has("conversation"), false);
      assert.deepEqual(requests.sort(), ["GET /backend/api/v1/conversations", "GET /backend/api/v1/me"]);
      assert.deepEqual(f.errors, []);
    } finally {
      profile.resolve();
      history.resolve();
      fonts.resolve();
      await f.close();
    }
  }
});

test("a missing entry module leaves a manual recovery path on the same route", async () => {
  const f = await fixture();
  try {
    const { page } = f;
    const url = configured.base + "/coworker?view=projects";
    await page.route("**/src/main.tsx*", route => route.abort());
    await page.goto(url);
    await page.getByText("Opening your workspace…", { exact: true }).waitFor();
    const reload = page.getByRole("link", { name: "Taking too long? Reload the page", includeHidden: true });
    assert.equal(await reload.isVisible(), false);
    await page.evaluate(() => document.getAnimations().forEach(animation => animation.finish()));
    await reload.waitFor({ state: "visible" });
    await page.unroute("**/src/main.tsx*");
    await reload.click();
    await page.getByRole("heading", { name: "Welcome back" }).waitFor();
    assert.equal(new URL(page.url()).searchParams.get("view"), "projects");
    assert.deepEqual(f.errors, []);
  } finally { await f.close(); }
});
