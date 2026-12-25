const LOCAL_DRAFT_KEY = "rukh-editor-local-draft:v1";
const LOCAL_DRAFT_MAX_BYTES = 1024 * 1024;
// A one-byte control character can expand to six JSON characters (\u0000).
const LOCAL_DRAFT_MAX_SERIALIZED_CHARS = LOCAL_DRAFT_MAX_BYTES * 6 + JSON.stringify({ version: 1, text: "" }).length;

export function readLocalEditorDraft(storage) {
  const raw = storage.getItem(LOCAL_DRAFT_KEY);
  if (!raw || raw.length > LOCAL_DRAFT_MAX_SERIALIZED_CHARS) return null;
  let value;
  try { value = JSON.parse(raw); } catch { return null; }
  if (!value || value.version !== 1 || typeof value.text !== "string"
    || Object.keys(value).some(key => key !== "version" && key !== "text")
    || new TextEncoder().encode(value.text).byteLength > LOCAL_DRAFT_MAX_BYTES) return null;
  return value.text;
}

export function writeLocalEditorDraft(storage, text) {
  if (typeof text !== "string" || new TextEncoder().encode(text).byteLength > LOCAL_DRAFT_MAX_BYTES) {
    throw new Error("The local draft is too large to preserve in this tab.");
  }
  if (!text.trim()) { clearLocalEditorDraft(storage); return; }
  // Local recovery never contains workspace IDs, saved-copy claims or tokens.
  storage.setItem(LOCAL_DRAFT_KEY, JSON.stringify({ version: 1, text }));
}

export function clearLocalEditorDraft(storage) {
  storage.removeItem(LOCAL_DRAFT_KEY);
}

export function editorDraftStorageKey(userId) {
  return `rukh-editor-draft:${userId}`;
}

export function readEditorDraft(storage, userId) {
  try {
    const raw = storage.getItem(editorDraftStorageKey(userId));
    if (!raw) return null;
    const value = JSON.parse(raw);
    if (!value || typeof value !== "object" || typeof value.text !== "string") return null;
    return {
      text: value.text,
      openedArtifact: typeof value.openedArtifact === "string" ? value.openedArtifact : "",
      openedArtifactId: typeof value.openedArtifactId === "string" ? value.openedArtifactId : "",
      originConversationId: typeof value.originConversationId === "string" ? value.originConversationId : null,
      originProjectId: typeof value.originProjectId === "string" ? value.originProjectId : null,
      originArtifactId: typeof value.originArtifactId === "string" ? value.originArtifactId : null,
      savedDocumentId: typeof value.savedDocumentId === "string" ? value.savedDocumentId : null,
      savedVersionId: typeof value.savedVersionId === "string" ? value.savedVersionId : null,
      savedSha256: typeof value.savedSha256 === "string" ? value.savedSha256 : null,
      savedDocumentName: typeof value.savedDocumentName === "string" ? value.savedDocumentName : "",
      ...(value.versionTarget && typeof value.versionTarget.documentId === "string"
        && typeof value.versionTarget.versionId === "string" && typeof value.versionTarget.filename === "string"
        ? { versionTarget: { documentId: value.versionTarget.documentId, versionId: value.versionTarget.versionId, filename: value.versionTarget.filename } } : {}),
    };
  } catch {
    return null;
  }
}

export function writeEditorDraft(storage, userId, record) {
  if (!record.text.trim()) {
    storage.removeItem(editorDraftStorageKey(userId));
    return;
  }
  storage.setItem(editorDraftStorageKey(userId), JSON.stringify(record));
}

export function clearEditorDraft(storage, userId) {
  storage.removeItem(editorDraftStorageKey(userId));
}

export async function sha256Hex(text, cryptoProvider = globalThis.crypto) {
  if (!cryptoProvider?.subtle) throw new Error("Secure SHA-256 is unavailable in this browser context.");
  const digest = await cryptoProvider.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
}

async function supportsDocumentMetadata(client) {
  if (typeof client.runtimeManifest !== "function") return false;
  let runtime;
  try { runtime = await client.runtimeManifest(); }
  catch (error) {
    if (error?.status === 404) return false; // Older APIs can still save through their complete manifest.
    throw error;
  }
  if (runtime?.editor_route_support?.document_metadata !== true) return false;
  if (typeof client.document !== "function") throw new Error("Refresh Writing Assistant before saving: this client cannot verify document metadata.");
  return true;
}

function documentRows(manifest, requireComplete = false, accepted = false) {
  if (!Array.isArray(manifest?.documents)) throw new Error("The workspace document list could not be verified. Refresh it before saving.");
  if (requireComplete && manifest.truncated?.documents === true) {
    throw new Error((accepted ? "The upload was accepted, but " : "Saving could not start because ")
      + "this server returns a truncated document list and does not advertise document metadata verification. "
      + "Ask for an API update, then retry verification without creating another copy.");
  }
  return manifest.documents;
}

function knownHistorical(candidate, rows) {
  return rows.some(item => item.document_id === candidate.document_id && item.version_id !== candidate.version_id
    && (!Number.isSafeInteger(candidate.version) || !Number.isSafeInteger(item.version) || item.version > candidate.version));
}

function matchesCurrentCopy(current, id, filename, digest, byteSize) {
  if (!current || current.id !== id) throw new Error("The document metadata did not match the requested document. Reload it before saving.");
  return current.state === "uploaded" && Boolean(current.version_id) && current.filename === filename
    && current.sha256 === digest && current.byte_size === byteSize
    && (!current.expires_at || Date.parse(current.expires_at) > Date.now());
}

export async function persistEditorCopy(client, text, filename, attempt, cryptoProvider = globalThis.crypto) {
  if (!text.trim()) throw new Error("Add text to the editor before saving.");
  const digest = await sha256Hex(text, cryptoProvider);
  const byteSize = new TextEncoder().encode(text).byteLength;
  const metadataSupported = await supportsDocumentMetadata(client);

  if (!attempt.uploaded) {
    const before = documentRows(await client.workspaceManifest(), !metadataSupported);
    const candidates = before.filter(item => item.name === filename && item.sha256 === digest && item.available && item.version_id && !knownHistorical(item, before));
    for (const candidate of candidates) {
      if (!metadataSupported) return { documentId: candidate.document_id, versionId: candidate.version_id, sha256: digest, name: candidate.name };
      const current = await client.document(candidate.document_id);
      if (matchesCurrentCopy(current, candidate.document_id, filename, digest, byteSize)) {
        return { documentId: current.id, versionId: current.version_id, sha256: digest, name: current.filename };
      }
    }
    attempt.uploaded = await client.upload(new File([text], filename, { type: "text/plain" }), attempt.uploadKey);
  }
  const uploaded = attempt.uploaded;
  if (!uploaded) throw new Error("The upload did not return a workspace document record.");

  // An accepted upload keeps its exact identity through every retry. Never
  // replace it with another catalog match or implicitly upload another copy.
  if (metadataSupported) {
    const current = await client.document(uploaded.id);
    if (!matchesCurrentCopy(current, uploaded.id, filename, digest, byteSize) || !uploaded.version_id || current.version_id !== uploaded.version_id) {
      throw new Error("The upload was accepted but its exact version could not be verified. The saved document may have changed. Review it before retrying verification.");
    }
    return { documentId: current.id, versionId: current.version_id, sha256: digest, name: current.filename };
  }
  const after = documentRows(await client.workspaceManifest(), true, true);
  const manifestRecord = after.find(item => item.document_id === uploaded.id && item.available && item.sha256 === digest
    && item.name === filename && item.version_id && item.version_id === uploaded.version_id && !knownHistorical(item, after));
  if (!manifestRecord) {
    throw new Error("The upload was accepted but its workspace persistence could not be verified. Retry verification before uploading another copy.");
  }
  return {
    documentId: uploaded.id,
    versionId: manifestRecord.version_id,
    sha256: digest,
    name: manifestRecord.name,
  };
}

/** Verify the exact saved bytes and version again; a prior successful save is not authority. */
export async function verifyEditorCopy(client, saved, text, cryptoProvider = globalThis.crypto) {
  const digest = await sha256Hex(text, cryptoProvider);
  const current = await client.document(saved.documentId);
  if (current.state !== "uploaded" || current.sha256 !== digest || saved.sha256 !== digest
      || !current.version_id || (saved.versionId && current.version_id !== saved.versionId)
      || current.byte_size !== new TextEncoder().encode(text).byteLength) {
    throw new Error("The saved document version changed or is no longer available. Review it before sending.");
  }
  return { documentId: current.id, versionId: current.version_id, sha256: digest, name: current.filename };
}

export function editorOperationStorageKey(userId, kind) {
  return `rukh-editor-operation:${userId}:${kind}`;
}

export function readEditorOperation(storage, userId, kind, fingerprint) {
  const raw = storage.getItem(editorOperationStorageKey(userId, kind));
  if (!raw) return null;
  let value;
  try { value = JSON.parse(raw); } catch { return null; }
  if (!value || value.fingerprint !== fingerprint || typeof value.uploadKey !== "string") return null;
  if (kind === "handoff" && (typeof value.createKey !== "string" || typeof value.messageKey !== "string")) return null;
  return value;
}

export function writeEditorOperation(storage, userId, kind, attempt) {
  storage.setItem(editorOperationStorageKey(userId, kind), JSON.stringify(attempt));
}

export function clearEditorOperations(storage, userId) {
  for (const kind of ["save", "handoff", "version"]) storage.removeItem(editorOperationStorageKey(userId, kind));
}
