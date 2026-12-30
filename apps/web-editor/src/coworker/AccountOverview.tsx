import { useEffect, useState } from "react";
import type { CoworkerClient } from "./client";
import { RukhCompanionMark } from "./CoworkerWelcome";

type Props = { client: CoworkerClient; email: string; signOut: () => Promise<void> };

export default function AccountOverview({ client, email, signOut }: Props) {
  const [profile, setProfile] = useState<{ client: CoworkerClient; name: string | null }>();
  const [revision, setRevision] = useState(0);
  const [leaving, setLeaving] = useState(false);
  const [logoutError, setLogoutError] = useState(false);
  const current = profile?.client === client ? profile.name : undefined;

  useEffect(() => {
    const controller = new AbortController();
    client.me(controller.signal).then(value => {
      if (controller.signal.aborted) return;
      const access = value.access;
      const limited = value.account_only === true && access?.enabled === true &&
        access.can_start_work === false && Array.isArray(access.allowed_reply_modes) &&
        access.allowed_reply_modes.length === 0;
      setProfile({ client, name: limited ? value.workspace_name : null });
    }).catch(() => {
      if (!controller.signal.aborted) setProfile({ client, name: null });
    });
    return () => controller.abort();
  }, [client, revision]);

  async function leave() {
    setLeaving(true);
    setLogoutError(false);
    try { await signOut(); }
    catch { setLogoutError(true); setLeaving(false); }
  }

  return <main className="rukh-login-page" aria-label="Your Rukh account">
    <aside className="rukh-login-story">
      <div className="rukh-login-brand"><RukhCompanionMark /><strong>rukh AI</strong></div>
      <div className="rukh-login-story-copy"><h1>Your account</h1>
        <p>Open Writing to check spelling and edit text locally.</p>
      </div>
    </aside>
    <section className="rukh-login-form-panel">
      <div className="rukh-login-form-content">
        <div className="rukh-login-mobile-brand"><RukhCompanionMark /><strong>rukh AI</strong></div>
        <h2>{current || "Your account"}</h2>
        <p id="rukh-login-description"><bdi>{email}</bdi></p>
        {current === undefined && <p role="status">Checking your profile…</p>}
        {current === null && <div role="alert" className="rukh-login-unavailable">
          <p>We couldn’t load your profile.</p>
          <button type="button" className="cw-text-button" onClick={() => {
            setProfile(undefined); setRevision(value => value + 1);
          }}>Try again</button>
        </div>}
        <p>Chat, Work and automation are unavailable on this release.</p>
        <p><a href="/writing">Open Writing →</a></p>
        {logoutError && <p role="alert">Sign-out failed. Please try again.</p>}
        <button type="button" className="cw-primary rukh-login-submit" disabled={leaving} onClick={leave}>
          {leaving ? "Signing out…" : "Sign out"}
        </button>
      </div>
    </section>
  </main>;
}
