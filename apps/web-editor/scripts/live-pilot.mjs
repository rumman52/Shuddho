import { publicAuthConfig } from "../../../packages/auth/src/public-config.mjs";

// Only the hosting environment can opt in. The normal production identity,
// key and gateway stay in Vercel and are validated separately by preflight.
export function livePilotSettings(host, env) {
  if (!host.SHUDDHO_LIVE_PILOT) return {};
  const url = "https://bsmbvjenpvcyfjzwtuax.supabase.co";
  const key = host.SHUDDHO_LIVE_PILOT_PUBLISHABLE_KEY;
  if (host.SHUDDHO_LIVE_PILOT !== "ali-free-v1" || host.VERCEL_ENV !== "production"
      || host.VERCEL_PROJECT_ID !== "prj_s6ry2nRhUO8Qs87OkKJvgx7nvbRk"
      || host.VERCEL_GIT_REPO_ID !== "1178653125" || host.VERCEL_GIT_COMMIT_REF !== "main"
      || env.VITE_SUPABASE_URL !== "https://cngbbhciurqyxcvfhwsp.supabase.co"
      || !publicAuthConfig(env.VITE_SUPABASE_URL, env.VITE_SUPABASE_PUBLISHABLE_KEY)
      || env.VITE_COWORKER_API_BASE_URL !== "/backend" || (env.VITE_API_BASE_URL ?? "/backend") !== "/backend"
      || (env.VITE_ENABLE_LOCAL_FALLBACK ?? "false") !== "false"
      || (env.VITE_COMPETITION_DEMO_MODE ?? "false") !== "false"
      || (env.VITE_MICROSOFT_ACTIONS_ENABLED ?? "false") !== "false"
      || !key?.startsWith("sb_publishable_") || !publicAuthConfig(url, key)
      || key === env.VITE_SUPABASE_PUBLISHABLE_KEY) {
    throw new Error("The temporary live workspace requires the approved project, public identity and API settings.");
  }
  return {
    VITE_SUPABASE_URL: url,
    VITE_SUPABASE_PUBLISHABLE_KEY: key,
    VITE_COWORKER_API_BASE_URL: "https://shuddho-api-staging.onrender.com",
  };
}
