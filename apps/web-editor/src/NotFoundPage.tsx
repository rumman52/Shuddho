import { RukhCompanionMark } from "./coworker/CoworkerWelcome";
import "./policy-page.css";

export default function NotFoundPage() {
  return <main className="rukh-policy-page" aria-labelledby="rukh-not-found-title">
    <a className="rukh-policy-brand" href="/coworker"><RukhCompanionMark /><strong>Rukh AI</strong></a>
    <section>
      <p className="rukh-policy-kicker">404</p>
      <h1 id="rukh-not-found-title">Page not found</h1>
      <p>This address does not match a Rukh page. Choose a workspace or sign in to continue.</p>
      <a className="rukh-policy-primary" href="/coworker">Open Coworker</a>
      <nav aria-label="Available destinations">
        <a href="/writing">Writing Assistant</a>
        <a href="/workspaces">All workspaces</a>
        <a href="/login">Sign in</a>
      </nav>
    </section>
  </main>;
}
