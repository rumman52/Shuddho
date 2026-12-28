import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { loadEnv } from "vite";
import { publicAuthConfig } from "../../../packages/auth/src/public-config.mjs";
import { buildIdentity } from "./build-identity.mjs";

const env = { ...loadEnv("production", process.cwd(), ""), ...process.env };
const identity = buildIdentity();

const manifest = {
  schema_version: 1,
  app: "shuddho-web-editor",
  source_revision: identity.sourceRevision,
  coworker_enabled: env.VITE_COWORKER_ENABLED !== "false",
  microsoft_actions_enabled: env.VITE_MICROSOFT_ACTIONS_ENABLED === "true",
  auth_configured: publicAuthConfig(env.VITE_SUPABASE_URL, env.VITE_SUPABASE_PUBLISHABLE_KEY),
};

const outdir = join(process.cwd(), "dist");
await mkdir(outdir, { recursive: true });
await writeFile(
  join(outdir, "shuddho-rollout-manifest.json"),
  JSON.stringify(manifest, null, 2) + "\n",
  "utf8",
);
