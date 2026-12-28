import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { renderToString } from "react-dom/server.browser";
import RukhHome from "../src/RukhHome";
import NotFoundPage from "../src/NotFoundPage";

test("Rukh home presents Coworker, Fly and Writing Assistant as distinct workspaces", () => {
  const html = renderToString(<RukhHome coworkerEnabled={false} />);

  assert.match(html, /Rukh AI/);
  assert.match(html, /AI Coworker/);
  assert.match(html, /Fly/);
  assert.doesNotMatch(html, /Web Editor/);
  assert.match(html, /Writing Assistant/);
  assert.match(html, /Open AI Coworker/);
  assert.doesNotMatch(html, /href="\/editor"/);
  assert.match(html, /href="\/fly"/);
  assert.match(html, /href="\/writing"/);
  assert.match(html, /href="\/coworker"/);
  assert.match(html, /Account required/);
});

test("Rukh home exposes AI Coworker only when its release flag is enabled", () => {
  const html = renderToString(<RukhHome coworkerEnabled={true} />);

  assert.match(html, /href="\/coworker"/);
  assert.match(html, /Open AI Coworker/);
  assert.doesNotMatch(html, /Private preview/);
});

test("the not-found page is accessible and offers working destinations", () => {
  const html = renderToString(<NotFoundPage />);
  assert.match(html, /Page not found/);
  assert.match(html, /aria-labelledby="rukh-not-found-title"/);
  assert.match(html, /href="\/coworker"/);
  assert.match(html, /href="\/writing"/);
  assert.match(html, /href="\/workspaces"/);
  assert.match(html, /href="\/login"/);
  assert.doesNotMatch(html, /aria-label="Choose a workspace"/);
});
