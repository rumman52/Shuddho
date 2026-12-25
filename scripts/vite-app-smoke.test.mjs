import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { runInNewContext } from "node:vm";

// Exercise the worker's actual route checks without starting its owned servers.
const worker = await readFile(new URL("./vite-app-smoke-worker.mjs", import.meta.url), "utf8");
const draftLiteral = worker.match(/^const bilingualDraft = (.+);$/m)?.[1];
assert.ok(draftLiteral);
const bilingualDraft = JSON.parse(draftLiteral);
const surfaceStart = worker.indexOf("async function visibleSurface(");
const surfaceEnd = worker.indexOf("\n\ntry {", surfaceStart);
assert.ok(surfaceStart >= 0 && surfaceEnd > surfaceStart);
const visibleSurface = runInNewContext(`const bilingualDraft = ${draftLiteral};\n${worker.slice(surfaceStart, surfaceEnd)}\nvisibleSurface`, { assert });
const loopStart = worker.includes("        let writingDraftExists = false;")
  ? worker.indexOf("        let writingDraftExists = false;")
  : worker.indexOf("        for (let index = 0; index < app.routes.length; index++) {");
const loopEnd = worker.indexOf("        const token = randomUUID();", loopStart);
assert.ok(loopStart >= 0 && loopEnd > loopStart);

function browserFixture({ restoredText } = {}) {
  const state = { text: "", visible: false, newClicks: 0, continueClicks: 0, fills: 0, discardPrompts: 0, checkpointWaits: 0 };
  const editor = {
    async fill(value) {
      assert.ok(state.visible, "Writing editor is hidden after a dismissed discard prompt");
      state.fills++; state.text = value;
    },
    async waitFor() { assert.ok(state.visible, "Writing editor must be visible"); },
    async inputValue() { return state.text; },
    async getAttribute() { return "বাংলা লিখুন"; },
  };
  const page = {
    async goto() { state.visible = false; return { status: () => 200 }; },
    async reload() {
      state.visible = false;
      if (restoredText !== undefined) state.text = restoredText;
      return { status: () => 200 };
    },
    getByRole(role, { name }) {
      if (role === "heading" && name === "Documents") return { async waitFor() { assert.equal(state.visible, false); } };
      if (role === "textbox" && name === "Bangla editor") return editor;
      if (role === "button" && name === "New document") {
        const button = { first: () => button, async click() {
          state.newClicks++;
          // Match the browser's default dismissal of an unhandled confirm.
          if (state.text.trim()) { state.discardPrompts++; return; }
          state.visible = true;
        } };
        return button;
      }
      if (role === "button" && name === "Continue editing") return { async click() {
        assert.ok(state.text.trim(), "Continue editing requires a restored local draft");
        state.continueClicks++; state.visible = true;
      } };
      throw new Error(`Unexpected surface locator: ${role} ${name}`);
    },
    getByText(text, options) {
      assert.equal(text, "Saved in this tab"); assert.equal(options.exact, true);
      return { async waitFor() { assert.ok(state.visible && state.text); state.checkpointWaits++; } };
    },
    async waitForFunction() {},
    locator(selector) { assert.equal(selector, "vite-error-overlay"); return { async count() { return 0; } }; },
  };
  return { state, page };
}

async function visitWritingRoutes(page, routes) {
  const evidence = { routes: [] };
  await runInNewContext(`(async () => { ${worker.slice(loopStart, loopEnd)} })()`, {
    page, app: { routes, kinds: routes.map(() => "writing") }, evidence, base: "http://local.fixture", visibleSurface, assert,
  });
  return evidence;
}

test("Vite smoke starts the first Writing visit with a fresh bilingual draft", async () => {
  const { page, state } = browserFixture();
  await visibleSurface(page, "writing", false);
  assert.equal(state.newClicks, 1); assert.equal(state.continueClicks, 0);
  assert.equal(state.fills, 1); assert.equal(state.text, bilingualDraft);
  assert.equal(state.discardPrompts, 0); assert.equal(state.checkpointWaits, 1);
});

test("Vite smoke reopens the exact recovered draft after reload without replacing it", async () => {
  const { page, state } = browserFixture();
  const evidence = await visitWritingRoutes(page, ["/writing"]);
  assert.deepEqual(evidence.routes, ["/writing"]);
  assert.equal(state.newClicks, 1); assert.equal(state.continueClicks, 1);
  assert.equal(state.fills, 1); assert.equal(state.text, bilingualDraft);
  assert.equal(state.discardPrompts, 0); assert.equal(state.checkpointWaits, 2);
});

test("Vite smoke retains the same Writing checkpoint across routes in one context", async () => {
  const { page, state } = browserFixture();
  const evidence = await visitWritingRoutes(page, ["/", "/writing"]);
  assert.deepEqual(evidence.routes, ["/", "/writing"]);
  assert.equal(state.newClicks, 1); assert.equal(state.continueClicks, 3);
  assert.equal(state.fills, 1); assert.equal(state.text, bilingualDraft);
  assert.equal(state.discardPrompts, 0); assert.equal(state.checkpointWaits, 4);
});

test("Vite smoke rejects changed recovered text instead of filling over it", async () => {
  const { page } = browserFixture({ restoredText: "Different recovered text" });
  await assert.rejects(visitWritingRoutes(page, ["/writing"]), /Restored Writing draft must match the saved bilingual text/);
});
