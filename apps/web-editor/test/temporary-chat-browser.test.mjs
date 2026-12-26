import assert from "node:assert/strict";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { createServer } from "vite";
import { createChatHandler } from "../server/temporary-chat.mjs";

// Exercise the real React page and chat handler, with no external calls or credentials.
test("temporary chat works without authentication or a database on desktop and mobile", async t => {
  const server = await createServer({
    root: fileURLToPath(new URL("..", import.meta.url)),
    server: { host: "127.0.0.1", port: 0 },
    define: { "import.meta.env.RUKH_TEMPORARY_CHAT": "true" },
  });
  await server.listen();
  t.after(() => server.close());
  const origin = "http://127.0.0.1:" + server.httpServer.address().port;
  const browser = await chromium.launch({ executablePath: process.env.SHUDDHO_TEST_BROWSER });
  t.after(() => browser.close());

  for (const width of [1280, 360]) {
    const page = await browser.newPage({ viewport: { width, height: 740 } });
    page.setDefaultTimeout(8000);
    const prompts = [];
    const unexpected = [];
    const handler = createChatHandler({
      getKey: () => crypto.randomUUID(),
      verify: async () => true,
      send: async (_, options) => {
        prompts.push(JSON.parse(options.body).messages);
        const content = prompts.length === 1 ? "হ্যালো!" : "Hello!";
        return Response.json({ choices: [{ message: { content }, finish_reason: "stop" }] });
      },
    });
    await page.route("**/*", async route => {
      const req = route.request();
      if (new URL(req.url()).origin !== origin) return route.abort();
      if (req.url() === origin + "/api/chat" && req.method() === "POST") {
        const response = await handler(new Request(req.url(), { method: "POST", headers: req.headers(), body: req.postData() }));
        return route.fulfill({ status: response.status, contentType: "application/json", body: await response.text() });
      }
      if (req.method() !== "GET" || req.url().includes("/backend/")) unexpected.push(req.url());
      return route.continue();
    });
    await page.goto(origin + (width === 360 ? "/coworker" : "/"));
    const input = page.getByRole("textbox", { name: "Message Rukh AI" });
    await input.fill("শুভ সকাল");
    await input.press("Enter");
    await page.getByText("হ্যালো!", { exact: true }).waitFor();
    await input.fill("In English?");
    await page.getByRole("button", { name: "Send message" }).click();
    await page.getByText("Hello!", { exact: true }).waitFor();
    assert.deepEqual(prompts[1].map(m => m.role), ["system", "user", "assistant", "user"]);
    assert.equal(prompts.length, 2);
    assert.deepEqual(unexpected, []);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.reload();
    await input.waitFor();
    assert.equal(await page.getByRole("log").count(), 0);
    await page.close();
  }
});
