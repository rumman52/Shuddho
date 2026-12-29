import { isLegacyRecovery } from "./location";
import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { publicAuthConfig } from "./public-config.mjs";
export { publicAuthConfig } from "./public-config.mjs";

const clients = new Map<string, SupabaseClient>();

/**
 * One browser client per public project/key pair. Keep Supabase's default
 * storage key so existing Coworker sessions remain available to both apps
 * when they are served from the same origin.
 */
export function getRukhAuthClient(url: string | undefined, key: string | undefined): SupabaseClient | null {
  if (!publicAuthConfig(url, key)) return null;
  const cacheKey = `${url}\u0000${key}`;
  const existing = clients.get(cacheKey);
  if (existing) return existing;
  // Existing reset emails used a fragment. Restrict that handoff to its
  // original screen. New flows exchange a browser-bound code in CoworkerGate,
  // never an arbitrary fragment on a workspace or a connector callback.
  const legacyRecovery = typeof window !== "undefined" && Boolean(window.location) && isLegacyRecovery(window.location);
  const client = createClient(url!, key!, {
    auth: {
      persistSession: true, autoRefreshToken: true,
      flowType: legacyRecovery ? "implicit" : "pkce",
      detectSessionInUrl: legacyRecovery,
      experimental: { appendPkceFlowIdToRedirects: true },
    },
  });
  clients.set(cacheKey, client);
  return client;
}
