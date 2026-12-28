import { publicAuthConfig } from "./public-config.mjs";

const credentials = ["access_token", "refresh_token", "id_token", "provider_token", "provider_refresh_token", "token_hash"];

/** Old reset emails are the only supported implicit handoff. */
export function isLegacyRecovery(location: Pick<Location, "pathname" | "search" | "hash">): boolean {
  if (location.pathname !== "/reset-password") return false;
  const query = new URLSearchParams(location.search);
  const hash = new URLSearchParams(location.hash.slice(1));
  return hash.get("type") === "recovery" && !query.has("code")
    && ["access_token", "refresh_token", "type"].every(key => hash.getAll(key).length === 1 && hash.get(key))
    && !["error", "error_code", "error_description"].some(key => query.has(key) || hash.has(key));
}

/** Run before mounting any of the three apps, including public pages without an auth client. */
export function prepareAuthLocation(project: string | undefined, key: string | undefined) {
  const url = new URL(window.location.href);
  const path = url.pathname.replace(/\/+$/, "");
  const callback = path === "/auth/callback" || path === "/reset-password";
  const connector = /^\/oauth\/(google|microsoft|linkedin)\/callback$/.test(path)
    || (["", "/coworker", "/fly"].includes(path) && url.searchParams.has("state"));
  const hash = new URLSearchParams(url.hash.slice(1));
  if (credentials.some(name => hash.has(name)) && !(isLegacyRecovery(url) && publicAuthConfig(project, key))) {
    url.hash = "";
  }
  for (const name of credentials) if (url.searchParams.has(name)) url.searchParams.delete(name);
  if (!callback && !connector) {
    for (const name of ["code", "sb_flow_id", "error_description"]) {
      if (url.searchParams.has(name)) url.searchParams.delete(name);
    }
  }
  if (url.href !== window.location.href) window.history.replaceState(window.history.state, "", url.href);
}
