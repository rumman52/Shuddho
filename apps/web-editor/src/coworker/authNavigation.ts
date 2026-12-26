export type AuthMode = "signin" | "signup" | "reset" | "recovery" | "confirm";

const authPaths: Record<string, AuthMode> = {
  "/login": "signin", "/signin": "signin", "/signup": "signup",
  "/forgot-password": "reset", "/reset-password": "recovery",
  "/verify-email": "confirm", "/auth/callback": "signin",
};
const views = new Set([
  "home", "conversations", "projects", "library", "settings", "agent", "goals",
  "automations", "browser", "drafts", "actions", "sandbox", "transactions", "negotiations",
]);
const referenceKeys = ["conversation", "project", "artifact_id", "task", "task_id", "run", "run_id"];

export function authModeFromPath(pathname: string): AuthMode | null {
  return authPaths[String(pathname).split(/[?#]/, 1)[0].replace(/\/+$/, "")] ?? null;
}

/** Only app destinations and their public resource references survive an auth round trip. */
export function safeAuthReturnTo(candidate: string | null | undefined, origin: string, fallback = "/coworker"): string {
  const safeFallback = fallback === "/fly" || fallback === "/writing" || fallback === "/workspaces" ? fallback : "/coworker";
  if (!candidate || candidate.length > 2048 || /[\u0000-\u0020\u007f\\]/.test(candidate) || candidate.startsWith("//")) return safeFallback;
  try {
    const target = new URL(candidate, origin);
    if (target.origin !== new URL(origin).origin || target.username || target.password) return safeFallback;
    const path = target.pathname.replace(/\/+$/, "") || "/";
    const conversationPath = /^\/coworker\/conversations\/([A-Za-z0-9_-]{1,128})$/.exec(path);
    if (!["/", "/coworker", "/fly", "/writing", "/workspaces"].includes(path)
      && !conversationPath) return safeFallback;
    const params = new URLSearchParams();
    const requestedView = target.searchParams.get("view");
    const aliases: Record<string, string> = { home: "conversations", plugins: "actions", approvals: "actions", files: "drafts", fly: "sandbox" };
    const view = requestedView ? aliases[requestedView] ?? requestedView : null;
    if (view && views.has(view)) params.set("view", view);
    for (const key of referenceKeys) {
      const value = key === "conversation" && conversationPath ? conversationPath[1] : target.searchParams.get(key);
      if (value && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(value)) params.set(key, value);
    }
    if (path === "/fly" && target.searchParams.get("setup") === "github") params.set("setup", "github");
    return (path === "/" || conversationPath ? "/coworker" : path) + (params.size ? `?${params}` : "");
  } catch { return safeFallback; }
}

export function authDestination(pathname: string, search: string, origin: string): string {
  const requested = new URLSearchParams(search).get("returnTo");
  return safeAuthReturnTo(requested ?? (pathname + search), origin);
}

export function authPageUrl(mode: AuthMode | "callback", returnTo = "/coworker"): string {
  const path = { callback: "/auth/callback", signin: "/login", signup: "/signup", reset: "/forgot-password", recovery: "/reset-password", confirm: "/verify-email" }[mode];
  const safe = safeAuthReturnTo(returnTo, "https://rukh.invalid");
  return safe === "/coworker" ? path : `${path}?${new URLSearchParams({ returnTo: safe })}`;
}

/** Provider errors are rendered as fixed copy, never copied from untrusted URL text. */
export function authCallbackError(pathname: string, search: string, hash: string): string | null {
  if (pathname.startsWith("/oauth/")) return null; // Workspace connector callbacks have their own handlers.
  const query = new URLSearchParams(search);
  const fragment = new URLSearchParams(hash.replace(/^#/, ""));
  const code = query.get("error_code") ?? fragment.get("error_code");
  const error = query.get("error") ?? fragment.get("error");
  if (!code && !error && !query.has("error_description") && !fragment.has("error_description")) return null;
  if (error === "access_denied" && !code && pathname.startsWith("/auth/callback")) {
    return "Sign-in was cancelled. Try again or use email.";
  }
  return code === "otp_expired" || error === "access_denied"
    ? "This account link is invalid or has expired. Request a new link to continue."
    : "Sign-in could not finish. Try again or request a new account link.";
}
