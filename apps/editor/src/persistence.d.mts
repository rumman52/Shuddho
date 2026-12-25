export type EditorDraftRecord = {
  text: string;
  openedArtifact: string;
  openedArtifactId: string;
  originConversationId: string | null;
  originProjectId: string | null;
  originArtifactId?: string | null;
  savedDocumentId: string | null;
  savedVersionId?: string | null;
  savedSha256: string | null;
  savedDocumentName: string;
  versionTarget?: { documentId: string; versionId: string; filename: string } | null;
};

export type StorageLike = Pick<Storage, "getItem" | "setItem" | "removeItem">;
export type SaveAttemptLike = { uploadKey?: string; uploaded?: { id: string; version_id?: string; filename: string } };
export type EditorDocumentMetadata = {
  id: string; version_id?: string; state: string; sha256?: string; byte_size: number; filename: string; expires_at?: string | null;
};
export type EditorCopyClient = {
  runtimeManifest?(): Promise<{ editor_route_support?: { document_metadata?: boolean } }>;
  document?(id: string): Promise<EditorDocumentMetadata>;
  workspaceManifest(): Promise<{
    documents: Array<{ document_id: string; version_id: string; version?: number; name: string; sha256: string; available: boolean }>;
    truncated?: { documents?: boolean };
  }>;
  upload(file: File, idempotencyKey?: string): Promise<{ id: string; version_id?: string; filename: string }>;
};
export type SavedEditorCopy = { documentId: string; versionId: string; sha256: string; name: string };

export function editorDraftStorageKey(userId: string): string;
export function readLocalEditorDraft(storage: StorageLike): string | null;
export function writeLocalEditorDraft(storage: StorageLike, text: string): void;
export function clearLocalEditorDraft(storage: StorageLike): void;
export function readEditorDraft(storage: StorageLike, userId: string): EditorDraftRecord | null;
export function writeEditorDraft(storage: StorageLike, userId: string, record: EditorDraftRecord): void;
export function clearEditorDraft(storage: StorageLike, userId: string): void;
export function sha256Hex(text: string, cryptoProvider?: Pick<Crypto, "subtle">): Promise<string>;
export function persistEditorCopy(client: EditorCopyClient, text: string, filename: string, attempt: SaveAttemptLike, cryptoProvider?: Pick<Crypto, "subtle">): Promise<SavedEditorCopy>;
export function verifyEditorCopy(client: { document(id: string): Promise<EditorDocumentMetadata> }, saved: Omit<SavedEditorCopy, "versionId"> & { versionId?: string | null }, text: string, cryptoProvider?: Pick<Crypto, "subtle">): Promise<SavedEditorCopy>;
export function editorOperationStorageKey(userId: string, kind: "save" | "handoff" | "version"): string;
export function readEditorOperation<T>(storage: StorageLike, userId: string, kind: "save" | "handoff" | "version", fingerprint: string): T | null;
export function writeEditorOperation(storage: StorageLike, userId: string, kind: "save" | "handoff" | "version", attempt: unknown): void;
export function clearEditorOperations(storage: StorageLike, userId: string): void;
