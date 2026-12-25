import { getRukhAuthClient } from "@rukh/auth";

type AuthSessionClient = { auth: { getSession(): Promise<{ data: { session: { access_token: string } | null } }> } };

// Reuse the signed-in Rukh account only for the configured backend. A Writing
// debug/localStorage URL is never an authority to receive the account token.
export async function writingAuthHeaders(
  base: string,
  source: string,
  initial: HeadersInit = {},
  authFactory: () => AuthSessionClient | null = () => getRukhAuthClient(
    import.meta.env.VITE_SUPABASE_URL, import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
  ),
): Promise<Headers> {
  const headers = new Headers(initial);
  if (source !== "environment" && source !== "same_origin_proxy") return headers;
  if (base !== "" && base !== "/backend") {
    try {
      const endpoint = new URL(base);
      if (endpoint.username || endpoint.password || endpoint.search || endpoint.hash ||
          (endpoint.protocol !== "https:" && !(endpoint.protocol === "http:" &&
            ["localhost", "127.0.0.1", "[::1]"].includes(endpoint.hostname)))) return headers;
    } catch { return headers; }
  }
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const auth = authFactory();
    if (!auth) return headers;
    // An unavailable identity service must not stall deterministic Writing.
    const session = await Promise.race([
      auth.auth.getSession(),
      new Promise<null>(resolve => { timer = setTimeout(() => resolve(null), 1500); }),
    ]);
    if (session?.data.session?.access_token) headers.set("Authorization", "Bearer " + session.data.session.access_token);
  } catch { /* Local Writing remains available; paid endpoints authorize server-side. */ }
  finally { if (timer) clearTimeout(timer); }
  return headers;
}
