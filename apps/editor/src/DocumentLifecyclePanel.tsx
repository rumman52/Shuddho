import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { type CoworkerClient, type SourceDocument, WorkspaceError } from "../../web-editor/src/coworker/client";

export type DocumentLifecycleSupport = { versions: boolean; trash: boolean };

type Props = {
  mode: "history" | "trash";
  client: CoworkerClient | null;
  support: DocumentLifecycleSupport | null;
  supportError: string;
  documents: SourceDocument[];
  selectedDocumentId: string;
  onSelectDocument: (id: string) => void;
  canStartWork: boolean;
  revision: number;
  onChanged: (message: string) => void;
  onRetry: () => void;
  signInUrl?: string;
};

function dateLabel(value?: string | null) {
  if (!value) return "Date unavailable";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Date unavailable" : date.toLocaleString();
}

function available(source: SourceDocument, now = Date.now()) {
  return source.restorable === true && source.state === "uploaded" && Boolean(source.version_id)
    && Boolean(source.expires_at && new Date(source.expires_at).getTime() > now);
}

export default function DocumentLifecyclePanel({ mode, client, support, supportError, documents, selectedDocumentId,
  onSelectDocument, canStartWork, revision, onChanged, onRetry, signInUrl = "/login?returnTo=%2Fwriting" }: Props) {
  const [items, setItems] = useState<SourceDocument[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");
  const [preview, setPreview] = useState<{ title: string; text: string } | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [now, setNow] = useState(Date.now);
  const operation = useRef<AbortController | null>(null);
  const attempt = useRef<{ fingerprint: string; key: string } | null>(null);
  const enabled = mode === "history" ? support?.versions : support?.trash;
  const current = items.find(item => item.current_version);

  useEffect(() => {
    if (mode === "history" && (!selectedDocumentId || !documents.some(item => item.id === selectedDocumentId))) {
      onSelectDocument(documents[0]?.id ?? "");
    }
  }, [mode, documents, selectedDocumentId, onSelectDocument]);

  useLayoutEffect(() => {
    const cancel = () => {
      if (!operation.current) return;
      operation.current.abort(); operation.current = null; setBusy("");
      setMessage("The action was interrupted. Refresh to check the current document state before retrying.");
    };
    window.addEventListener("pagehide", cancel);
    window.addEventListener("popstate", cancel);
    return () => {
      operation.current?.abort(); operation.current = null;
      window.removeEventListener("pagehide", cancel);
      window.removeEventListener("popstate", cancel);
    };
  }, [client, mode, selectedDocumentId]);

  useEffect(() => {
    const nextExpiry = Math.min(...items.map(item => Date.parse(item.expires_at ?? ""))
      .filter(expiry => Number.isFinite(expiry) && expiry > Date.now()));
    if (!Number.isFinite(nextExpiry)) return;
    const timer = setTimeout(() => setNow(Date.now()), Math.min(2147483647, Math.max(1, nextExpiry - Date.now() + 1)));
    return () => clearTimeout(timer);
  }, [items, now]);

  useEffect(() => {
    setItems([]); setError(""); setPreview(null); setMessage(""); setBusy("");
    if (!client || !enabled || (mode === "history" && !selectedDocumentId)) { setLoading(false); return; }
    const controller = new AbortController();
    setLoading(true);
    const read = mode === "history"
      ? client.documentVersions(selectedDocumentId, controller.signal).then(result => result.versions)
      : client.trashedDocuments(controller.signal).then(result => result.documents);
    read.then(result => { if (!controller.signal.aborted) setItems(result); })
      .catch(cause => { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "Your documents could not be loaded."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [client, mode, enabled, selectedDocumentId, revision, refresh]);

  async function run(source: SourceDocument, action: "preview" | "download" | "restore") {
    if (!client || operation.current || busy) return;
    if (!available(source)) { setNow(Date.now()); setError("This version is no longer available within its retention window. Refresh to see the current document state."); return; }
    if (action === "restore" && mode === "history") {
      if (!canStartWork || !current?.version_id || current.version_id === source.version_id) return;
      if (!available(current)) { setNow(Date.now()); setError("The current document version is no longer available. Refresh its history before trying another action."); return; }
    }
    if (action === "restore" && !window.confirm(mode === "history"
      ? `Restore version ${source.version ?? ""} of ${source.filename} as a new version? Your current version stays in history. Retained files keep their existing expiry.`
      : `Restore ${source.filename} to Documents? Its existing expiry will stay the same.`)) return;
    const request = new AbortController();
    operation.current = request;
    const isCurrent = () => operation.current === request && !request.signal.aborted;
    setBusy(`${source.version_id}:${action}`); setError(""); setMessage(""); setPreview(null);
    try {
      if (action === "preview") {
        const text = await client.readTextDocumentVersion(source, request.signal);
        if (isCurrent()) setPreview({ title: `${source.filename} · Version ${source.version ?? ""}`, text });
      } else if (action === "download") {
        await client.downloadDocumentVersion(source, request.signal);
        if (isCurrent()) setMessage(`Download started for ${source.filename}, version ${source.version ?? ""}.`);
      } else {
        const fingerprint = JSON.stringify({ mode, id: source.id, version: source.version_id,
          expected: mode === "history" ? current?.version_id : source.version_id, revision: source.revision });
        if (attempt.current?.fingerprint !== fingerprint) attempt.current = { fingerprint, key: crypto.randomUUID() };
        const result = mode === "history"
          ? await client.restoreDocumentVersion(source.id, source.version_id!, current!.version_id!, attempt.current.key, request.signal)
          : await client.restoreTrashedDocument(source, attempt.current.key, request.signal);
        if (!isCurrent()) return;
        attempt.current = null;
        const text = mode === "history" ? `Restored ${result.filename} as version ${result.version ?? ""}.`
          : `Restored ${result.filename} to Documents.`;
        setMessage(text);
        onChanged(text);
      }
    } catch (cause) {
      if (isCurrent()) {
        const conflict = cause instanceof WorkspaceError && cause.status === 409;
        if (conflict) attempt.current = null;
        setError(cause instanceof Error ? cause.message : "This document action could not be completed.");
      }
    } finally {
      if (isCurrent()) { operation.current = null; setBusy(""); }
    }
  }

  if (!client) return <div className="rukh-document-empty-state">
    <h2>Sign in to view {mode === "history" ? "version history" : "Trash"}</h2>
    <p>Your saved documents belong to your private workspace.</p>
    <a className="rukh-document-button rukh-document-button--primary" href={signInUrl}>Sign in</a>
  </div>;
  if (!support) return <div className="rukh-document-empty-state">
    <p role={supportError ? "alert" : "status"}>{supportError || "Checking document availability…"}</p>
    {supportError && <button className="rukh-document-button rukh-document-button--secondary" onClick={onRetry}>Try again</button>}
  </div>;
  if (!enabled) return <div className="rukh-document-empty-state">
    <h2>{mode === "history" ? "Version history" : "Trash"} is not enabled for this workspace</h2>
    <p>This workspace needs the document history and Trash service to be enabled before these actions are available.</p>
    <button className="rukh-document-button rukh-document-button--secondary" onClick={onRetry}>Check availability again</button>
  </div>;

  return <section className="rukh-lifecycle" aria-label={mode === "history" ? "Document version history" : "Trashed documents"}>
    <div className="rukh-lifecycle-toolbar">
      {mode === "history" && <label>Document
        <select value={selectedDocumentId} onChange={event => onSelectDocument(event.target.value)} disabled={Boolean(busy) || !documents.length}>
          {!documents.length && <option value="">No saved documents</option>}
          {documents.map(item => <option key={item.id} value={item.id}>{item.filename}</option>)}
        </select>
      </label>}
      <button type="button" className="rukh-document-button rukh-document-button--secondary" disabled={loading || Boolean(busy)} onClick={() => setRefresh(value => value + 1)}>Refresh</button>
    </div>
    <p className="rukh-lifecycle-retention">Files are available only within their existing retention window. Moving a file to Trash or restoring an earlier version does not extend its expiry.</p>
    {mode === "history" && !canStartWork && <p role="status">You can view available history. Restoring a version requires verified paid access.</p>}
    {mode === "history" && current && !available(current, now) && <p role="status">The current version is no longer available. Earlier retained versions can still be previewed and downloaded; restoring into this document is unavailable.</p>}
    {error && <p className="rukh-documents-message rukh-documents-message--error" role="alert">{error}</p>}
    {message && <p className="rukh-documents-message" role="status">{message}</p>}
    {loading ? <p role="status">Loading {mode === "history" ? "versions" : "Trash"}…</p> : items.length ? <ul className="rukh-lifecycle-list">
      {items.map(source => {
        const canRead = available(source, now);
        const canPreview = canRead && source.filename.toLowerCase().endsWith(".txt") && (!source.kind || source.kind === "txt") && source.byte_size <= 1024 * 1024;
        return <li className="rukh-lifecycle-item" key={source.version_id ?? source.id}>
          <div className="rukh-lifecycle-detail">
            <h2>{mode === "history" ? `Version ${source.version ?? ""}` : source.filename}
              {mode === "history" && source.current_version && <span className="rukh-lifecycle-badge">Current</span>}</h2>
            <p>{mode === "history" ? "Saved " : "Moved to Trash "}{dateLabel(mode === "history" ? source.created_at : source.trashed_at)}</p>
            <p>{Math.ceil(source.byte_size / 1024)} KB · {canRead ? `Available until ${dateLabel(source.expires_at)}`
              : source.state === "awaiting_upload" ? "Upload incomplete" : "No longer available"}</p>
          </div>
          <div className="rukh-lifecycle-actions">
            {mode === "history" && canPreview && <button type="button" disabled={Boolean(busy)} onClick={() => void run(source, "preview")}>Preview version {source.version}</button>}
            {mode === "history" && <button type="button" disabled={Boolean(busy) || !canRead} onClick={() => void run(source, "download")}>Download version {source.version}</button>}
            {(mode === "trash" || !source.current_version) && <button type="button" className="rukh-document-button--primary"
              disabled={Boolean(busy) || !canRead || (mode === "history" && (!canStartWork || !current || !available(current, now)))}
              onClick={() => void run(source, "restore")}>{busy === `${source.version_id}:restore` ? "Restoring…" : mode === "history" ? `Restore version ${source.version}` : `Restore ${source.filename}`}</button>}
          </div>
        </li>;
      })}
    </ul> : !error && <div className="rukh-document-empty-state">
      <h2>{mode === "history" ? "No versions to show" : "Trash is empty"}</h2>
      <p>{mode === "history" ? "Select a saved document. Opening a text file and choosing Save new version adds its next revision here." : "Documents you move to Trash will appear here while their saved content is retained."}</p>
    </div>}
    {preview && <section className="rukh-version-preview" aria-label="Version preview">
      <header><h2>{preview.title}</h2><button type="button" onClick={() => setPreview(null)}>Close preview</button></header>
      <pre>{preview.text || "This version is empty."}</pre>
    </section>}
  </section>;
}
