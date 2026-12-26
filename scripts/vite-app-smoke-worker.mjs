// Owned child of vite-app-smoke.mjs; run through that watchdog entrypoint.
// No installation, build, authentication, deployment, or provider calls are performed.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { createServer as createHttpServer } from "node:http";
import { readFile, mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const args = process.argv.slice(2);
function argument(name) {
  const index = args.indexOf(name);
  assert(index >= 0 && args[index + 1] && !args[index + 1].startsWith("--"), `${name} is required`);
  return args[index + 1];
}
const repository = resolve(argument("--repo"));
const expectedRevision = argument("--expected-revision");
assert(/^(?:[a-f0-9]{40}|unknown)$/.test(expectedRevision), "Supply the full build revision, or explicitly acknowledge unknown for a local baseline");
assert.equal(args.length, 4, "Only --repo and --expected-revision are accepted");
const requireFromRepo = createRequire(join(repository, "package.json"));
const vitePackagePath = requireFromRepo.resolve("vite/package.json");
const vitePackage = JSON.parse(await readFile(vitePackagePath, "utf8"));
const importExport = vitePackage.exports["."].import;
const viteEntry = typeof importExport === "string" ? importExport : importExport.default;
const { createServer, preview } = await import(pathToFileURL(resolve(dirname(vitePackagePath), viteEntry)).href);
const { chromium } = requireFromRepo("playwright");

const scratch = await mkdtemp(join(tmpdir(), "shuddho-vite-smoke-"));
const resources = new Set();
const interrupted = new AbortController();
const receipt = { vite: vitePackage.version, expectedRevision, releaseIdentityVerified: false, cases: [], externalProxyRequestsDenied: 0 };
let cleanupPromise;
async function bounded(promise, milliseconds, label) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(`${label} exceeded ${milliseconds} ms`)), milliseconds); }),
    ]);
  } finally { clearTimeout(timer); }
}
async function startOwned(create, label) {
  const pending = create();
  try { return await bounded(pending, 20000, label); }
  catch (error) {
    // A late-created server still belongs to us and must be closed.
    void pending.then(value => bounded(value.close(), 5000, `Late ${label} cleanup`)).catch(() => {});
    throw error;
  }
}
function own(close) { const entry = { close }; resources.add(entry); return entry; }
async function release(entry) { if (resources.delete(entry)) await bounded(entry.close(), 5000, "Owned-resource cleanup"); }
async function cleanup() {
  if (cleanupPromise) return cleanupPromise;
  cleanupPromise = (async () => {
    const failures = [];
    while (resources.size) {
      for (const entry of [...resources].reverse()) {
        try { await release(entry); } catch (error) { failures.push(error); }
      }
    }
    await rm(scratch, { recursive: true, force: true });
    if (failures.length) throw new AggregateError(failures, "Owned-resource cleanup failed");
  })();
  try { return await cleanupPromise; } finally { cleanupPromise = undefined; }
}
const onSignal = signal => {
  // Vite also registers a SIGTERM callback that may call process.exit().
  // Record failure synchronously, before any asynchronous cleanup.
  process.exitCode = signal === "SIGINT" ? 130 : 143;
  interrupted.abort(new Error(`Interrupted by ${signal}`));
  void cleanup()
    .catch(error => { console.error(error.message); process.exitCode = 1; })
    // Playwright's registered exit handler also terminates its own separately
    // grouped browser process, including a browser still starting up.
    .finally(() => process.exit(process.exitCode || 1));
};
const onInterrupt = () => onSignal("SIGINT");
const onTerminate = () => onSignal("SIGTERM");
process.once("SIGINT", onInterrupt);
process.once("SIGTERM", onTerminate);

async function httpServer(handler) {
  const server = createHttpServer(handler);
  const sockets = new Set();
  server.on("connection", socket => {
    sockets.add(socket);
    socket.once("close", () => sockets.delete(socket));
  });
  const entry = own(async () => {
    for (const socket of sockets) socket.destroy();
    server.closeAllConnections();
    await new Promise((accept, reject) => server.close(error => error ? reject(error) : accept()));
  });
  await bounded(new Promise((accept, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => { server.removeListener("error", reject); accept(); });
  }), 5000, "Owned HTTP startup");
  return { server, entry, origin: `http://127.0.0.1:${server.address().port}` };
}

const apps = [
  { directory: "web-editor", routes: ["/workspaces", "/coworker", "/writing"], kinds: ["home", "coworker", "writing"] },
  { directory: "coworker", routes: ["/", "/coworker"], kinds: ["coworker", "coworker"] },
  { directory: "editor", routes: ["/", "/writing"], kinds: ["writing", "writing"] },
];
const bilingualDraft = "A local draft. বাংলা খসড়া।";
const sha256 = bytes => createHash("sha256").update(bytes).digest("hex");

async function visibleSurface(page, kind, writingDraftExists = false) {
  if (kind === "home") {
    await page.getByRole("heading", { name: "Think clearly. Move work forward.", exact: true }).waitFor();
    await page.getByRole("link", { name: "Open Writing Assistant", exact: true }).waitFor();
  } else if (kind === "coworker") {
    const composer = page.getByRole("textbox", { name: "Message Rukh AI", exact: true });
    await composer.fill(bilingualDraft);
    assert.equal(await composer.inputValue(), bilingualDraft);
    await page.waitForFunction(() => document.querySelector('[aria-label="Continue to sign in"]')?.disabled === false);
    // Keep the draft local: never activate the sign-in/send button.
  } else {
    await page.getByRole("heading", { name: "Documents", exact: true }).waitFor();
    if (writingDraftExists) await page.getByRole("button", { name: "Continue editing", exact: true }).click();
    else await page.getByRole("button", { name: "New document", exact: true }).first().click();
    const editor = page.getByRole("textbox", { name: "Bangla editor", exact: true });
    await editor.waitFor({ state: "visible" });
    if (!writingDraftExists) await editor.fill(bilingualDraft);
    assert.equal(await editor.inputValue(), bilingualDraft, writingDraftExists
      ? "Restored Writing draft must match the saved bilingual text" : "Fresh Writing input must match the bilingual text");
    await page.getByText("Saved in this tab", { exact: true }).waitFor();
    assert.match(await editor.getAttribute("placeholder"), /বাংলা/);
    await page.waitForFunction(() => document.querySelector('[aria-label="Word count"]')?.textContent?.trim() === "5 words");
  }
  await page.waitForFunction(() => document.styleSheets.length > 0 && document.documentElement.dataset.rukhTheme);
  assert.equal(await page.locator("vite-error-overlay").count(), 0);
}

try {
  for (const app of apps) {
    const appRequire = createRequire(join(repository, "apps", app.directory, "package.json"));
    assert.equal(appRequire.resolve("vite/package.json"), vitePackagePath,
      `The smoke must use the Vite package resolved by ${app.directory}`);
  }
  const manifestBytes = await readFile(join(repository, "apps/web-editor/dist/shuddho-rollout-manifest.json"));
  const manifest = JSON.parse(manifestBytes);
  assert.equal(manifest.schema_version, 1);
  assert.equal(manifest.app, "shuddho-web-editor");
  assert.equal(manifest.source_revision, expectedRevision);
  assert.equal(manifest.coworker_enabled, true, "This probe qualifies the enabled local Coworker/Writing routes");
  assert.equal(manifest.microsoft_actions_enabled, false);
  receipt.manifestSha256 = sha256(manifestBytes);
  receipt.releaseIdentityVerified = false; // This smoke never qualifies a frozen hosted candidate.

  const received = [];
  const backend = await httpServer((request, response) => {
    const url = new URL(request.url, "http://fixture.invalid");
    if (request.method !== "GET" || url.pathname !== "/__vite_probe") {
      response.writeHead(405, { "content-type": "application/json" });
      response.end(JSON.stringify({ error: "This fixture permits only the probe GET" }));
      return;
    }
    if (request.headers.authorization !== undefined) {
      response.writeHead(403, { "content-type": "application/json" });
      response.end(JSON.stringify({ error: "Anonymous probe must not send credentials" }));
      return;
    }
    received.push({ path: url.pathname, token: url.searchParams.get("token"), text: url.searchParams.get("text") });
    response.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
    response.end(JSON.stringify(received.at(-1)));
  });
  // Chromium sends non-loopback traffic to this owned sink; it never forwards.
  // Browser routing below additionally restricts all requests to the current app.
  const sink = await httpServer((_request, response) => {
    receipt.externalProxyRequestsDenied++;
    response.writeHead(403); response.end("External network is disabled for this smoke");
  });
  sink.server.on("connect", (_request, socket) => {
    receipt.externalProxyRequestsDenied++;
    socket.end("HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n");
  });
  interrupted.signal.throwIfAborted();
  const browser = await chromium.launch({
    headless: true, timeout: 20000,
    handleSIGINT: false, handleSIGTERM: false, handleSIGHUP: false,
    proxy: { server: sink.origin, bypass: "127.0.0.1" },
    ...(process.env.SHUDDHO_TEST_BROWSER ? { executablePath: process.env.SHUDDHO_TEST_BROWSER } : {}),
  });
  own(() => browser.close());

  for (const mode of ["dev", "preview"]) for (const app of apps) {
    interrupted.signal.throwIfAborted();
    const root = join(repository, "apps", app.directory);
    const options = {
      root, configFile: join(root, "vite.config.ts"), envFile: false,
      cacheDir: join(scratch, app.directory), logLevel: "warn",
      server: {
        host: "127.0.0.1", port: 0, strictPort: true, open: false,
        // Inline config merges only this target into the actual /backend rule.
        proxy: { "/backend": { target: backend.origin } },
      },
      preview: { host: "127.0.0.1", port: 0, strictPort: true, open: false },
      define: {
        "import.meta.env.VITE_COWORKER_ENABLED": '"true"',
        "import.meta.env.VITE_SUPABASE_URL": '""',
        "import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY": '""',
        "import.meta.env.VITE_API_BASE_URL": '"/backend"',
        "import.meta.env.VITE_COWORKER_API_BASE_URL": '"/backend"',
      },
    };
    const server = await startOwned(() => mode === "dev" ? createServer(options) : preview(options), `${app.directory} ${mode} startup`);
    const serverEntry = own(() => server.close());
    try {
      if (mode === "dev") await bounded(server.listen(), 20000, `${app.directory} listen`);
      const proxy = mode === "dev" ? server.config.server.proxy : server.config.preview.proxy;
      assert.equal(typeof proxy?.["/backend"]?.rewrite, "function", "The actual config rewrite must survive target substitution");
      assert.equal(proxy["/backend"].changeOrigin, true);
      assert.equal(server.config.server.fs.strict, true);
      assert.notEqual(server.config.server.allowedHosts, true);
      assert.notEqual(server.config.server.cors, true);
      assert.notEqual(server.config.preview.allowedHosts, true);
      assert.notEqual(server.config.preview.cors, true);
      const base = `http://127.0.0.1:${server.httpServer.address().port}`;
      const context = await browser.newContext({ viewport: { width: 1365, height: 960 }, serviceWorkers: "block" });
      const contextEntry = own(() => context.close());
      const evidence = { app: app.directory, mode, routes: [], blockedExternal: new Set(), blockedMethods: 0, assets: new Set(), pageErrors: [], assetErrors: [] };
      try {
        await context.route("**/*", route => {
          const request = route.request();
          const url = new URL(request.url());
          if (url.origin !== base) {
            evidence.blockedExternal.add(url.origin);
            return route.abort("blockedbyclient");
          }
          if (!["GET", "HEAD"].includes(request.method())) {
            evidence.blockedMethods++;
            return route.abort("blockedbyclient");
          }
          return route.continue();
        });
        await context.routeWebSocket("**/*", socket => {
          if (new URL(socket.url()).origin === base.replace(/^http/, "ws")) return socket.connectToServer();
          return socket.close({ code: 1008, reason: "External network is disabled" });
        });
        const page = await context.newPage();
        page.setDefaultTimeout(15000);
        page.on("pageerror", error => evidence.pageErrors.push(error.message));
        page.on("response", response => {
          const request = response.request();
          if (new URL(response.url()).origin !== base || !["script", "stylesheet", "font", "image"].includes(request.resourceType())) return;
          if (response.status() >= 400) evidence.assetErrors.push(`${response.status()} ${new URL(response.url()).pathname}`);
          else evidence.assets.add(new URL(response.url()).pathname);
        });
        page.on("requestfailed", request => {
          if (new URL(request.url()).origin === base && ["script", "stylesheet", "font", "image"].includes(request.resourceType())) {
            evidence.assetErrors.push(`${request.failure()?.errorText} ${new URL(request.url()).pathname}`);
          }
        });
        let writingDraftExists = false;
        for (let index = 0; index < app.routes.length; index++) {
          const response = await page.goto(base + app.routes[index], { waitUntil: "load", timeout: 30000 });
          assert.equal(response.status(), 200);
          await visibleSurface(page, app.kinds[index], writingDraftExists);
          if (app.kinds[index] === "writing") writingDraftExists = true;
          const reloaded = await page.reload({ waitUntil: "load", timeout: 30000 });
          assert.equal(reloaded.status(), 200);
          await visibleSurface(page, app.kinds[index], writingDraftExists);
          evidence.routes.push(app.routes[index]);
        }
        const token = randomUUID();
        const echo = await bounded(page.evaluate(async ({ token, text }) => {
          const response = await fetch(`/backend/__vite_probe?${new URLSearchParams({ token, text })}`, { signal: AbortSignal.timeout(5000) });
          if (!response.ok) throw new Error(`Proxy echo returned ${response.status}`);
          return response.json();
        }, { token, text: bilingualDraft }), 7000, "Browser proxy echo");
        assert.deepEqual(echo, { path: "/__vite_probe", token, text: bilingualDraft });
        assert.equal(received.filter(value => value.token === token).length, 1);
        if (mode === "preview" && app.directory === "web-editor") {
          const bytes = Buffer.from(await bounded(page.evaluate(async () => {
            const response = await fetch("/shuddho-rollout-manifest.json", { signal: AbortSignal.timeout(5000) });
            if (!response.ok) throw new Error(`Manifest returned ${response.status}`);
            return Array.from(new Uint8Array(await response.arrayBuffer()));
          }), 7000, "Preview manifest fetch"));
          assert.equal(sha256(bytes), sha256(manifestBytes), "Preview must serve the exact inspected manifest");
        }
        assert(evidence.assets.size > 0, "No real local assets were observed");
        if (mode === "preview") assert([...evidence.assets].some(path => path.endsWith(".css")), "Built CSS was not loaded");
        assert.deepEqual(evidence.pageErrors, []);
        assert.deepEqual(evidence.assetErrors, []);
        receipt.cases.push({ ...evidence, assets: [...evidence.assets].sort(), blockedExternal: [...evidence.blockedExternal].sort() });
        console.log(`PASS ${app.directory} ${mode}: ${evidence.routes.length} direct routes and reloads, local assets, bilingual input, proxy rewrite`);
      } finally { await release(contextEntry); }
    } finally { await release(serverEntry); }
  }
  assert.equal(receipt.cases.length, 6);
  interrupted.signal.throwIfAborted();
} catch (error) {
  process.exitCode = 1;
  receipt.failure = error.stack ?? String(error);
} finally {
  try { await cleanup(); } catch (error) { process.exitCode = 1; receipt.cleanupFailure = error.stack ?? String(error); }
  process.removeListener("SIGINT", onInterrupt);
  process.removeListener("SIGTERM", onTerminate);
  await new Promise(accept => process.stdout.write(JSON.stringify(receipt, null, 2) + "\n", accept));
  if (process.send && !process.exitCode && receipt.cases.length === 6) {
    await new Promise((accept, reject) => process.send({ type: "vite-smoke-complete", cases: 6, status: "passed" }, error => error ? reject(error) : accept()));
  }
  if (process.connected) process.disconnect();
  // Do not keep the worker alive because a timed-out close left an RPC open.
  // This also runs Playwright's owned-process exit cleanup before returning.
  process.exit(process.exitCode || 0);
}
