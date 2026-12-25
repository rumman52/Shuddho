import { loadEnv } from "vite";
import { authConfigurationStatus } from "../../../packages/auth/src/public-config.mjs";

// Use the same mode/files as Vite so .env.production and hosting values agree.
const env = { ...loadEnv("production", process.cwd(), ""), ...process.env };
const { configured, required, invalid } = authConfigurationStatus(env);
if (invalid) {
  console.error("Invalid public authentication configuration. Set both VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY to valid public settings, or clear both for a deliberate anonymous build. Never put service secrets in VITE_ variables.");
  process.exitCode = 1;
} else if (required && !configured) {
  console.error("Authentication configuration is required for this deployment. Set VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY in the intended hosting environment, then rebuild. Use only the public publishable/anon key; never a service secret.");
  process.exitCode = 1;
} else if (!configured) {
  console.warn("Account access is unavailable in this build: public authentication settings are missing or invalid.");
}
