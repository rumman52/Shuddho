import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

const dir = mkdtempSync(path.join(os.tmpdir(), "shuddho-prod-api-test-"));
const preload = path.join(dir, "mock-fetch.mjs");
writeFileSync(preload, [
  'globalThis.fetch = async (url, options = {}) => {',
  ' const method = options.method ?? "GET";',
  ' console.log("SMOKE_REQUEST " + JSON.stringify({url:String(url),method,redirect:options.redirect,cache:options.cache ?? null,body:options.body ?? null}));',
  ' const path = new URL(url).pathname; const via = path.startsWith("/backend/"); const route = via ? path.slice(8) : path;',
  ' if (process.env.MOCK_THROW_SECRET === "1") throw new Error("api-key=DO_NOT_ECHO_IN_DIAGNOSTIC");',
  ' if (route === "/api/v1/me") return new Response(JSON.stringify({error:{code:process.env.MOCK_ME_CODE ?? "sign_in_required"}}),{status:Number(process.env.MOCK_ME_STATUS ?? "401"),headers:{"content-type":"application/json"}});',
  ' if (route === "/shuddho-rollout-manifest.json") {',
  '  const manifest = {schema_version:1,app:"shuddho-web-editor",source_revision:"a".repeat(40),coworker_enabled:true,microsoft_actions_enabled:false,...JSON.parse(process.env.MOCK_EDITOR_MANIFEST ?? "{}")};',
  '  return new Response(JSON.stringify(manifest),{status:Number(process.env.MOCK_EDITOR_STATUS ?? "200"),headers:{"content-type":process.env.MOCK_EDITOR_TYPE ?? "application/json"}});',
  ' }',
  ' const status = process.env.MOCK_FAIL_VERSION === "1" && route === "/version" ? 503 : process.env.MOCK_REDIRECT === "1" && route === "/health" ? 302 : 200;',
  ' const data = route === "/health" ? {ok:process.env.MOCK_BAD_HEALTH !== "1",service:"shuddho-api",status:"ok",degraded_reasons:[],secret:"DO_NOT_ECHO_API_PAYLOAD",...JSON.parse(process.env.MOCK_HEALTH_OVERRIDES ?? "{}")} : route === "/version" ? {commit:process.env.MOCK_BAD_SHA === "1" ? "unknown" : via && process.env.MOCK_PROXY_MISMATCH === "1" ? "b".repeat(40) : "a".repeat(40)} : route === "/api/llm/debug" ? {provider:process.env.MOCK_WRONG_PROVIDER === "1" ? "gemma" : "deepseek",model:"deepseek-flash",configured:process.env.MOCK_MISSING_KEY !== "1",enabled:true,api_key_present:process.env.MOCK_MISSING_KEY !== "1"} : {diagnostics:{llm:{attempted:false}},suggestions:[],...(JSON.parse(options.body ?? "{}").options?.includeLLM ? {llm_requested:true,llm_attempted:true,llm_used:process.env.MOCK_PROVIDER_FAILURE !== "1",llm_status:process.env.MOCK_PROVIDER_FAILURE === "1" ? "missing_key" : "completed",llm_provider:process.env.MOCK_WRONG_PROVIDER === "1" ? "gemma" : "deepseek",llm_model:"deepseek-flash"} : {})};',
  ' return new Response(JSON.stringify(data),{status,headers:{"content-type":"application/json"}});',
  '};',
].join("\n"));
process.on("exit", () => rmSync(dir, { recursive: true, force: true }));
const script = fileURLToPath(new URL("./test-production-api.mjs", import.meta.url));
function run(args = [], env = {}) {
  const clean = { ...process.env };
  delete clean.SHUDDHO_PRODUCTION_API_URL;
  delete clean.SHUDDHO_PRODUCTION_WEB_ORIGIN;
  delete clean.SHUDDHO_PROVIDER_SMOKE_AUTHORIZED;
  delete clean.MOCK_HEALTH_OVERRIDES;
  const p = spawnSync(process.execPath, ["--import", preload, script, ...args], {
    env: { ...clean, ...env }, encoding: "utf8", timeout: 3000,
  });
  const records = (p.stdout ?? "").split("\n").filter(x => x.startsWith("SMOKE_REQUEST ")).map(x => JSON.parse(x.slice(14)));
  return { status: p.status, records, stdout:p.stdout ?? "", stderr:p.stderr ?? "" };
}

const routes = p => p.records.map(x => [x.method, new URL(x.url).pathname]);

test("default is two read-only health/version GETs with redirects disabled", () => {
  const p = run();
  assert.equal(p.status, 0, p.stderr);
  assert.deepEqual(routes(p), [["GET","/health"],["GET","/version"]]);
  assert.ok(p.records.every(x=>x.url.startsWith("https://shuddho-api.onrender.com/") && x.redirect === "manual"));
});

for (const [label, health, expected] of [
  ["missing profile", {}, "unverified"],
  ["unknown profile", {analysis_profile:"future_profile"}, "unverified"],
  ["null profile", {analysis_profile:null}, "unverified"],
  ["numeric profile", {analysis_profile:1}, "unverified"],
  ["object profile", {analysis_profile:{}}, "unverified"],
  ["array profile", {analysis_profile:[]}, "unverified"],
  ["missing detector", {analysis_profile:"backend_without_detector"}, "degraded"],
  ["missing corrector", {analysis_profile:"backend_without_corrector"}, "degraded"],
  ["rules and spell only", {analysis_profile:"backend_rules_and_spell_only"}, "degraded"],
  ["frontend fallback", {analysis_profile:"frontend_local_fallback"}, "degraded"],
  ["full local", {analysis_profile:"full_local"}, "ready"],
  ["full local with degradation", {analysis_profile:"full_local",degraded_reasons:["detector_disabled"]}, "degraded"],
]) {
  test(`analysis status is ${expected} for ${label}`, () => {
    const p = run([], {MOCK_HEALTH_OVERRIDES:JSON.stringify(health)});
    assert.equal(p.status, 0, p.stderr);
    const summary = JSON.parse(p.stdout.trim().split("\n").at(-1));
    assert.equal(summary.analysis_status, expected);
    assert.equal(summary.release_qualified, false);
    assert.deepEqual(routes(p), [["GET","/health"],["GET","/version"]]);
  });
}
test("component inspection adds only safe GETs", () => {
  const p=run(["--inspect-components"]);
  assert.equal(p.status,0,p.stderr);
  assert.deepEqual(routes(p), [["GET","/health"],["GET","/version"],["GET","/health/deep"],["GET","/api/llm/debug"]]);
});
test("synthetic opt-in sends exactly one POST with includeLLM=false", () => {
  const p=run(["--allow-synthetic-analysis"]);
  assert.equal(p.status,0,p.stderr);
  const posts=p.records.filter(x=>x.method==="POST");
  assert.equal(posts.length,1);
  assert.equal(JSON.parse(posts[0].body).options.includeLLM,false);
});
test("provider mode needs an independent opt-in environment gate", () => {
  const p=run(["--allow-synthetic-analysis","--allow-provider-inference"]);
  assert.notEqual(p.status,0);
  assert.equal(p.records.length,0);
});
test("provider mode sends one extra synthetic request only when doubly authorized", () => {
  const p=run(["--allow-synthetic-analysis","--allow-provider-inference"],{SHUDDHO_PROVIDER_SMOKE_AUTHORIZED:"YES"});
  assert.equal(p.status,0,p.stderr);
  assert.deepEqual(p.records.filter(x=>x.method==="POST").map(x=>JSON.parse(x.body).options.includeLLM),[false,true]);
});
test("external and ambiguous targets fail before any request", () => {
  for(const url of ["https://example.com","http://shuddho-api.onrender.com","https://shuddho-api.onrender.com.evil.tld","https://shuddho-api.onrender.com/admin","https://shuddho-api.onrender.com?token=foo","https://user:pass@shuddho-api.onrender.com"]){
    const p=run([],{SHUDDHO_PRODUCTION_API_URL:url});
    assert.notEqual(p.status,0,url);assert.equal(p.records.length,0,url);
  }
});
test("pinned staging is allowed read-only", () => {
  const p=run([],{SHUDDHO_PRODUCTION_API_URL:"https://shuddho-api-staging.onrender.com"});
  assert.equal(p.status,0,p.stderr);
  assert.ok(p.records.every(x=>x.url.startsWith("https://shuddho-api-staging.onrender.com/") && x.method==="GET"));
});
test("unknown argument blocks before network",()=>{
  const p=run(["--force-everything"]);assert.notEqual(p.status,0);assert.equal(p.records.length,0);
});
test("upstream HTTP error causes nonzero exit",()=>{
  const p=run([],{MOCK_FAIL_VERSION:"1"});assert.notEqual(p.status,0);assert.deepEqual(routes(p),[["GET","/health"],["GET","/version"]]);
});
test("provider authorization alone leaves default read-only",()=>{
  const p=run([],{SHUDDHO_PROVIDER_SMOKE_AUTHORIZED:"YES"});assert.equal(p.status,0,p.stderr);assert.ok(p.records.every(x=>x.method==="GET"));
});
test("bad liveness prevents even the version call",()=>{
  const p=run([],{MOCK_BAD_HEALTH:"1"});assert.notEqual(p.status,0);assert.deepEqual(routes(p),[["GET","/health"]]);
});
test("unknown deployed revision fails closed",()=>{
  const p=run([],{MOCK_BAD_SHA:"1"});assert.notEqual(p.status,0);assert.deepEqual(routes(p),[["GET","/health"],["GET","/version"]]);
});
test("redirect cannot trigger another request",()=>{
  const p=run([],{MOCK_REDIRECT:"1"});assert.notEqual(p.status,0);assert.deepEqual(routes(p),[["GET","/health"]]);assert.equal(p.records[0].redirect,"manual");
});
test("live responses and network error details are not printed",()=>{
  const p=run();assert.equal(p.status,0,p.stderr);assert.ok(!p.stdout.includes("DO_NOT_ECHO_API_PAYLOAD"));
  const failed=run([],{MOCK_THROW_SECRET:"1"});assert.notEqual(failed.status,0);assert.ok(!failed.stderr.includes("DO_NOT_ECHO_IN_DIAGNOSTIC"));
});

test("frontend smoke checks the canonical /backend route against the direct source revision", () => {
  const p = run(["--via-frontend"]);
  assert.equal(p.status, 0, p.stderr);
  assert.deepEqual(p.records.map(x=>[x.method,x.url]), [
    ["GET","https://shuddho-api.onrender.com/health"],
    ["GET","https://shuddho-api.onrender.com/version"],
    ["GET","https://rukhai.vercel.app/backend/health"],
    ["GET","https://rukhai.vercel.app/backend/version"],
    ["GET","https://rukhai.vercel.app/shuddho-rollout-manifest.json"],
  ]);
  const summary = JSON.parse(p.stdout.trim().split("\n").at(-1));
  assert.equal(summary.frontend_proxy_verified,true);
  assert.equal(summary.frontend_manifest_verified,true);
  assert.equal(summary.frontend_source_revision,"a".repeat(40));
  assert.equal(summary.frontend_coworker_enabled,true);
  assert.equal(summary.frontend_microsoft_actions_enabled,false);
  assert.equal(summary.release_qualified,false);
  assert.equal(p.records.at(-1).cache,"no-store");
  assert.ok(p.records.every(x=>x.redirect==="manual"));
});
for (const [label, env] of [
  ["stale build", {MOCK_EDITOR_MANIFEST:JSON.stringify({source_revision:"b".repeat(40)})}],
  ["unknown build", {MOCK_EDITOR_MANIFEST:JSON.stringify({source_revision:"unknown"})}],
  ["short build", {MOCK_EDITOR_MANIFEST:JSON.stringify({source_revision:"a".repeat(7)})}],
  ["wrong application", {MOCK_EDITOR_MANIFEST:JSON.stringify({app:"other"})}],
  ["wrong schema", {MOCK_EDITOR_MANIFEST:JSON.stringify({schema_version:2})}],
  ["nonboolean flag", {MOCK_EDITOR_MANIFEST:JSON.stringify({coworker_enabled:"true"})}],
  ["unexpected fields", {MOCK_EDITOR_MANIFEST:JSON.stringify({secret:"DO_NOT_ECHO_EDITOR_PAYLOAD"})}],
  ["missing manifest", {MOCK_EDITOR_STATUS:"404"}],
  ["redirect", {MOCK_EDITOR_STATUS:"302"}],
  ["HTML fallback", {MOCK_EDITOR_TYPE:"text/html"}],
]) {
  test(`frontend smoke fails closed on ${label} before any POST`, () => {
    const p = run(["--via-frontend","--allow-synthetic-analysis"],env);
    assert.notEqual(p.status,0,p.stdout);
    assert.equal(p.records.filter(x=>x.method==="POST").length,0);
    assert.ok(p.records.some(x=>x.url==="https://rukhai.vercel.app/shuddho-rollout-manifest.json"));
    assert.ok(!p.stdout.includes("DO_NOT_ECHO_EDITOR_PAYLOAD"));
    assert.ok(!p.stderr.includes("DO_NOT_ECHO_EDITOR_PAYLOAD"));
  });
}

test("frontend proxy mismatch blocks synthetic inference before POST", () => {
  const p = run(["--via-frontend","--allow-synthetic-analysis"],{MOCK_PROXY_MISMATCH:"1"});
  assert.notEqual(p.status,0);
  assert.match(p.stderr,/revision mismatch/);
  assert.equal(p.records.filter(x=>x.method==="POST").length,0);
});
test("frontend deterministic smoke sends the synthetic request through the actual proxy", () => {
  const p = run(["--via-frontend","--allow-synthetic-analysis"]);
  assert.equal(p.status,0,p.stderr);
  const posts=p.records.filter(x=>x.method==="POST");
  assert.equal(posts.length,1);
  assert.equal(posts[0].url,"https://rukhai.vercel.app/backend/api/check");
  assert.equal(JSON.parse(posts[0].body).options.includeLLM,false);
});
test("staging cannot be compared to the production frontend", () => {
  const p=run(["--via-frontend"],{SHUDDHO_PRODUCTION_API_URL:"https://shuddho-api-staging.onrender.com"});
  assert.notEqual(p.status,0); assert.equal(p.records.length,0);
});
test("an HTTP 200 local fallback is not a successful provider smoke", () => {
  const p=run(["--allow-synthetic-analysis","--allow-provider-inference"],{
    SHUDDHO_PROVIDER_SMOKE_AUTHORIZED:"YES",MOCK_PROVIDER_FAILURE:"1",
  });
  assert.notEqual(p.status,0);
  assert.match(p.stderr,/provider inference did not complete/);
});

test("DeepSeek-only smoke refuses a wrong provider or missing key before any inference", () => {
  for (const override of [{MOCK_WRONG_PROVIDER:"1"},{MOCK_MISSING_KEY:"1"}]) {
    const p=run(["--via-frontend","--allow-synthetic-analysis","--allow-provider-inference","--require-deepseek"],{
      SHUDDHO_PROVIDER_SMOKE_AUTHORIZED:"YES",...override,
    });
    assert.notEqual(p.status,0);
    assert.match(p.stderr,/DeepSeek is not configured/);
    assert.ok(p.records.some(x=>x.url==="https://rukhai.vercel.app/backend/api/llm/debug"));
    assert.equal(p.records.filter(x=>x.method==="POST").length,0);
  }
});
test("DeepSeek-only smoke succeeds through the proxy with an explicit key-ready provider", () => {
  const p=run(["--via-frontend","--allow-synthetic-analysis","--allow-provider-inference","--require-deepseek"],{
    SHUDDHO_PROVIDER_SMOKE_AUTHORIZED:"YES",
  });
  assert.equal(p.status,0,p.stderr);
  assert.deepEqual(p.records.filter(x=>x.method==="POST").map(x=>x.url),[
    "https://rukhai.vercel.app/backend/api/check","https://rukhai.vercel.app/backend/api/check",
  ]);
  assert.equal(JSON.parse(p.stdout.trim().split("\n").at(-1)).provider_verified,"deepseek");
});

test("current rollout schema reports the public configuration flag without certifying a session", () => {
  for (const configured of [true, false]) {
    const p = run(["--via-frontend"], { MOCK_EDITOR_MANIFEST: JSON.stringify({ auth_configured: configured }) });
    assert.equal(p.status, 0, p.stderr);
    const summary = JSON.parse(p.stdout.trim().split("\n").at(-1));
    assert.equal(summary.frontend_auth_configured, configured);
    assert.equal(summary.release_qualified, false);
  }
  for (const invalid of ["true", null, 1]) {
    assert.notEqual(run(["--via-frontend"], { MOCK_EDITOR_MANIFEST: JSON.stringify({ auth_configured: invalid }) }).status, 0);
  }
});

test("account check requires a configured build and a real unauthorized response from the account route", () => {
  const args = ["--via-frontend", "--require-auth"];
  const env = { MOCK_EDITOR_MANIFEST: JSON.stringify({ auth_configured: true }) };
  const ok = run(args, env);
  assert.equal(ok.status, 0, ok.stderr);
  assert.equal(ok.records.at(-1).url, "https://rukhai.vercel.app/backend/api/v1/me");
  assert.equal(JSON.parse(ok.stdout.trim().split("\n").at(-1)).anonymous_account_denied, true);
  assert.notEqual(run(args).status, 0, "a pre-auth manifest cannot prove configuration");
  for (const manifest of [{ auth_configured: false }, { auth_configured: true, coworker_enabled: false }]) {
    assert.notEqual(run(args, { MOCK_EDITOR_MANIFEST: JSON.stringify(manifest) }).status, 0);
  }
  for (const status of ["200", "302", "403", "404", "503"]) {
    const p = run([...args, "--allow-synthetic-analysis"], { ...env, MOCK_ME_STATUS: status });
    assert.notEqual(p.status, 0);
    assert.equal(p.records.filter(x => x.method === "POST").length, 0);
  }
  assert.notEqual(run(args, { ...env, MOCK_ME_CODE: "deployment_protected" }).status, 0);
});
