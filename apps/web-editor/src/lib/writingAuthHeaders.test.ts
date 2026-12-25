import assert from "node:assert/strict";
import test from "node:test";
import { writingAuthHeaders } from "./writingAuthHeaders";

test("Writing reuses account identity only for a configured backend", async () => {
  const auth = () => ({ auth: { getSession: async () => ({ data: { session: { access_token: "account-token" } } }) } });
  const configured = await writingAuthHeaders("/backend", "same_origin_proxy", { Accept: "application/json" }, auth);
  assert.equal(configured.get("Authorization"), "Bearer account-token");
  assert.equal(configured.get("Accept"), "application/json");
  for (const [base, source] of [["https://debug.example", "override"], ["https://api.example/path?redirect=other", "environment"], ["http://api.example", "environment"], ["http://127.0.0.1:4000", "default_local"]]) {
    let called = false;
    const headers = await writingAuthHeaders(base, source, {}, () => { called = true; return auth(); });
    assert.equal(headers.has("Authorization"), false);
    assert.equal(called, false);
  }
});

test("anonymous or failed identity leaves deterministic Writing available", async () => {
  assert.equal((await writingAuthHeaders("/backend", "same_origin_proxy", {}, () => null)).has("Authorization"), false);
  const headers = await writingAuthHeaders("/backend", "same_origin_proxy", {}, () => ({ auth: { getSession: async () => { throw new Error("Identity unavailable"); } } }));
  assert.equal(headers.has("Authorization"), false);
});
