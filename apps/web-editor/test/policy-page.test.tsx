import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { renderToString } from "react-dom/server.browser";
import PolicyPage from "../src/PolicyPage";
import { policyDestination } from "../src/lib/policyDestination";

test("policy destinations require a real HTTPS URL without credentials", () => {
  assert.equal(policyDestination(" https://example.test/legal/privacy "), "https://example.test/legal/privacy");
  for (const value of [undefined, "", "/missing", "javascript:alert(1)", "data:text/html,test", "http://example.test/terms", "https://user:password@example.test/"]) {
    assert.equal(policyDestination(value), null);
  }
});

test("unpublished policies have an honest accessible state and working navigation", () => {
  for (const kind of ["terms", "privacy"] as const) {
    const html = renderToString(<PolicyPage kind={kind} />);
    assert.match(html, /This policy is not available yet/);
    assert.match(html, /role="status"/);
    assert.match(html, /href="\/login"/);
    assert.doesNotMatch(html, /you agree/i);
  }
});
