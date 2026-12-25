/** Accept only public browser identity settings. Never include their values in diagnostics. */
export function publicAuthConfig(url, key) {
  if (!url || !key || !url.startsWith("https://") || /\s/.test(key) || key.startsWith("sb_secret_")) return false;
  try {
    const endpoint = new URL(url);
    if (endpoint.username || endpoint.password || endpoint.search || endpoint.hash || endpoint.pathname !== "/") return false;
    if (key.startsWith("sb_publishable_")) return key.length > "sb_publishable_".length;
    const payload = JSON.parse(atob(key.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    return payload.role === "anon";
  } catch { return false; }
}

export function authConfigurationStatus(env) {
  const configured = publicAuthConfig(env.VITE_SUPABASE_URL, env.VITE_SUPABASE_PUBLISHABLE_KEY);
  const supplied = Boolean(env.VITE_SUPABASE_URL || env.VITE_SUPABASE_PUBLISHABLE_KEY);
  const required = env.VITE_REQUIRE_AUTH_CONFIG === "true"
    || (env.VERCEL_ENV === "production" && env.VITE_COWORKER_ENABLED !== "false");
  return { configured, required, invalid: supplied && !configured };
}
