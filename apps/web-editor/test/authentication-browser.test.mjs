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

async function startServer(authConfigured) {
  const server = await createServer({
    root: fileURLToPath(new URL("..", import.meta.url)),
    configFile: fileURLToPath(new URL("../vite.config.ts", import.meta.url)),
    cacheDir: join(cacheRoot, authConfigured ? "configured" : "unavailable"),
    server: { host: "127.0.0.1", port: 0, strictPort: false },
    define: {
      "import.meta.env.VITE_COWORKER_ENABLED": '"true"',
      "import.meta.env.VITE_SUPABASE_URL": JSON.stringify(authConfigured ? identity : ""),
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

async function fixture(viewport = { width: 1440, height: 900 }) {
  const context = await browser.newContext({ viewport });
  const state = { signIns: [], signUps: [], resets: [], resends: [], updates: [], unexpected: [] };
  const session = () => ({
    access_token: "auth-browser-owner-token", refresh_token: "auth-browser-refresh-token", token_type: "bearer",
    expires_in: 3600, expires_at: Math.floor(Date.now() / 1000) + 3600, user: account,
  });
  await context.route(identity + "/auth/v1/**", async route => {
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
    if (url.pathname === "/auth/v1/token" && url.searchParams.get("grant_type") === "password") {
      state.signIns.push(record); return json(session());
    }
    if (url.pathname === "/auth/v1/signup") { state.signUps.push(record); return json(account); }
    if (url.pathname === "/auth/v1/recover") { state.resets.push(record); return json({}); }
    if (url.pathname === "/auth/v1/resend") { state.resends.push(record); return json({}); }
    if (url.pathname === "/auth/v1/user") {
      if (request.method() === "PUT") state.updates.push(record);
      return json(account);
    }
    state.unexpected.push(request.method() + " " + url.pathname);
    return json({ message: "Unexpected identity request in auth browser test" }, 400);
  });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  return { page, state, errors, async close() { await context.close(); } };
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
    assert.equal(f.state.signUps[0].redirectTo, configured.base + "/coworker?view=library");
    assert.ok(await f.page.getByRole("button", { name: /Resend email in \d+s/ }).isDisabled());
    assert.equal(await f.page.getByLabel("Password", { exact: true }).count(), 0);
    await f.page.clock.fastForward(60_000);
    await f.page.getByRole("button", { name: "Resend email", exact: true }).click();
    assert.equal(f.state.resends.length, 1);
    assert.equal(f.state.resends[0].payload.type, "signup");
    assert.equal(f.state.resends[0].payload.email, account.email);
    assert.equal(f.state.resends[0].redirectTo, configured.base + "/coworker?view=library");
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
