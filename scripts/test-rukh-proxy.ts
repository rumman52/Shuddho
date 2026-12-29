// Exercise the real browser client through the combined Vite /backend proxy.
// Only the local fixture issues these ephemeral sessions. Never load user keys.
import assert from "node:assert/strict";
import { readFile, writeFile } from "node:fs/promises";
import { setTimeout as delay } from "node:timers/promises";
import { CoworkerClient, WorkspaceError, terminal } from "../apps/web-editor/src/coworker/client";

const base = "http://127.0.0.1:5173/backend";
assert.equal((await (await fetch(base + "/health")).json()).fixture, true);
assert.equal((await fetch(base + "/api/v1/me")).status, 401);
const sessions = JSON.parse(await readFile(new URL("./sessions.json", import.meta.url), "utf8"));
const alice = new CoworkerClient(base, async () => sessions.alice.access_token);
const bob = new CoworkerClient(base, async () => sessions.bob.access_token);
assert.notEqual((await alice.me()).account_id, (await bob.me()).account_id);
const denied = (error: unknown) => error instanceof WorkspaceError && [403, 404].includes(error.status);
const chat = await alice.createConversation("বাংলা", crypto.randomUUID());
const key = crypto.randomUUID();
const send = () => alice.appendConversationMessage(chat.id, "বাংলায় উত্তর দিন।", key);
const message = await send();
assert.equal((await send()).id, message.id);
const updates: string[] = [];
const reply = await alice.replyToConversationMessageStream(chat.id, message.id, message.sequence, item => updates.push(item.state));
assert.equal(reply.state, "completed");
assert.ok(reply.text && updates.includes("completed"));
const { items } = await alice.conversationHistory(chat.id);
assert.equal(items.length, 1);
assert.equal(items[0].assistant_reply?.text, reply.text);
await assert.rejects(bob.conversationHistory(chat.id), denied);
console.log("PASS proxy, login boundary, duplicate message, SSE, history and account isolation");

const project = await alice.createProject("Contract check", "", crypto.randomUUID());
const file = new File(["The team completed 12 reviews."], "notes.txt", { type: "text/plain" });
const doc = await alice.upload(file, crypto.randomUUID());
assert.equal(doc.state, "uploaded");
await alice.linkProjectResource(project.id, "document", doc.id, project.revision);
await assert.rejects(bob.document(doc.id), denied);
await assert.rejects(bob.project(project.id), denied);
const task = await alice.create({
  instruction: "Prepare a project report and email.", notes: "", document_ids: [doc.id], output_language: "bn",
}, crypto.randomUUID());
await assert.rejects(bob.task(task.id), denied);
let result = task;
for (let index = 0; index < 90 && !terminal(result.state); ++index) {
  await delay(500);
  result = await alice.task(task.id);
}
assert.equal(result.state, "completed");
const report = result.artifacts.find(file => file.filename.endsWith(".docx"));
assert.ok(report);
const download = (account: "alice" | "bob", operation: "download" | "content") =>
  fetch(base + "/api/v1/artifacts/" + report.id + "/" + operation, {
  redirect: "error", headers: { Authorization: "Bearer " + sessions[account].access_token },
});
for (const operation of ["download", "content"] as const) {
  assert.ok([403, 404].includes((await download("bob", operation)).status));
}
const ticket = await download("alice", "download");
assert.equal(ticket.status, 200);
assert.equal((await ticket.json()).content_path, "/api/v1/artifacts/" + report.id + "/content");
const response = await download("alice", "content");
assert.equal(response.status, 200);
const bytes = new Uint8Array(await response.arrayBuffer());
assert.equal(bytes.length, report.byte_size);
assert.deepEqual(Array.from(bytes.slice(0, 4)), [80, 75, 3, 4]);
await writeFile(new URL("./report.docx", import.meta.url), bytes);
console.log("PASS project, source upload, Temporal work, private DOCX and cross-owner denials");
