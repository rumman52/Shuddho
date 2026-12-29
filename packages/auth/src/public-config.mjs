/** Accept only public browser identity settings. Never include their values in diagnostics. */
export function publicAuthConfig(url, key) {
  if (typeof url !== "string" || typeof key !== "string" || !url.startsWith("https://") ||
      /[\s\\?#]/.test(url) || /\s/.test(key) || key.startsWith("sb_secret_")) return false;
  try {
    const endpoint = new URL(url);
    if ((url !== endpoint.origin && url !== endpoint.origin + "/") || endpoint.username || endpoint.password || endpoint.search || endpoint.hash || endpoint.pathname !== "/") return false;
    if (key.startsWith("sb_publishable_")) return /^sb_publishable_[A-Za-z0-9_-]+$/.test(key);
    if (!/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(key)) return false;
    const payload = JSON.parse(atob(key.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    // A legacy anon JWT may also carry its project reference. This is a
    // build-time consistency check only. Supabase authenticates the key.
    return payload.role === "anon" && (!payload.ref || !endpoint.hostname.endsWith(".supabase.co")
      || endpoint.hostname === payload.ref + ".supabase.co");
  } catch { return false; }
}

export function authConfigurationStatus(env) {
  const configured = publicAuthConfig(env.VITE_SUPABASE_URL, env.VITE_SUPABASE_PUBLISHABLE_KEY);
  const supplied = Boolean(env.VITE_SUPABASE_URL || env.VITE_SUPABASE_PUBLISHABLE_KEY);
  const required = env.VITE_REQUIRE_AUTH_CONFIG === "true"
    || (env.VERCEL_ENV === "production" && env.VITE_COWORKER_ENABLED !== "false");
  return { configured, required, invalid: supplied && !configured };
}
