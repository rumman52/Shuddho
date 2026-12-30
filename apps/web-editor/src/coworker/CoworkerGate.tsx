import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { type Session } from "@supabase/supabase-js";
import { isLegacyRecovery } from "@rukh/auth/location";
import { getRukhAuthClient } from "@rukh/auth";
import { liveGoogleUrl, usesLiveGoogle } from "./liveGoogle";
import { RukhCompanionMark } from "./CoworkerWelcome";
import CoworkerEntry from "./CoworkerEntry";
import CoworkerWorkspace from "./CoworkerWorkspace";
import { CoworkerClient } from "./client";
import { authFailureCode, authFailureMessage } from "./authFeedback";
import { authCallbackError, authDestination, authModeFromPath, authPageUrl, safeAuthReturnTo, type AuthMode } from "./authNavigation";

const ENTRY_DRAFT_STORAGE_KEY = "rukh-coworker-entry-draft:v1";
const RESEND_DELAY_MS = 60_000;
type AuthOutcome = { kind: "signup" | "reset"; email: string } | { kind: "password-saved" | "link-error" };

function browserLocation() {
  return typeof window === "undefined"
    ? { pathname: "/", search: "", hash: "", origin: "https://rukh.invalid" }
    : { pathname: String(window.location?.pathname ?? "/"), search: String(window.location?.search ?? ""), hash: String(window.location?.hash ?? ""), origin: window.location.origin };
}

function PasswordEye({ visible }: { visible: boolean }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" />{visible && <path d="m3 3 18 18" />}</svg>;
}

export type CoworkerGateProps = { authClientFactory?: typeof getRukhAuthClient };

export default function CoworkerGate({ authClientFactory = getRukhAuthClient }: CoworkerGateProps = {}) {
  const auth = useMemo(
    () => authClientFactory(import.meta.env.VITE_SUPABASE_URL, import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY),
    [authClientFactory],
  );
  const [{ initialMode, initialCallbackError, initialDestination, codeCallback, legacyRecovery }] = useState(() => {
    const { pathname, search, hash, origin } = browserLocation();
    const initialMode = authModeFromPath(pathname);
    const initialCallbackError = authCallbackError(pathname, search, hash);
    const callbackPath = pathname.replace(/\/+$/, "") === "/auth/callback" || initialMode === "recovery";
    return {
      initialMode, initialCallbackError, legacyRecovery: isLegacyRecovery({ pathname, search, hash }),
      initialDestination: authDestination(pathname, search, origin),
      codeCallback: callbackPath && !initialCallbackError && new URLSearchParams(search).has("code"),
    };
  });
  const [destination, setDestination] = useState(initialDestination);
  const exchange = useRef<Promise<boolean> | null>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const destinationRef = useRef(destination);
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(Boolean(auth));
  const [mode, setMode] = useState<AuthMode>(initialMode ?? "signin");
  const modeRef = useRef<AuthMode>(initialMode ?? "signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(initialCallbackError ?? "");
  const [notice, setNotice] = useState("");
  const [outcome, setOutcome] = useState<AuthOutcome | null>(initialCallbackError && initialMode !== "signin" ? { kind: "link-error" } : null);
  const [recoveryReady, setRecoveryReady] = useState(false);
  const recoveryReadyRef = useRef(false);
  const [resendAfter, setResendAfter] = useState(0);
  const resendAfterRef = useRef(0);
  const [remainingSeconds, setRemainingSeconds] = useState(0);
  const [draft, setDraft] = useState(() => {
    try { return typeof window === "undefined" ? "" : window.sessionStorage.getItem(ENTRY_DRAFT_STORAGE_KEY) ?? ""; }
    catch { return ""; }
  });
  const draftOwner = useRef<string | null>(null);
  const operation = useRef(0);
  const operationPending = useRef(false);
  const mounted = useRef(true);
  const [entryError, setEntryError] = useState("");
  const [authOpen, setAuthOpen] = useState(Boolean(initialMode || initialCallbackError));
  const [redirecting, setRedirecting] = useState(false);
  const activeAuthFlow = useRef(Boolean(initialMode));
  const destinationPath = destination.split("?", 1)[0];
  const flyIntent = destinationPath === "/fly";
  const projectsIntent = !flyIntent && new URLSearchParams(destination.split("?")[1] ?? "").get("view") === "projects";
  const destinationName = flyIntent ? "Fly" : destinationPath === "/writing" ? "Writing Assistant" : projectsIntent ? "Projects" : "Coworker";

  function invalidateOperation() {
    operation.current++;
    operationPending.current = false;
    setBusy(false);
  }
  function clearPasswords() { setPassword(""); setConfirmation(""); setShowPassword(false); }
  function acceptSession(next: Session | null) {
    const owner = next?.user.id ?? null;
    if (draftOwner.current !== owner) {
      invalidateOperation();
      if (draftOwner.current) { setDraft(""); setEmail(""); }
      if (recoveryReadyRef.current) {
        recoveryReadyRef.current = false;
        setRecoveryReady(false);
        setOutcome({ kind: "link-error" });
      }
      clearPasswords();
    }
    draftOwner.current = owner;
    setSession(next);
  }
  function rememberDestination() {
    const location = browserLocation();
    const next = authDestination(location.pathname, location.search, location.origin);
    destinationRef.current = next;
    setDestination(next);
    return next;
  }
  function returnToWorkspace(next: Session) {
    const location = browserLocation();
    const conversationPath = /^\/coworker\/conversations\/[A-Za-z0-9_-]{1,128}\/?$/.test(location.pathname);
    if (activeAuthFlow.current || authModeFromPath(location.pathname) || conversationPath) {
      const target = safeAuthReturnTo(conversationPath ? location.pathname + location.search : destinationRef.current, location.origin);
      if (legacyRecovery || target.split("?", 1)[0] === "/writing" || target.split("?", 1)[0] === "/workspaces") {
        setRedirecting(true);
        window.location.replace(target);
        return;
      }
      window.history?.replaceState({}, "", target);
    }
    activeAuthFlow.current = false;
    modeRef.current = "signin";
    recoveryReadyRef.current = false;
    setRecoveryReady(false);
    setMode("signin");
    setAuthOpen(false);
    setOutcome(null);
    setError("");
    setNotice("");
    setEntryError("");
    acceptSession(next);
  }
  const authReturnUrl = () => new URL(authPageUrl("callback", destinationRef.current), browserLocation().origin).href;
  const recoveryReturnUrl = () => new URL(authPageUrl("recovery", destinationRef.current), browserLocation().origin).href;

  const client = useMemo(() => auth && session ? new CoworkerClient(
    import.meta.env.VITE_COWORKER_API_BASE_URL ?? (import.meta.env.DEV ? "http://127.0.0.1:8000" : "/backend"),
    async () => {
      const current = (await auth.auth.getSession()).data.session;
      return current?.user.id === session.user.id ? current.access_token : null;
    },
  ) : null, [auth, session?.user.id]);

  useEffect(() => {
    mounted.current = true;
    if (initialCallbackError || (!auth && codeCallback)) {
      window.history?.replaceState({}, "", authPageUrl(initialMode ?? "signin", destinationRef.current));
    }
    return () => { mounted.current = false; operation.current++; operationPending.current = false; };
  }, []);
  useEffect(() => {
    if (!resendAfter) { setRemainingSeconds(0); return; }
    let timer: ReturnType<typeof setTimeout>;
    const update = () => {
      const remaining = Math.max(0, Math.ceil((resendAfter - Date.now()) / 1000));
      setRemainingSeconds(remaining);
      if (remaining) timer = setTimeout(update, 1000);
    };
    update();
    return () => clearTimeout(timer);
  }, [resendAfter]);
  useEffect(() => {
    if (!auth) { setLoading(false); return; }
    let alive = true;
    let observedSession = false;
    // Preserve the single SDK client and subscription. StrictMode can replay
    // effects, but a provider code can only be redeemed once. Never store it.
    if (codeCallback && !exchange.current) {
      const query = new URLSearchParams(browserLocation().search);
      const code = query.get("code");
      const flowId = query.get("sb_flow_id");
      window.history.replaceState({}, "", authPageUrl(initialMode ?? "signin", destinationRef.current));
      exchange.current = code && query.getAll("code").length === 1 && query.getAll("sb_flow_id").length <= 1
        ? auth.auth.exchangeCodeForSession(code, flowId === null ? undefined : { flowId })
          .then(({ data, error }) => !error && Boolean(data.session)).catch(() => false)
        : Promise.resolve(false);
    }
    if (exchange.current) {
      exchange.current.then(ok => {
        if (!alive || observedSession || ok) return;
        setLoading(false);
        setError("This link could not be verified. Use the browser where you started, or request a new link.");
        if (initialMode === "recovery") setOutcome({ kind: "link-error" });
      });
    } else auth.auth.getSession().then(({ data, error: failure }) => {
      if (!alive || observedSession) return;
      acceptSession(failure ? null : data.session);
      setLoading(false);
      if (failure) {
        setError("Your account link or session could not be restored. Sign in again or request a new link.");
        if (initialMode === "recovery") setOutcome({ kind: "link-error" });
        else setEntryError("Please sign in again to open your workspace.");
      } else if (data.session && modeRef.current !== "recovery" && !initialCallbackError) {
        returnToWorkspace(data.session);
      }
    }).catch(() => {
      if (alive && !observedSession) {
        setLoading(false);
        setEntryError("Sign-in could not be reached. Please try again.");
        setError("Sign-in could not be reached. Please try again.");
      }
    }).finally(() => {
      // The SDK clears valid implicit fragments. Also clear rejected legacy links.
      if (alive && legacyRecovery && isLegacyRecovery(window.location)) {
        window.history.replaceState({}, "", authPageUrl("recovery", destinationRef.current));
      }
    });
    const { data } = auth.auth.onAuthStateChange((event, next) => {
      if (!alive || (codeCallback && event === "INITIAL_SESSION")) return;
      observedSession = true;
      acceptSession(next);
      setLoading(false);
      if (event === "PASSWORD_RECOVERY" && next && modeRef.current === "recovery") {
        invalidateOperation();
        modeRef.current = "recovery";
        recoveryReadyRef.current = true;
        activeAuthFlow.current = true;
        setRecoveryReady(true);
        setMode("recovery");
        setOutcome(null);
        setError("");
        setNotice("");
        clearPasswords();
        setAuthOpen(true);
      } else if (event === "SIGNED_OUT") {
        rememberDestination();
        invalidateOperation();
        recoveryReadyRef.current = false;
        setRecoveryReady(false);
        clearPasswords();
        if (modeRef.current === "recovery") setOutcome({ kind: "link-error" });
      } else if (next && modeRef.current !== "recovery" && !(initialCallbackError && event === "INITIAL_SESSION")) {
        returnToWorkspace(next);
      }
    });
    return () => { alive = false; data.subscription.unsubscribe(); };
  }, [auth]);

  // Keep supported explicit workspace views available after authentication.
  useEffect(() => {
    const params = new URLSearchParams(browserLocation().search);
    if (!loading && auth && !session && params.has("view") && modeRef.current !== "recovery") setAuthOpen(true);
  }, [auth, loading, session?.user.id]);

  useEffect(() => {
    try {
      if (draft && !session) window.sessionStorage.setItem(ENTRY_DRAFT_STORAGE_KEY, draft);
      else window.sessionStorage.removeItem(ENTRY_DRAFT_STORAGE_KEY);
    } catch { /* Session storage is optional; the in-memory draft remains available. */ }
  }, [draft, session?.user.id]);

  useEffect(() => {
    if (!authOpen) return;
    titleRef.current?.focus({ preventScroll: true });
  }, [authOpen, loading, mode, outcome]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    function restorePage() {
      const next = authModeFromPath(browserLocation().pathname);
      if (!next && !authOpen && !activeAuthFlow.current) return;
      rememberDestination();
      if (session && next && next !== "recovery") {
        returnToWorkspace(session);
        return;
      }
      invalidateOperation();
      clearPasswords();
      recoveryReadyRef.current = false;
      setRecoveryReady(false);
      setOutcome(null);
      setNotice("");
      setError("");
      setEntryError("");
      modeRef.current = next ?? "signin";
      setMode(modeRef.current);
      activeAuthFlow.current = Boolean(next);
      setAuthOpen(Boolean(next));
    }
    window.addEventListener?.("popstate", restorePage);
    return () => window.removeEventListener?.("popstate", restorePage);
  }, [authOpen, session]);

  function changeMode(next: AuthMode) {
    invalidateOperation();
    modeRef.current = next;
    recoveryReadyRef.current = false;
    setRecoveryReady(false);
    setMode(next);
    clearPasswords();
    setError("");
    setNotice("");
    setOutcome(null);
    setAuthOpen(true);
    activeAuthFlow.current = true;
    const path = authPageUrl(next, destinationRef.current);
    if (legacyRecovery) { window.location.replace(path); return; }
    if (path !== browserLocation().pathname + browserLocation().search) window.history?.pushState({}, "", path);
  }
  function openAuth(next: AuthMode = "signin") {
    rememberDestination();
    if (!auth && !authModeFromPath(browserLocation().pathname)) {
      const projects = new URLSearchParams(browserLocation().search).get("view") === "projects";
      setEntryError(projects
        ? "Account access is not configured for this deployment. Your projects remain private."
        : "Sign-in is not configured for this deployment. Your draft has not been sent.");
      if (next === "signin" && projects) return;
    }
    changeMode(next);
  }
  function requestFirstMessage() {
    if (!draft.trim() || loading) return;
    if (!auth) { setEntryError("Sign-in is not configured for this deployment. Your draft has not been sent."); return; }
    openAuth();
  }
  function closeAuth() {
    if (busy || modeRef.current === "recovery") return;
    invalidateOperation();
    const target = destinationRef.current;
    if (authModeFromPath(browserLocation().pathname)) {
      if (target.split("?", 1)[0] === "/writing" || target.split("?", 1)[0] === "/workspaces") {
        window.location.assign(target);
        return;
      }
      window.history?.replaceState({}, "", target);
    }
    activeAuthFlow.current = false;
    setAuthOpen(false);
    clearPasswords();
    setError("");
    setNotice("");
    setOutcome(null);
    modeRef.current = "signin";
    setMode("signin");
  }
  function startOperation() {
    if (!auth || loading || operationPending.current) return null;
    operationPending.current = true;
    const id = ++operation.current;
    setBusy(true);
    setError("");
    setNotice("");
    return id;
  }
  function isCurrent(id: number) { return mounted.current && id === operation.current; }
  function endOperation(id: number) {
    if (isCurrent(id)) { operationPending.current = false; setBusy(false); }
  }
  function startCooldown() {
    const until = Date.now() + RESEND_DELAY_MS;
    resendAfterRef.current = until;
    setResendAfter(until);
    setRemainingSeconds(Math.ceil(RESEND_DELAY_MS / 1000));
  }
  async function signInWithGoogle() {
    const id = startOperation();
    if (id === null || !auth) return;
    try {
      const { origin } = browserLocation();
      const live = usesLiveGoogle(origin, import.meta.env.VITE_SUPABASE_URL);
      const { data, error } = await auth.auth.signInWithOAuth({
        provider: "google",
        options: live ? { redirectTo: origin + "/coworker", skipBrowserRedirect: true } : { redirectTo: authReturnUrl() },
      });
      if (error) throw error;
      if (live && isCurrent(id)) window.location.assign(liveGoogleUrl(data.url, data.flowId, destinationRef.current));
    } catch (failure) {
      if (isCurrent(id)) setError("Google sign-in could not start. Try again or use email.");
    } finally { endOperation(id); }
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!auth || loading || operationPending.current) return;
    if (mode === "recovery" && !recoveryReadyRef.current) { setOutcome({ kind: "link-error" }); return; }
    if ((mode === "signup" || mode === "recovery") && password !== confirmation) { setError("The passwords do not match. Enter the same password twice."); return; }
    if ((mode === "signup" || mode === "recovery") && (password.length < 12 || password.length > 128)) { setError("Use a password between 12 and 128 characters."); return; }
    if (mode !== "recovery" && !email.trim()) { setError("Enter your email address."); return; }
    if ((mode === "confirm" || mode === "reset") && Date.now() < resendAfterRef.current) return;
    const id = startOperation();
    if (id === null) return;
    const submittedMode = mode;
    const submittedEmail = email.trim().toLowerCase();
    if (submittedMode === "reset" || submittedMode === "confirm") startCooldown();
    try {
      if (submittedMode === "reset") {
        const { error } = await auth.auth.resetPasswordForEmail(submittedEmail, { redirectTo: recoveryReturnUrl() });
        if (error) throw error;
        if (isCurrent(id)) { setOutcome({ kind: "reset", email: submittedEmail }); startCooldown(); }
      } else if (submittedMode === "recovery") {
        const { error } = await auth.auth.updateUser({ password });
        if (error) throw error;
        if (isCurrent(id)) {
          clearPasswords();
          recoveryReadyRef.current = false;
          setRecoveryReady(false);
          setOutcome({ kind: "password-saved" });
          setNotice("Your password has been updated.");
        }
      } else if (submittedMode === "confirm") {
        const { error } = await auth.auth.resend({ type: "signup", email: submittedEmail, options: { emailRedirectTo: authReturnUrl() } });
        if (error) throw error;
        if (isCurrent(id)) { setOutcome({ kind: "signup", email: submittedEmail }); startCooldown(); }
      } else if (submittedMode === "signup") {
        const { error, data } = await auth.auth.signUp({ email: submittedEmail, password, options: { emailRedirectTo: authReturnUrl() } });
        if (error) throw error;
        if (isCurrent(id)) {
          clearPasswords();
          if (data.session) returnToWorkspace(data.session);
          else { setOutcome({ kind: "signup", email: submittedEmail }); startCooldown(); }
        }
      } else {
        const { error, data } = await auth.auth.signInWithPassword({ email: submittedEmail, password });
        if (error) throw error;
        if (isCurrent(id) && data?.session) returnToWorkspace(data.session);
        else if (isCurrent(id)) { clearPasswords(); setError("Sign-in could not finish. Please try again."); }
      }
    } catch (failure) {
      if (isCurrent(id)) {
        clearPasswords();
        const code = authFailureCode(failure);
        if ((submittedMode === "signup" || submittedMode === "confirm") &&
            ["user_already_exists", "email_exists", "user_not_found"].includes(code)) {
          setOutcome({ kind: "signup", email: submittedEmail });
          startCooldown();
          return;
        }
        if (submittedMode === "reset" && code === "user_not_found") {
          setOutcome({ kind: "reset", email: submittedEmail });
          return;
        }
        setError(authFailureMessage(failure));
        if (code === "email_not_confirmed" || (submittedMode === "recovery" && ["otp_expired", "session_not_found", "refresh_token_not_found"].includes(code))) {
          recoveryReadyRef.current = false;
          setRecoveryReady(false);
          setOutcome({ kind: "link-error" });
        }
      }
    } finally { endOperation(id); }
  }
  async function resend() {
    if (!outcome || (outcome.kind !== "signup" && outcome.kind !== "reset") || Date.now() < resendAfterRef.current) return;
    const id = startOperation();
    if (id === null || !auth) return;
    try {
      const { error } = outcome.kind === "signup"
        ? await auth.auth.resend({ type: "signup", email: outcome.email, options: { emailRedirectTo: authReturnUrl() } })
        : await auth.auth.resetPasswordForEmail(outcome.email, { redirectTo: recoveryReturnUrl() });
      if (error) throw error;
      if (isCurrent(id)) { startCooldown(); setNotice("A new link has been requested. Check your inbox and spam folder."); }
    } catch (failure) {
      if (isCurrent(id)) {
        startCooldown();
        if (["user_already_exists", "email_exists", "user_not_found"].includes(authFailureCode(failure))) {
          setNotice("If your account is eligible, check your inbox and spam folder.");
        } else setError(authFailureMessage(failure));
      }
    } finally { endOperation(id); }
  }

  if (loading && authOpen) return <p className="cw-loading" role="status">Checking your account…</p>;
  if (redirecting) return <p className="cw-loading" role="status">Opening your workspace…</p>;
  if (session && client && mode !== "recovery" && !authOpen) {
    return <CoworkerWorkspace key={session.user.id} client={client} email={session.user.email ?? "Your account"}
      initialDraft={draft} onInitialDraftChange={setDraft}
      signOut={async () => {
        const id = operation.current;
        const { error } = await auth!.auth.signOut({ scope: "local" });
        // Auth events may establish a newer session before this request settles.
        // Only its original owner scope may apply the fallback local cleanup.
        if (!isCurrent(id)) return;
        if (error) throw new Error("Sign-out could not finish. Check your connection and try again.");
        rememberDestination();
        acceptSession(null);
        setNotice(""); setEntryError(""); setAuthOpen(false);
      }} />;
  }

  if (authOpen) {
    const blockedRecovery = mode === "recovery" && !loading && !recoveryReady && outcome?.kind !== "password-saved";
    const linkError = outcome?.kind === "link-error" || blockedRecovery;
    const emailSent = outcome?.kind === "signup" || outcome?.kind === "reset";
    const title = emailSent ? "Check your inbox" : linkError ? "Let’s get you a new link" : outcome?.kind === "password-saved" ? "Password updated"
      : mode === "signup" ? "Create your account" : mode === "reset" ? "Reset your password" : mode === "recovery" ? "Choose a new password" : mode === "confirm" ? "Confirm your email" : "Welcome back";
    const description = emailSent ? (outcome.kind === "signup" ? "If your address is eligible, follow the confirmation link in this browser to finish creating your account." : "If this address has an account, a password reset link is on its way.")
      : linkError ? "Account links can expire or be used only once. Request a fresh link below."
      : outcome?.kind === "password-saved" ? "Your account is ready. Continue to your workspace."
      : mode === "signup" ? `Create an account to open ${destinationName === "Coworker" ? "your personal AI workspace" : destinationName}.`
      : mode === "reset" ? "Enter your email and we will send you a password reset link."
      : mode === "recovery" ? "Choose a new password for your Rukh account."
      : mode === "confirm" ? "Enter the email you used to sign up and request a new confirmation link."
      : `Sign in to ${destinationName === "Coworker" ? "your AI coworker" : "open " + destinationName}.`;
    const unavailable = !auth || loading || busy;
    return <main className="rukh-login-page" aria-label="Rukh AI account access">
      <aside className="rukh-login-story">
        <div className="rukh-login-brand"><RukhCompanionMark /><strong>rukh AI</strong></div>
        <div className="rukh-login-story-copy">
          <h1>A little less busy.<br />A lot more possible.</h1>
          <p>Your ideas, your projects, your AI coworker. One calm place to move things forward.</p>
          <section><h2>One conversation. Real progress.</h2><p>Start with a message. Rukh helps you plan, create, and follow through — with you in control.</p></section>
        </div>
        <p className="rukh-login-story-footer">Designed around the way you work.</p>
      </aside>
      <section className="rukh-login-form-panel">
        {mode !== "recovery" && <button type="button" className="rukh-login-back" disabled={busy} onClick={closeAuth}>← Back to {destinationName}</button>}
        <div className="rukh-login-form-content">
          <div className="rukh-login-mobile-brand"><RukhCompanionMark /><strong>rukh AI</strong></div>
          <h2 ref={titleRef} id="rukh-login-title" tabIndex={-1}>{title}</h2>
          <p id="rukh-login-description">{description}</p>
          {!auth && <div className="rukh-login-unavailable" role="alert"><strong>Account access is temporarily unavailable.</strong><p>Sign-in is not configured for this deployment. Your information has not been sent. You can return to the workspace and try again later.</p></div>}
          {emailSent && <section className="rukh-login-confirmation" aria-label="Email link requested">
            <p>Check <strong><bdi>{outcome.email}</bdi></strong> and your spam folder.</p>
            <button type="button" className="cw-primary rukh-login-submit" onClick={() => void resend()} disabled={unavailable || remainingSeconds > 0}>{busy ? "Requesting…" : remainingSeconds > 0 ? `Resend email in ${remainingSeconds}s` : "Resend email"}</button>
            <button type="button" className="rukh-login-text-action" disabled={busy} onClick={() => changeMode(outcome.kind === "signup" ? "confirm" : "reset")}>Use a different email</button>
            <button type="button" className="rukh-login-text-action" disabled={busy} onClick={() => changeMode("signin")}>Back to sign in</button>
          </section>}
          {linkError && <section className="rukh-login-confirmation" aria-label="Account link recovery">
            <button type="button" className="cw-primary rukh-login-submit" disabled={busy} onClick={() => changeMode("reset")}>Request a new reset link</button>
            <button type="button" className="rukh-login-text-action" disabled={busy} onClick={() => changeMode("confirm")}>Resend confirmation email</button>
            <button type="button" className="rukh-login-text-action" disabled={busy} onClick={() => changeMode("signin")}>Back to sign in</button>
          </section>}
          {outcome?.kind === "password-saved" && <button type="button" className="cw-primary rukh-login-submit" onClick={() => session ? returnToWorkspace(session) : changeMode("signin")}>Continue to {session ? destinationName : "sign in"}</button>}
          {!outcome && !blockedRecovery && <>
            {(mode === "signin" || mode === "signup") && <>
              <button type="button" className="rukh-login-google" disabled={unavailable} onClick={() => void signInWithGoogle()}>
                <svg className="rukh-google-mark" viewBox="0 0 48 48" aria-hidden="true"><path fill="#4285F4" d="M43.6 24.5c0-1.4-.1-2.7-.4-4H24v7.5h11a9.4 9.4 0 0 1-4.1 6.2v5h6.6c3.9-3.6 6.1-8.9 6.1-14.7Z"/><path fill="#34A853" d="M24 44c5.5 0 10.1-1.8 13.5-4.8l-6.6-5c-1.8 1.2-4 2-6.9 2-5.3 0-9.8-3.6-11.4-8.4H5.8v5.2C9.2 39.6 16 44 24 44Z"/><path fill="#FBBC05" d="M12.6 27.8a12 12 0 0 1 0-7.6V15H5.8a20 20 0 0 0 0 18l6.8-5.2Z"/><path fill="#EA4335" d="M24 11.8c3 0 5.6 1 7.7 3l5.8-5.8C34 5.7 29.5 4 24 4 16 4 9.2 8.4 5.8 15l6.8 5.2c1.6-4.8 6.1-8.4 11.4-8.4Z"/></svg> Continue with Google
              </button>
              <div className="rukh-login-divider"><span>or use email</span></div>
            </>}
            <form aria-label="Account access" aria-describedby="rukh-login-description" aria-busy={busy} onSubmit={submit}>
              {mode !== "recovery" && <label htmlFor="rukh-login-email">Email address<input id="rukh-login-email" type="email" autoComplete="email" placeholder="you@example.com" required maxLength={254} value={email} onChange={event => setEmail(event.target.value)} disabled={busy || !auth} /></label>}
              {(mode === "signin" || mode === "signup" || mode === "recovery") && <div className="rukh-login-password-group">
                <label htmlFor="rukh-login-password">{mode === "recovery" ? "New password" : "Password"}</label>
                <span className="rukh-login-password-field">
                  <input id="rukh-login-password" type={showPassword ? "text" : "password"} autoComplete={mode === "signin" ? "current-password" : "new-password"} placeholder={mode === "signin" ? "Enter your password" : "Choose a password"} minLength={mode === "signin" ? 1 : 12} required maxLength={128} value={password} onChange={event => setPassword(event.target.value)} disabled={busy || !auth} aria-describedby={mode === "signin" ? undefined : "rukh-password-guidance"} />
                  <button type="button" aria-label={showPassword ? "Hide password" : "Show password"} aria-pressed={showPassword} disabled={busy} onClick={() => setShowPassword(value => !value)}><PasswordEye visible={showPassword} /></button>
                </span>
                {mode !== "signin" && <small id="rukh-password-guidance">Use at least 12 characters.</small>}
              </div>}
              {(mode === "signup" || mode === "recovery") && <label htmlFor="rukh-login-confirmation">Confirm password<input id="rukh-login-confirmation" type={showPassword ? "text" : "password"} autoComplete="new-password" placeholder="Enter your password again" required minLength={12} maxLength={128} value={confirmation} onChange={event => setConfirmation(event.target.value)} disabled={busy || !auth} /></label>}
              <button className="cw-primary rukh-login-submit" aria-label={mode === "signin" ? "Sign in" : mode === "signup" ? "Create account" : mode === "reset" ? "Send reset link" : mode === "confirm" ? "Resend confirmation email" : "Save password"} disabled={unavailable || (mode === "recovery" && !recoveryReady) || ((mode === "confirm" || mode === "reset") && remainingSeconds > 0)} type="submit">
                {busy ? "Please wait…" : mode === "signup" ? "Create account" : mode === "reset" ? remainingSeconds > 0 ? `Send link in ${remainingSeconds}s` : "Send reset link" : mode === "confirm" ? remainingSeconds > 0 ? `Resend email in ${remainingSeconds}s` : "Resend confirmation email" : mode === "recovery" ? "Save password" : "Sign in →"}
              </button>
            </form>
            {mode !== "recovery" && <div className="rukh-login-links">
              <button type="button" disabled={busy} onClick={() => changeMode(mode === "reset" || mode === "confirm" ? "signin" : "reset")}>{mode === "reset" || mode === "confirm" ? "Back to sign in" : "Forgot password?"}</button>
              <button type="button" disabled={busy} onClick={() => changeMode(mode === "signup" ? "signin" : "signup")}>{mode === "signup" ? "Already have an account? Sign in" : "New here? Create an account"}</button>
            </div>}
          </>}
          {error && <p className="cw-error" role="alert">{error}</p>}
          {notice && <p className="cw-notice" role="status">{notice}</p>}
          <p className="rukh-login-legal">Read our <a href="/terms">Terms</a> and <a href="/privacy">Privacy Policy</a>.</p>
        </div>
      </section>
    </main>;
  }

  return <CoworkerEntry authConfigured={Boolean(auth)} loading={loading} draft={draft} error={entryError}
    onDraftChange={value => { setDraft(value); setEntryError(""); }} onSubmit={requestFirstMessage}
    onOpenSignIn={() => openAuth()} onOpenSignUp={() => openAuth("signup")}
    workspaceIntent={flyIntent ? "fly" : projectsIntent ? "projects" : "coworker"} />;
}
