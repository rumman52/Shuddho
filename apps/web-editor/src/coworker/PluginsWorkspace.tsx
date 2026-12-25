import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { CoworkerClient, type ConnectedAccount } from "./client";
import NavigationIcon from "./WorkspaceNavigationIcon";
import { hasPendingGoogleCallback } from "./googleCallback";
import { hasPendingMicrosoftCallback } from "./microsoftCallback";
import { hasPendingLinkedInCallback } from "./linkedinCallback";
import { githubSetupHref, type PluginConnectionFocus } from "./pluginNavigation";
import "./plugins-workspace.css";

type CatalogItem = {
  name: string;
  icon: string;
  description: string;
  details: string;
  featured: boolean;
} & (
  | { kind: "connection"; provider: PluginConnectionFocus["provider"]; capability: PluginConnectionFocus["capability"] }
  | { kind: "fly"; provider: "github" }
  | { kind: "unavailable"; provider: "notion" | "slack" }
);

const catalog: CatalogItem[] = [
  { name: "Google Drive", provider: "google", capability: "drive", icon: "folder", description: "Share documents after your review.", details: "Share a prepared document with the exact recipients you approve. This connection does not browse or search your Drive.", kind: "connection", featured: true },
  { name: "GitHub", provider: "github", icon: "terminal", description: "Bring repository files into Fly.", details: "Connect a GitHub App installation to a Fly project, choose a repository you can access, and import selected source files. Repository setup and access are managed in Fly.", kind: "fly", featured: true },
  { name: "Google Calendar", provider: "google", capability: "calendar", icon: "calendar", description: "Make room for what matters.", details: "Prepare an event in your primary calendar, review its guests and timing, then approve it. Reading calendar context requires a separate connection and grant.", kind: "connection", featured: true },
  { name: "Gmail", provider: "google", capability: "email", icon: "file-text", description: "Draft and review your messages.", details: "Connect Gmail to send messages you explicitly approve. Reading mail context requires a separate connection and grant.", kind: "connection", featured: true },
  { name: "Notion", provider: "notion", icon: "file-text", description: "Keep knowledge close to the work.", details: "A direct Notion connection is not available yet. To work with content now, upload an exported PDF or text document in Files. Uploaded files do not sync back to Notion.", kind: "unavailable", featured: true },
  { name: "Slack", provider: "slack", icon: "chat", description: "Turn team updates into next steps.", details: "A direct Slack connection is not available yet. You can add the relevant conversation text as a document in Files. This does not read live channels or send Slack messages.", kind: "unavailable", featured: true },
  { name: "Microsoft 365", provider: "microsoft", capability: "email", icon: "grid", description: "Connect Outlook and calendar actions.", details: "Connect Microsoft Mail or Calendar, then review and approve each message or event. Mail and calendar permissions are managed separately.", kind: "connection", featured: false },
  { name: "LinkedIn", provider: "linkedin", capability: "social", icon: "globe", description: "Prepare posts for explicit approval.", details: "Connect your personal LinkedIn member account to publish public text posts you approve. This connection does not read your feed or manage company pages.", kind: "connection", featured: false },
];

const failureMessage = (failure: unknown, fallback: string) => failure instanceof Error ? failure.message : fallback;

export default function PluginsWorkspace({ client, children, openForReview = false }: {
  client: CoworkerClient;
  openForReview?: boolean;
  children: (onConnectionsChanged: (value: ConnectedAccount[]) => void, connectionFocus: PluginConnectionFocus | null) => ReactNode;
}) {
  const [connections, setConnections] = useState<ConnectedAccount[]>([]);
  const [enabled, setEnabled] = useState(false);
  const [socialEnabled, setSocialEnabled] = useState(false);
  const [documentSharingEnabled, setDocumentSharingEnabled] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [connectionAttempt, setConnectionAttempt] = useState(0);
  const [githubEnabled, setGitHubEnabled] = useState<boolean | null>(null);
  const [githubError, setGitHubError] = useState("");
  const [githubAttempt, setGitHubAttempt] = useState(0);
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState("");
  const [connectionFocus, setConnectionFocus] = useState<PluginConnectionFocus | null>(null);
  const management = useRef<HTMLDetailsElement>(null);
  const detail = useRef<HTMLElement>(null);
  const cards = useRef<Record<string, HTMLButtonElement | null>>({});
  const id = useId();
  const managementId = `${id}-connections`;
  const detailId = `${id}-plugin-detail`;
  const selectedItem = catalog.find(item => item.name === selected);
  const [showManagementOnMount] = useState(() =>
    openForReview || hasPendingGoogleCallback() || hasPendingMicrosoftCallback() || hasPendingLinkedInCallback());

  useEffect(() => {
    // Open once for OAuth returns and explicit reviews, while preserving the
    // user's ability to close the native disclosure afterwards.
    if (showManagementOnMount && management.current) management.current.open = true;
  }, [showManagementOnMount]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    setConnections([]);
    setEnabled(false);
    setSocialEnabled(false);
    setDocumentSharingEnabled(false);
    void (async () => {
      try {
        const value = await client.connections(controller.signal);
        if (controller.signal.aborted) return;
        setConnections(value.connections);
        setEnabled(value.enabled);
        setSocialEnabled(value.social_publishing_enabled);
        setDocumentSharingEnabled(value.document_sharing_enabled);
      } catch (failure) {
        if (!controller.signal.aborted) setError(failureMessage(failure, "Connections could not be loaded."));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [client, connectionAttempt]);

  useEffect(() => {
    const controller = new AbortController();
    setGitHubEnabled(null);
    setGitHubError("");
    void (async () => {
      try {
        const value = await client.githubStatus(controller.signal);
        if (!controller.signal.aborted) setGitHubEnabled(value.enabled);
      } catch (failure) {
        if (!controller.signal.aborted) setGitHubError(failureMessage(failure, "GitHub availability could not be checked."));
      }
    })();
    return () => controller.abort();
  }, [client, githubAttempt]);

  useEffect(() => {
    if (selectedItem && selectedItem.kind !== "connection") {
      detail.current?.scrollIntoView({ block: "nearest" });
      detail.current?.focus({ preventScroll: true });
    }
  }, [selectedItem]);

  function openConnectionControls(item: Extract<CatalogItem, { kind: "connection" }>) {
    if (management.current) {
      management.current.open = true;
      management.current.scrollIntoView({ block: "start" });
    }
    setConnectionFocus(current => ({ provider: item.provider, capability: item.capability, request: (current?.request ?? 0) + 1 }));
  }

  function select(item: CatalogItem) {
    setSelected(item.name);
    if (item.kind === "connection") openConnectionControls(item);
    else if (selected === item.name) {
      detail.current?.scrollIntoView({ block: "nearest" });
      detail.current?.focus({ preventScroll: true });
    }
  }

  function available(item: Extract<CatalogItem, { kind: "connection" }>) {
    return enabled
      && (item.provider !== "microsoft" || import.meta.env.VITE_MICROSOFT_ACTIONS_ENABLED === "true")
      && (item.provider !== "linkedin" || socialEnabled)
      && (item.capability !== "drive" || documentSharingEnabled);
  }

  function status(item: CatalogItem): string {
    if (item.kind === "unavailable") return "Not available yet";
    if (item.kind === "fly") return githubError ? "Status unavailable" : githubEnabled === null ? "Checking…" : githubEnabled ? "Available in Fly" : "Unavailable in this workspace";
    if (loading) return "Checking…";
    if (error) return "Status unavailable";
    if (connections.some(value => value.provider === item.provider && value.capability === item.capability && value.active)) return "Connected";
    return available(item) ? "Not connected" : "Unavailable in this workspace";
  }

  const query = search.trim().toLocaleLowerCase();
  const filtered = catalog.filter(item => `${item.name} ${item.description}`.toLocaleLowerCase().includes(query));
  const primary = query ? filtered : filtered.filter(item => item.featured);
  const additional = query ? [] : filtered.filter(item => !item.featured);
  const card = (item: CatalogItem) => <button type="button" key={item.name} ref={node => { cards.current[item.name] = node; }} className="rukh-project-card"
    aria-pressed={selected === item.name} aria-controls={item.kind === "connection" ? managementId : selected === item.name ? detailId : undefined} onClick={() => select(item)}>
    <span className="rukh-welcome-icon"><NavigationIcon name={item.icon} /></span><strong>{item.name}</strong><p>{item.description}</p><small>{status(item)}</small>
  </button>;

  return <section className="rukh-designed-page" aria-label="Plugins">
    <header className="rukh-page-heading"><div><h1>Plugins</h1><p>Connect the tools you already use. You stay in control.</p></div></header>
    {error && <div className="rukh-plugin-status-error"><p className="cw-error" role="alert">{error}</p><button className="cw-secondary" type="button" onClick={() => setConnectionAttempt(value => value + 1)}>Retry connections</button></div>}
    {githubError && <div className="rukh-plugin-status-error"><p className="cw-error" role="alert">GitHub availability: {githubError}</p><button className="cw-secondary" type="button" onClick={() => setGitHubAttempt(value => value + 1)}>Retry GitHub status</button></div>}
    <label className="rukh-page-search"><NavigationIcon name="search" /><input type="search" aria-label="Search plugins" placeholder="Search plugins…" value={search} onChange={event => setSearch(event.target.value)} /></label>
    {loading && <p role="status">Loading connections…</p>}
    {filtered.length === 0 ? <div className="rukh-plugin-empty" role="status"><h2>No plugins found</h2><p>Try another name, or browse all integrations.</p><button className="cw-secondary" type="button" onClick={() => setSearch("")}>Clear search</button></div> : <>
      <div className="rukh-project-grid">{primary.map(card)}</div>
      {additional.length > 0 && <details className="rukh-plugin-additional"><summary>More integrations</summary><div className="rukh-project-grid">{additional.map(card)}</div></details>}
    </>}
    {selectedItem && <section ref={detail} id={detailId} className="rukh-plugin-detail" aria-label={`${selectedItem.name} details`} tabIndex={-1}>
      <h2>{selectedItem.name}</h2><p>{selectedItem.details}</p>
      {selectedItem.kind === "connection" && <>
        <p>{!loading && !error && !available(selectedItem) ? "New connections for this integration are not enabled in this workspace. You can still review existing connections below." : "Choose Connect in the controls below to review permissions. Each external action still needs your approval."}</p>
        <div className="rukh-plugin-detail-actions"><button className="cw-secondary" type="button" onClick={() => openConnectionControls(selectedItem)}>Manage {selectedItem.name} connection</button></div>
      </>}
      {selectedItem.kind === "fly" && <>
        {githubEnabled === false && <p>GitHub App access is not configured in this workspace. Fly shows its availability and project setup requirements.</p>}
        <div className="rukh-plugin-detail-actions"><a className="cw-primary" href={githubSetupHref(typeof window === "undefined" ? "" : window.location.search)}>Open GitHub setup in Fly</a></div>
      </>}
      {selectedItem.kind === "unavailable" && <div className="rukh-plugin-detail-actions"><a className="cw-secondary" href="/coworker?view=library">Open Files</a></div>}
      <button className="cw-text-button" type="button" onClick={() => { cards.current[selected]?.focus({ preventScroll: true }); setSelected(""); }}>Close details</button>
    </section>}
    <details ref={management} id={managementId} className="rukh-plugin-management"><summary>Connections, permissions &amp; approvals</summary>{children(setConnections, connectionFocus)}</details>
  </section>;
}
