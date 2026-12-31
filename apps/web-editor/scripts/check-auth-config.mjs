import { loadEnv } from "vite";
import { authConfigurationStatus } from "../../../packages/auth/src/public-config.mjs";
import { buildIdentity } from "./build-identity.mjs";
import { livePilotSettings } from "./live-pilot.mjs";

// Use the same mode/files as Vite so .env.production and hosting values agree.
const env = { ...loadEnv("production", process.cwd(), ""), ...process.env };
const stagingIdentity = "https://bsmbvjenpvcyfjzwtuax.supabase.co";
const production = env.VERCEL_ENV === "production";
function hasServiceRole(value) {
  if (!/^[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+$/.test(value)) return false;
  try { return JSON.parse(Buffer.from(value.split(".")[1], "base64url")).role === "service_role"; }
  catch { return false; }
}
const privileged = Object.entries(env).some(([name, value]) => name.startsWith("VITE_") && value && (
  /(?:SERVICE_ROLE|JWT_SECRET|PRIVATE_KEY|DATABASE_URL|(?:DEEPSEEK|XAI|GROK|GROQ|OPENROUTER|GEMINI(?:_FREE)?|GOOGLE)_API_KEY|CLIENT_SECRET|SECRET_KEY)/i.test(name)
  || hasServiceRole(value.trim())
  || /^(?:sb_secret_|postgres(?:ql)?(?:\+psycopg)?:\/\/|-----BEGIN .*PRIVATE KEY)/i.test(value.trim())
));
function validProductionApi(base) {
  if (base === undefined || base === "/backend") return true;
  try {
    const url = new URL(base);
    return url.protocol === "https:" && !url.username && !url.password && !url.search && !url.hash
      && url.hostname.replace(/\.$/, "") !== "shuddho-api-staging.onrender.com";
  } catch { return false; }
}
const { configured, required, invalid } = authConfigurationStatus(env);
livePilotSettings(process.env, env);
if (invalid) {
  console.error("Invalid public authentication configuration. Set both VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY to valid public settings, or clear both for a deliberate anonymous build. Never put service secrets in VITE_ variables.");
  process.exitCode = 1;
} else if (privileged) {
  console.error("Privileged settings must stay on the server. Remove them from VITE_ variables and rotate exposed credentials.");
  process.exitCode = 1;
} else if (production && ((configured && new URL(env.VITE_SUPABASE_URL).hostname.replace(/\.$/, "") === new URL(stagingIdentity).hostname) ||
    ![env.VITE_API_BASE_URL, env.VITE_COWORKER_API_BASE_URL].every(validProductionApi))) {
  console.error("Production requires separate identity and API settings. Use /backend or an approved HTTPS API.");
  process.exitCode = 1;
} else if (required && !configured) {
  console.error("Authentication configuration is required for this deployment. Set VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY in the intended hosting environment, then rebuild. Use only the public publishable/anon key; never a service secret.");
  process.exitCode = 1;
} else if (!configured) {
  console.warn("Account access is unavailable in this build: public authentication settings are missing or invalid.");
}

// Only the dedicated staging configuration invokes this check. Match the
// trusted issuer and API origin in scripts/staging_prerequisite_preflight.py
// and scripts/staging_day2_execution.py. Do not log environment values.
if (process.argv.includes("--staging")) {
  const identity = buildIdentity();
  if (identity.environment !== "preview" || !/^[a-f0-9]{40}$/.test(identity.sourceRevision) ||
      !configured || env.VITE_SUPABASE_URL !== stagingIdentity ||
      (env.VITE_ACCOUNT_ONLY ?? "false") !== "false" ||
      (env.VITE_COWORKER_ENABLED ?? "true") !== "true" || (env.VITE_USE_GATEWAY ?? "true") !== "true" ||
      (env.VITE_API_BASE_URL ?? "/backend") !== "/backend" ||
      (env.VITE_COWORKER_API_BASE_URL ?? "/backend") !== "/backend" ||
      (env.VITE_COWORKER_APP_URL ?? "/coworker") !== "/coworker" ||
      (env.VITE_EDITOR_APP_URL ?? "/writing") !== "/writing" ||
      (env.VITE_COMPETITION_DEMO_MODE ?? "false") !== "false" ||
      (env.VITE_ENABLE_LOCAL_FALLBACK ?? "false") !== "false") {
    console.error("Staging requires a preview build with a full revision from the build process, staging Supabase, same-origin routes and live service settings.");
    process.exitCode = 1;
  }
}
