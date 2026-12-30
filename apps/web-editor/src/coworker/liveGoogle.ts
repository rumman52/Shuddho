import { authPageUrl, safeAuthReturnTo } from "./authNavigation";

const workspace = "https://rukhai.vercel.app";
const issuer = "https://bsmbvjenpvcyfjzwtuax.supabase.co";
const pending = "rukh.google.return.v1";
const flowPattern = /^[A-Za-z0-9_-]{8,64}$/;

export function usesLiveGoogle(origin: string, project?: string) {
  return origin === workspace && project === issuer;
}

// Supabase checks the whole redirect target. Keep the SDK's PKCE challenge
// and verifier, but carry the public flow identifier and destination in the
// originating tab so the approved /coworker URL has no dynamic parameters.
export function liveGoogleUrl(url: string, flowId: string | null | undefined, destination: string): string {
  const authorize = new URL(url);
  const target = workspace + "/coworker";
  const params = authorize.searchParams;
  if (authorize.origin !== issuer || authorize.pathname !== "/auth/v1/authorize"
    || authorize.username || authorize.password || authorize.hash
    || params.get("provider") !== "google" || !params.get("code_challenge")
    || params.get("code_challenge_method") !== "s256" || !flowId || !flowPattern.test(flowId)
    || params.get("redirect_to") !== target + "?sb_flow_id=" + flowId) {
    throw new Error("Invalid Google authorization request");
  }
  params.set("redirect_to", target);
  window.sessionStorage.setItem(pending, JSON.stringify({
    flowId, destination: safeAuthReturnTo(destination, workspace), expires: Date.now() + 600_000,
  }));
  return authorize.href;
}

export function prepareLiveGoogleReturn(project?: string) {
  const url = new URL(window.location.href);
  const params = url.searchParams;
  if (!usesLiveGoogle(url.origin, project) || url.pathname !== "/coworker"
    || params.has("state") || params.has("sb_flow_id")
    || (!params.has("code") && !params.has("error"))) return;
  try {
    const value = window.sessionStorage.getItem(pending);
    if (!value) return;
    window.sessionStorage.removeItem(pending);
    const { flowId, destination, expires } = JSON.parse(value);
    if (typeof flowId !== "string" || !flowPattern.test(flowId)
      || !Number.isFinite(expires) || expires <= Date.now()) return;
    const callback = new URL(authPageUrl("callback", safeAuthReturnTo(destination, workspace)), workspace);
    if (params.has("error") || params.has("error_code") || params.getAll("code").length !== 1 || !params.get("code")) {
      callback.searchParams.set("error", "access_denied");
    } else {
      callback.searchParams.set("code", params.get("code")!);
      callback.searchParams.set("sb_flow_id", flowId);
    }
    // Local route change only. The existing callback exchanges and scrubs the code.
    window.history.replaceState(window.history.state, "", callback);
  } catch {
    // Without a matching tab, prepareAuthLocation strips unsolicited workspace codes.
  }
}
