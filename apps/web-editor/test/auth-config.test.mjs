import assert from "node:assert/strict";
import test from "node:test";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { authConfigurationStatus, publicAuthConfig } from "../../../packages/auth/src/public-config.mjs";

const appRoot = fileURLToPath(new URL("..", import.meta.url));
const repositoryRoot = resolve(appRoot, "../..");
const authCheck = join(appRoot, "scripts/check-auth-config.mjs");
const manifestWriter = join(appRoot, "scripts/write-rollout-manifest.mjs");
const publicUrl = "https://identity.example.test";
const publicKey = "sb_publishable_build_fixture";

function isolatedEnvironment(overrides = {}) {
  const env = { ...process.env };
  for (const key of Object.keys(env)) {
    if (key.startsWith("VITE_") || key.startsWith("VERCEL_") || key.startsWith("SHUDDHO_LIVE_PILOT")
        || ["GITHUB_SHA", "SHUDDHO_BUILD_REVISION"].includes(key)) delete env[key];
  }
  return { ...env, ...overrides };
}

function inBuildFixture(run) {
  const directory = mkdtempSync(join(tmpdir(), "rukh-auth-build-"));
  try { run(directory); }
  finally { rmSync(directory, { recursive: true, force: true }); }
}

test("browser auth configuration rejects private credentials and accepts public project settings", () => {
  assert.equal(publicAuthConfig("https://identity.example.test", "sb_publishable_fixture"), true);
  assert.equal(publicAuthConfig("https://identity.example.test", "sb_secret_fixture"), false);
  assert.equal(publicAuthConfig("https://identity.example.test", "sb_publishable_"), false);
  assert.equal(publicAuthConfig("https://identity.example.test", "sb_publishable_fixture\n"), false);
  assert.equal(publicAuthConfig("http://identity.example.test", "sb_publishable_fixture"), false);
  assert.equal(publicAuthConfig("https://name:password@identity.example.test", "sb_publishable_fixture"), false);
  assert.equal(publicAuthConfig("https://identity.example.test/auth/v1", "sb_publishable_fixture"), false);
  const key = role => "header." + Buffer.from(JSON.stringify({ role })).toString("base64url") + ".signature";
  assert.equal(publicAuthConfig("https://identity.example.test", key("anon")), true);
  assert.equal(publicAuthConfig("https://identity.example.test", key("service_role")), false);
});

test("production account builds require public auth configuration without blocking offline development", () => {
  assert.deepEqual(authConfigurationStatus({}), { configured: false, required: false, invalid: false });
  assert.deepEqual(authConfigurationStatus({ VERCEL_ENV: "production" }), { configured: false, required: true, invalid: false });
  assert.equal(authConfigurationStatus({ VERCEL_ENV: "preview", VITE_REQUIRE_AUTH_CONFIG: "true" }).required, true);
  assert.equal(authConfigurationStatus({ VERCEL_ENV: "production", VITE_COWORKER_ENABLED: "false" }).required, false);
});

test("invalid or partial auth settings cannot be treated as deliberate anonymous configuration", () => {
  for (const settings of [
    { VITE_SUPABASE_URL: publicUrl },
    { VITE_SUPABASE_PUBLISHABLE_KEY: publicKey },
    { VITE_SUPABASE_URL: publicUrl, VITE_SUPABASE_PUBLISHABLE_KEY: "sb_secret_synthetic_fixture" },
    { VITE_SUPABASE_URL: "http://identity.example.test", VITE_SUPABASE_PUBLISHABLE_KEY: publicKey },
    { VITE_SUPABASE_URL: " ", VITE_SUPABASE_PUBLISHABLE_KEY: " " },
  ]) {
    const status = authConfigurationStatus({ ...settings, VERCEL_ENV: "preview", VITE_COWORKER_ENABLED: "false" });
    assert.deepEqual(status, { configured: false, required: false, invalid: true });
  }
});

test("all app build commands reject a private-shaped key before compilation without logging it", () => {
  for (const workspace of ["@shuddho/web-editor", "@rukh/coworker", "@rukh/editor"]) {
    const result = spawnSync("npm", ["run", "build", "--workspace", workspace], {
      cwd: repositoryRoot, encoding: "utf8",
      env: isolatedEnvironment({ VERCEL_ENV: "preview", VITE_REQUIRE_AUTH_CONFIG: "false", VITE_COWORKER_ENABLED: "false", VITE_SUPABASE_URL: publicUrl, VITE_SUPABASE_PUBLISHABLE_KEY: "sb_secret_never_print_this_fixture" }),
    });
    assert.equal(result.status, 1, `${workspace} must reject a private credential even with optional authentication`);
    assert.match(result.stderr, /Invalid public authentication configuration/);
    assert.doesNotMatch(result.stdout + result.stderr, /sb_secret_never_print_this_fixture/);
  }
});

test("auth build validation permits only empty optional configuration and reads production env files", () => {
  inBuildFixture(directory => {
    const run = overrides => spawnSync(process.execPath, [authCheck], { cwd: directory, encoding: "utf8", env: isolatedEnvironment(overrides) });
    assert.equal(run({}).status, 0);
    assert.equal(run({ VERCEL_ENV: "production", VITE_COWORKER_ENABLED: "false" }).status, 0);
    const required = run({ VERCEL_ENV: "production" });
    assert.equal(required.status, 1);
    assert.match(required.stderr, /Authentication configuration is required/);
    assert.equal(run({ VITE_REQUIRE_AUTH_CONFIG: "true" }).status, 1);
    writeFileSync(join(directory, ".env.production"), `VITE_SUPABASE_URL=${publicUrl}\n`);
    assert.equal(run({}).status, 1, "a partial file-based configuration must fail even outside production");
    writeFileSync(join(directory, ".env.production.local"), `VITE_SUPABASE_PUBLISHABLE_KEY=${publicKey}\n`);
    assert.equal(run({ VERCEL_ENV: "production" }).status, 0);
    const override = run({ VITE_SUPABASE_PUBLISHABLE_KEY: "sb_secret_synthetic_process_override" });
    assert.equal(override.status, 1, "a process override must not hide behind a valid public env file");
    assert.doesNotMatch(override.stderr, /sb_secret_synthetic_process_override/);
  });
});

test("rollout manifest matches Vite file precedence and the runtime's exact flag comparisons", () => {
  inBuildFixture(directory => {
    writeFileSync(join(directory, ".env"), `VITE_COWORKER_ENABLED=true\nVITE_MICROSOFT_ACTIONS_ENABLED=false\nVITE_SUPABASE_URL=${publicUrl}\nVITE_SUPABASE_PUBLISHABLE_KEY=${publicKey}\n`);
    writeFileSync(join(directory, ".env.production"), "VITE_COWORKER_ENABLED=false\nVITE_MICROSOFT_ACTIONS_ENABLED=true\n");
    const readManifest = overrides => {
      const result = spawnSync(process.execPath, [manifestWriter], { cwd: directory, encoding: "utf8", env: isolatedEnvironment({ SHUDDHO_BUILD_REVISION: "a".repeat(40), ...overrides }) });
      assert.equal(result.status, 0);
      const serialized = readFileSync(join(directory, "dist/shuddho-rollout-manifest.json"), "utf8");
      assert.ok(!serialized.includes(publicUrl) && !serialized.includes(publicKey), "the public manifest records readiness, not configuration values");
      const manifest = JSON.parse(serialized);
      assert.equal(manifest.auth_configured, true);
      assert.equal(manifest.source_revision, "a".repeat(40));
      return [manifest.coworker_enabled, manifest.microsoft_actions_enabled];
    };
    assert.deepEqual(readManifest({}), [false, true]);
    writeFileSync(join(directory, ".env.production.local"), "VITE_COWORKER_ENABLED=true\nVITE_MICROSOFT_ACTIONS_ENABLED=false\n");
    assert.deepEqual(readManifest({}), [true, false]);
    assert.deepEqual(readManifest({ VITE_COWORKER_ENABLED: "false", VITE_MICROSOFT_ACTIONS_ENABLED: "true" }), [false, true]);
    assert.deepEqual(readManifest({ VITE_COWORKER_ENABLED: "FALSE", VITE_MICROSOFT_ACTIONS_ENABLED: "TRUE" }), [true, false]);
  });
});

test("staging builds require the isolated identity project and same-origin API routes", () => {
  const directory = mkdtempSync(join(tmpdir(), "rukh-stage-"));
  try {
    const run = overrides => spawnSync(process.execPath, [authCheck, "--staging"], {
      cwd: directory, encoding: "utf8", env: isolatedEnvironment({
        VERCEL_ENV: "preview", VITE_SUPABASE_URL: "https://bsmbvjenpvcyfjzwtuax.supabase.co",
        VITE_SUPABASE_PUBLISHABLE_KEY: publicKey, VERCEL_GIT_COMMIT_SHA: "a".repeat(40), ...overrides,
      }),
    });
    assert.equal(run({}).status, 0);
    for (const invalid of [
      { VERCEL_ENV: "production" }, { VITE_COWORKER_ENABLED: "false" }, { VITE_SUPABASE_URL: publicUrl },
      { VITE_API_BASE_URL: "https://shuddho-api.onrender.com" }, { VITE_COWORKER_API_BASE_URL: "" },
      { VITE_SUPABASE_PUBLISHABLE_KEY: "" }, { VITE_USE_GATEWAY: "false" }, { VERCEL_GIT_COMMIT_SHA: "" },
      { VITE_EDITOR_APP_URL: "https://outside.example" }, { VITE_ACCOUNT_ONLY: "true" },
    ]) assert.equal(run(invalid).status, 1);
    const config = JSON.parse(readFileSync(join(repositoryRoot, "vercel.staging.json"), "utf8"));
    assert.deepEqual(config.rewrites, [
      { source: "/backend/:path*", destination: "https://shuddho-api-staging.onrender.com/:path*" },
      { source: "/(.*)", destination: "/index.html" },
    ]);
    assert.match(config.buildCommand, /check-auth-config\.mjs --staging && npm run build/);
  } finally { rmSync(directory, { recursive: true, force: true }); }
});

for (const revisionKey of ["VERCEL_GIT_COMMIT_SHA", "GITHUB_SHA", "SHUDDHO_BUILD_REVISION"]) {
  test(`staging rejects a ${revisionKey} supplied only by a Vite env file`, () => {
    inBuildFixture(directory => {
      writeFileSync(join(directory, ".env.production"), [
        "VITE_SUPABASE_URL=https://bsmbvjenpvcyfjzwtuax.supabase.co",
        `VITE_SUPABASE_PUBLISHABLE_KEY=${publicKey}`,
        `${revisionKey}=${"a".repeat(40)}`,
      ].join("\n") + "\n");
      const env = isolatedEnvironment({ VERCEL_ENV: "preview" });
      const guard = spawnSync(process.execPath, [authCheck, "--staging"], { cwd: directory, encoding: "utf8", env });
      assert.equal(guard.status, 1, "a file-only revision cannot qualify a staging artifact");
      assert.match(guard.stderr, /Staging requires/);
      const writer = spawnSync(process.execPath, [manifestWriter], { cwd: directory, encoding: "utf8", env });
      assert.equal(writer.status, 0);
      const manifest = JSON.parse(readFileSync(join(directory, "dist/shuddho-rollout-manifest.json"), "utf8"));
      assert.equal(manifest.source_revision, "unknown");
    });
  });
}

test("a Vite env file cannot supply the staging platform environment", () => {
  inBuildFixture(directory => {
    writeFileSync(join(directory, ".env.production"), [
      "VERCEL_ENV=preview",
      "VITE_SUPABASE_URL=https://bsmbvjenpvcyfjzwtuax.supabase.co",
      `VITE_SUPABASE_PUBLISHABLE_KEY=${publicKey}`,
    ].join("\n") + "\n");
    for (const platform of [{}, { VERCEL_ENV: "production" }]) {
      const guard = spawnSync(process.execPath, [authCheck, "--staging"], {
        cwd: directory, encoding: "utf8", env: isolatedEnvironment({ SHUDDHO_BUILD_REVISION: "a".repeat(40), ...platform }),
      });
      assert.equal(guard.status, 1, "the actual build process must identify a preview deployment");
      assert.match(guard.stderr, /Staging requires/);
    }
  });
});

test("staging validation and rollout manifests use the same process revision precedence", () => {
  inBuildFixture(directory => {
    writeFileSync(join(directory, ".env.production"), [
      "VERCEL_ENV=production",
      "VERCEL_GIT_COMMIT_SHA=file-only-revision",
      "GITHUB_SHA=file-only-revision",
      "SHUDDHO_BUILD_REVISION=file-only-revision",
      "VITE_SUPABASE_URL=https://bsmbvjenpvcyfjzwtuax.supabase.co",
      `VITE_SUPABASE_PUBLISHABLE_KEY=${publicKey}`,
    ].join("\n") + "\n");
    for (const [revisions, expected] of [
      [{ SHUDDHO_BUILD_REVISION: "a".repeat(40) }, "a".repeat(40)],
      [{ GITHUB_SHA: "b".repeat(40), SHUDDHO_BUILD_REVISION: "a".repeat(40) }, "b".repeat(40)],
      [{ VERCEL_GIT_COMMIT_SHA: "c".repeat(40), GITHUB_SHA: "b".repeat(40), SHUDDHO_BUILD_REVISION: "a".repeat(40) }, "c".repeat(40)],
    ]) {
      const env = isolatedEnvironment({ VERCEL_ENV: "preview", ...revisions });
      const guard = spawnSync(process.execPath, [authCheck, "--staging"], { cwd: directory, encoding: "utf8", env });
      assert.equal(guard.status, 0, "file-only identity must not override the build process");
      const writer = spawnSync(process.execPath, [manifestWriter], { cwd: directory, encoding: "utf8", env });
      assert.equal(writer.status, 0);
      const manifest = JSON.parse(readFileSync(join(directory, "dist/shuddho-rollout-manifest.json"), "utf8"));
      assert.equal(manifest.source_revision, expected);
      assert.equal(manifest.auth_configured, true, "public browser settings still use Vite's env files");
    }
  });
});

test("browser settings reject ambiguous URLs, malformed tokens and mismatched legacy projects", () => {
  for (const url of [publicUrl + "/a/..", publicUrl + "?", publicUrl + "#", publicUrl + "\n", publicUrl + "\\"]) {
    assert.equal(publicAuthConfig(url, publicKey), false, JSON.stringify(url));
  }
  const payload = Buffer.from(JSON.stringify({ role: "anon", ref: "another-project" })).toString("base64url");
  for (const key of ["sb_publishable_!", "sb_publishable_bad/format", "header." + payload, "x." + payload + ".y.extra"]) {
    assert.equal(publicAuthConfig(publicUrl, key), false);
  }
  assert.equal(publicAuthConfig("https://example.supabase.co", "x." + payload + ".y"), false);
});

test("the shared Free Chat pilot is confined to the approved Vercel project, repository and endpoints", () => {
  const pilot = {
    VERCEL_ENV: "production", VERCEL_PROJECT_ID: "prj_s6ry2nRhUO8Qs87OkKJvgx7nvbRk",
    VERCEL_GIT_REPO_ID: "1178653125", VERCEL_GIT_COMMIT_REF: "main", SHUDDHO_LIVE_PILOT: "ali-free-v1",
    VITE_SUPABASE_URL: "https://cngbbhciurqyxcvfhwsp.supabase.co", VITE_SUPABASE_PUBLISHABLE_KEY: publicKey,
    SHUDDHO_LIVE_PILOT_PUBLISHABLE_KEY: "sb_publishable_isolated_fixture",
    VITE_COWORKER_API_BASE_URL: "/backend", VITE_COWORKER_ENABLED: "false",
  };
  inBuildFixture(directory => {
    const check = overrides => spawnSync(process.execPath, [authCheck], {
      cwd: directory, encoding: "utf8", env: isolatedEnvironment({ ...pilot, ...overrides }),
    });
    assert.equal(check({}).status, 0);
    assert.equal(check({ SHUDDHO_LIVE_PILOT: "" }).status, 0);
    for (const overrides of [
      { SHUDDHO_LIVE_PILOT: "unknown" }, { VERCEL_PROJECT_ID: "other" }, { VERCEL_GIT_REPO_ID: "other" },
      { SHUDDHO_LIVE_PILOT_PUBLISHABLE_KEY: publicKey }, { SHUDDHO_LIVE_PILOT_PUBLISHABLE_KEY: "" },
      { SHUDDHO_LIVE_PILOT_PUBLISHABLE_KEY: "sb_secret_never_print_fixture" },
      { VERCEL_GIT_COMMIT_REF: "feature" }, { VITE_SUPABASE_URL: publicUrl },
      { VITE_COWORKER_API_BASE_URL: "https://other.example" }, { VITE_API_BASE_URL: "https://other.example" },
      { VITE_COWORKER_API_BASE_URL: pilot.VITE_COWORKER_API_BASE_URL + "/untrusted" },
      { VITE_SUPABASE_PUBLISHABLE_KEY: "" }, { VITE_OPENROUTER_API_KEY: "never_print_fixture" },
      { VITE_MICROSOFT_ACTIONS_ENABLED: "true" }, { VITE_ENABLE_LOCAL_FALLBACK: "true" },
    ]) {
      const result = check(overrides);
      assert.equal(result.status, 1, Object.keys(overrides)[0]);
      assert.doesNotMatch(result.stdout + result.stderr, /never_print_fixture/);
    }
  });
});

test("production cannot use the staging issuer, the staging API, or a privileged browser variable by default", () => {
  inBuildFixture(directory => {
    for (const overrides of [
      { VITE_SUPABASE_URL: "https://bsmbvjenpvcyfjzwtuax.supabase.co/" },
      { VITE_COWORKER_API_BASE_URL: "https://shuddho-api-staging.onrender.com" },
      { VITE_API_BASE_URL: "https://shuddho-api-staging.onrender.com/" },
      { VITE_COWORKER_API_BASE_URL: "http://identity.example.test" },
      { VITE_API_BASE_URL: "//outside.example.test" },
      { VITE_SUPABASE_URL: "https://bsmbvjenpvcyfjzwtuax.supabase.co.:8443" },
      ...["GROQ", "OPENROUTER", "GEMINI_FREE", "GEMINI", "GOOGLE", "DEEPSEEK", "XAI", "GROK"]
        .map(provider => ({ ["VITE_" + provider + "_API_KEY"]: "never_print_fixture" })),
      { VITE_SUPABASE_SERVICE_ROLE_KEY: "never_print_fixture" },
      { VITE_SOME_KEY: "a." + Buffer.from(JSON.stringify({ role: "service_role" })).toString("base64url") + ".never_print_fixture" },
      { VITE_SOME_KEY: "sb_secret_never_print_fixture" },
      { VITE_DATABASE_URL: "postgres://never_print_fixture" },
    ]) {
      const result = spawnSync(process.execPath, [authCheck], { cwd: directory, encoding: "utf8",
        env: isolatedEnvironment({ VERCEL_ENV: "production", VITE_SUPABASE_URL: publicUrl, VITE_SUPABASE_PUBLISHABLE_KEY: publicKey, ...overrides }) });
      assert.equal(result.status, 1, Object.keys(overrides)[0]);
      assert.doesNotMatch(result.stdout + result.stderr, /never_print_fixture/);
    }
  });
});
