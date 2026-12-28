function normalizePath(pathname) {
  return String(pathname ?? "/").split(/[?#]/, 1)[0].replace(/\/+$/, "") || "/";
}

export function getStandaloneAppRoute(pathname) {
  const path = normalizePath(pathname);
  if (["/login", "/signin", "/signup", "/verify-email", "/forgot-password", "/reset-password", "/auth/callback"].includes(path)) return "coworker";
  if (["/terms", "/privacy"].includes(path)) return "policy";
  // Provider redirects must return to the Coworker app so its callback
  // handler can validate state and finish the owner-scoped connection.
  if (["/oauth/google/callback", "/oauth/microsoft/callback", "/oauth/linkedin/callback"].includes(path)) return "coworker";
  if (path === "/coworker" || /^\/coworker\/conversations\/[A-Za-z0-9_-]{1,128}$/.test(path) || path === "/fly") return "coworker";
  if (path === "/writing") return "writing";
  if (path === "/workspaces") return "home";
  // Retain the retired Editor compatibility path and each standalone root.
  if (path === "/" || path === "/editor" || path.startsWith("/editor/")) return "default";
  return "not-found";
}

export function getWorkspaceAppRoute(pathname, coworkerEnabled = true) {
  const path = normalizePath(pathname);
  const route = getStandaloneAppRoute(path);
  if (route === "default") return path === "/" && coworkerEnabled ? "coworker" : "home";
  // Public entry is not execution authority: auth and backend capability/cohort
  // checks remain authoritative. Never substitute a draft-only mock for chat.
  return route;
}
