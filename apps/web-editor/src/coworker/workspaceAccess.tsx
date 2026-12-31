import { createContext, useContext } from "react";

export type ReplyMode = "free" | "premium";
export type FreeModel = "gemini" | "openrouter" | "groq";
export type FreeChatStatus = {
  models: FreeModel[];
  daily_limit: number;
  daily_remaining: number;
  reset_at: string;
};

export function freeChatStatus(value?: FreeChatStatus): FreeChatStatus | undefined {
  if (!value || !Array.isArray(value.models) || !Number.isSafeInteger(value.daily_limit) ||
      !Number.isSafeInteger(value.daily_remaining) || value.daily_limit < 1 ||
      value.daily_remaining < 0 || value.daily_remaining > value.daily_limit ||
      !Number.isFinite(Date.parse(value.reset_at))) return undefined;
  return { ...value, models: value.models.filter(name => ["gemini", "openrouter", "groq"].includes(name)) };
}

export type SubmissionIntent = "chat" | "work" | "save";
export type WorkspaceAccess = {
  enabled: boolean;
  status: "known" | "unknown";
  tier: "free" | "paid" | "unknown";
  allowed_reply_modes: ReplyMode[];
  default_reply_mode: ReplyMode | null;
  can_start_work: boolean;
};
export type WorkspaceAccessState = {
  enabled: boolean;
  ready: boolean;
  loading: boolean;
  tier: WorkspaceAccess["tier"];
  canStartChat: boolean;
  canStartWork: boolean;
  replyModes: ReplyMode[];
  defaultReplyMode: ReplyMode | undefined;
  accountId: string | null;
  freeChat?: FreeChatStatus;
  refreshFreeChat?: () => void;
  refreshAccess: () => void;
};

const unknown: WorkspaceAccessState = {
  enabled: true, ready: false, loading: false, tier: "unknown", canStartChat: false, canStartWork: false,
  replyModes: [], defaultReplyMode: undefined, accountId: null, refreshAccess() {},
};
const legacy: WorkspaceAccessState = {
  ...unknown, enabled: false, ready: true, canStartChat: true, canStartWork: true,
};

// An old, successfully loaded /me response retains the flag-off UI. Loading,
// failed or malformed enabled projections must never grant new operations.
// These hints are presentation only; every request is authorized by the API.
export function resolveWorkspaceAccess(value: unknown, profileLoaded: boolean): WorkspaceAccessState {
  if (!profileLoaded) return { ...unknown };
  if (value === undefined) return { ...legacy };
  if (!value || typeof value !== "object") return { ...unknown };
  const access = value as Partial<WorkspaceAccess>;
  if (access.enabled === false) return { ...legacy };
  if (access.enabled !== true || access.status !== "known" ||
      !["free", "paid"].includes(access.tier ?? "") || !Array.isArray(access.allowed_reply_modes) ||
      access.allowed_reply_modes.some(mode => mode !== "free" && mode !== "premium")) return { ...unknown };
  const replyModes = [...new Set(access.allowed_reply_modes)].filter(mode => access.tier === "paid" || mode === "free");
  const defaultReplyMode = replyModes.includes(access.default_reply_mode as ReplyMode)
    ? access.default_reply_mode as ReplyMode : replyModes[0];
  return {
    ...unknown, ready: true, tier: access.tier as "free" | "paid", replyModes, defaultReplyMode,
    canStartChat: replyModes.length > 0,
    canStartWork: access.tier === "paid" && access.can_start_work === true,
  };
}

// Components can still be embedded by the legacy editor. The authenticated
// workspace always supplies its own context, including during /me loading.
export const WorkspaceAccessContext = createContext<WorkspaceAccessState>(legacy);
export const useWorkspaceAccess = () => useContext(WorkspaceAccessContext);

export function workAccessMessage(access: WorkspaceAccessState): string {
  if (access.ready && access.tier === "paid") return "Work is temporarily unavailable. You can still review saved work.";
  return access.ready
    ? "Work requires a paid account. Your saved work, downloads and stop or cleanup controls remain available."
    : "Account access is unavailable. You can review saved history and stop or clean up existing work. Refresh access to try again.";
}

export function WorkspaceAccessNotice() {
  const access = useWorkspaceAccess();
  if (access.canStartWork) return null;
  return <p className="cw-notice" role="status">{workAccessMessage(access)}{" "}
    {!access.ready && <button type="button" className="cw-text-button" onClick={access.refreshAccess}>Refresh access</button>}
  </p>;
}
