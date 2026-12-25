import { RukhCompanionMark } from "./coworker/CoworkerWelcome";
import { policyDestination } from "./lib/policyDestination";
import "./policy-page.css";

export default function PolicyPage({ kind }: { kind: "terms" | "privacy" }) {
  const title = kind === "terms" ? "Terms of Service" : "Privacy Policy";
  const destination = policyDestination(kind === "terms" ? import.meta.env.VITE_TERMS_URL : import.meta.env.VITE_PRIVACY_URL);
  return <main className="rukh-policy-page">
    <a className="rukh-policy-brand" href="/coworker"><RukhCompanionMark /><strong>Rukh AI</strong></a>
    <section aria-labelledby="policy-title">
      <p className="rukh-policy-kicker">ACCOUNT INFORMATION</p>
      <h1 id="policy-title">{title}</h1>
      {destination ? <>
        <p>Read the published {title} for this service.</p>
        <a className="rukh-policy-primary" href={destination} rel="noreferrer">Read {title}<span aria-hidden="true"> ↗</span></a>
      </> : <div role="status">
        <h2>This policy is not available yet</h2>
        <p>The service has not provided a published {title} for this deployment. Please check back before relying on any policy terms.</p>
      </div>}
      <nav aria-label="Policy navigation">
        <a href="/login">Back to sign in</a>
        <a href={kind === "terms" ? "/privacy" : "/terms"}>{kind === "terms" ? "Privacy Policy" : "Terms of Service"}</a>
      </nav>
    </section>
  </main>;
}
