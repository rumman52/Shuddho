import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import {
  CoworkerClient, WorkspaceError, type AssistantReply, type ConversationRecord,
  type Artifact, type ConversationMessageRecord, type ConversationActivityRecord, type WorkspaceManifest, type MemoryFact, type MemoryPin, type TaskBrief, type TaskBriefPreview, type ProjectDetail, CoworkerView,
} from "./client";
import WeeklyBriefing, { weeklyIntent } from "./WeeklyBriefing";
import BriefLanguages, { briefIssue, renameDeliverables } from "./BriefLanguages";
import ConversationReply from "./ConversationReply";
import ConversationRunStatus from "./ConversationRunStatus";
import { readChatOutputSelection, supportsChatFilename } from "./chatOutputSelection";
import NavigationIcon from "./WorkspaceNavigationIcon";
import CoworkerWelcome, { RukhCompanionMark } from "./CoworkerWelcome";
import ThemeToggle from "../components/ThemeToggle";
import WorkspaceNavigation from "./WorkspaceNavigation";
import VoiceDictation from "./VoiceDictation";
import { buildConversationJson, buildConversationMarkdown, conversationExportFilename } from "./conversationExport";
import "./conversation-enhancements.css";
import { RefreshOrder } from "./refreshOrder";
import { memorySelectionLimit, memorySelectionCurrent, reviewedMemoryDigest } from "./taskMemoryReview";
import { getInitialConversationId } from "../../../coworker/src/navigation.mjs";
import { useWorkspaceAccess, type FreeModel, type ReplyMode, type SubmissionIntent } from "./workspaceAccess";

function sourceLabel(source: Record<string, unknown>, manifest: WorkspaceManifest | null): string {
  const resourceId = typeof source.resource_id === "string" ? source.resource_id : "";
  const document = manifest?.documents.find(item => item.version_id === resourceId);
  if (document) return document.name;
  const artifact = manifest?.artifacts.find(item => item.artifact_id === resourceId);
  return artifact?.name ?? "Attached source";
}

function chatSupportsSource(source: Record<string, unknown>, manifest: WorkspaceManifest | null): boolean {
  const id = typeof source.resource_id === "string" ? source.resource_id : "";
  const document = manifest?.documents.find(item => item.version_id === id && item.available);
  const artifact = manifest?.artifacts.find(item => item.artifact_id === id && item.available);
  const name = document?.name ?? artifact?.name;
  return Boolean(name && supportsChatFilename(name));
}

/** CW-07: messages are not run authorizations; explicit dispatch is a separate click. */
export default function ConversationWorkspace({ client, openAgent, initialDraft = "", onInitialDraftChange, onNavigate, email, signOut, startEmpty = false }: {
  startEmpty?: boolean;
  email?: string;
  signOut?: () => void;
  client: CoworkerClient;
  openAgent: (runId: string) => void;
  initialDraft?: string;
  onInitialDraftChange?: (draft: string) => void;
  onNavigate?: (view: CoworkerView) => void;
}) {
  const access = useWorkspaceAccess();
  const accessRef = useRef(access);
  accessRef.current = access;
  const [modeChoice, setModeChoice] = useState<{ accountId: string | null; mode: ReplyMode } | null>(null);
  const explicitFree = modeChoice?.accountId === access.accountId && modeChoice?.mode === "free";
  const replyMode = explicitFree ? "free" : access.enabled
    ? modeChoice?.accountId === access.accountId && access.replyModes.includes(modeChoice.mode)
      ? modeChoice.mode : access.defaultReplyMode
    : undefined;
  const freeModeUnavailable = replyMode === "free" && (!access.enabled || !access.replyModes.includes("free"));
  const [modelChoice, setModelChoice] = useState<{ accountId: string | null; model: FreeModel } | null>(null);
  const freeModel = replyMode === "free" && modelChoice?.accountId === access.accountId ? modelChoice.model : undefined;
  const freeChat = replyMode === "free" ? access.freeChat : undefined;
  const freeOnly = Boolean(freeChat && !freeModeUnavailable && access.replyModes.length === 1);
  const requestedReplyModes = useRef(new Map<string, { mode?: ReplyMode; model?: FreeModel }>());
  useEffect(() => {
    setModeChoice(null);
    setModelChoice(null);
    requestedReplyModes.current.clear();
    if (!access.accountId) return;
    try {
      const saved = window.localStorage?.getItem("rukh:chat-mode:" + access.accountId);
      if (saved === "free" || saved === "premium") setModeChoice({ accountId: access.accountId, mode: saved });
    } catch { /* Preferences are optional and never grant access. */ }
  }, [client, access.accountId]);
  function chooseReplyMode(mode: ReplyMode) {
    if (!access.replyModes.includes(mode)) return;
    setModeChoice({ accountId: access.accountId, mode });
    if (access.accountId) {
      try { window.localStorage?.setItem("rukh:chat-mode:" + access.accountId, mode); } catch { /* Optional. */ }
    }
  }
  function chooseStandardChat() {
    if (access.enabled) return;
    setModeChoice(null);
    if (access.accountId) {
      try { window.localStorage?.removeItem("rukh:chat-mode:" + access.accountId); } catch { /* Optional. */ }
    }
  }
  const projectId = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("project") : null;
  const projectNewChat = useRef(Boolean(projectId && !getInitialConversationId(typeof window !== "undefined" ? window.location.search : "")));
  const [conversations, setConversations] = useState<ConversationRecord[]>([]);
  const [projectContext, setProjectContext] = useState<ProjectDetail | null>(null);
  const [projectContextLoading, setProjectContextLoading] = useState(Boolean(projectId));
  const [projectContextError, setProjectContextError] = useState("");
  const [selected, setSelected] = useState(() => startEmpty ? "" : typeof window !== "undefined" ? getInitialConversationId(window.location.search) ?? "" : "");
  const [messages, setMessages] = useState<ConversationMessageRecord[]>([]);
  const [activity, setActivity] = useState<ConversationActivityRecord[]>([]);
  const [manifest, setManifest] = useState<WorkspaceManifest | null>(null);
  const [selectedSources, setSelectedSources] = useState<string[]>([]);
  const [editingTitle, setEditingTitle] = useState(false);
  const [renameDraft, setRenameDraft] = useState("");
  const [uploadingSource, setUploadingSource] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [manifestError, setManifestError] = useState("");
  const [memoryFacts, setMemoryFacts] = useState<MemoryFact[]>([]);
  const [selectedMemoryPins, setSelectedMemoryPins] = useState<MemoryPin[]>([]);
  const [memoryEnabled, setMemoryEnabled] = useState<boolean | null>(null);
  const [maxSelectedMemoryFacts, setMaxSelectedMemoryFacts] = useState(memorySelectionLimit());
  const [memoryError, setMemoryError] = useState("");
  const [editingMemory, setEditingMemory] = useState("");
  const [memoryDraft, setMemoryDraft] = useState("");
  const [runtimeChatAvailable, setChatAvailable] = useState(false);
  const [runtimeGroundedAvailable, setGroundedAvailable] = useState(false);
  const [choice, setChoice] = useState<SubmissionIntent | null>(null);
  const [capabilitiesReady, setCapabilitiesReady] = useState(typeof client.runtimeManifest !== "function");
  const [capabilityRetry, setCapabilityRetry] = useState(0);
  const [capabilityReadFailed, setCapabilityReadFailed] = useState(false);
  const [runtimeWorkAvailable, setWorkAvailable] = useState(typeof client.runtimeManifest !== "function");
  const [runtimeWeeklyBriefingCreateAvailable, setWeeklyBriefingCreateAvailable] = useState(typeof client.runtimeManifest !== "function");
  // /me describes the actual account's configured routes. The canonical
  // worker manifest intentionally retains its legacy paid-provider identity.
  const chatAvailable = access.enabled ? access.canStartChat : runtimeChatAvailable && access.canStartChat;
  const workAvailable = runtimeWorkAvailable && access.canStartWork;
  const weeklyBriefingCreateAvailable = runtimeWeeklyBriefingCreateAvailable && access.canStartWork;
  const groundedAvailable = runtimeGroundedAvailable && access.canStartWork && (!access.enabled || replyMode === "premium");
  const intent: SubmissionIntent = choice ?? (explicitFree || access.loading || chatAvailable || !capabilitiesReady ? "chat" : "save");
  const canUseSources = access.canStartWork && (!access.enabled || intent === "work" || replyMode === "premium");
  const submitting = useRef(false);
  const scope = useRef<AbortController | null>(null);
  useEffect(() => {
    const current = new AbortController();
    scope.current = current;
    return () => current.abort();
  }, [client, projectId]);
  const [dictating, setDictating] = useState(false);
  const [replyingId, setReplyingId] = useState("");
  const [replyErrors, setReplyErrors] = useState<Record<string, string>>({});
  const replyController = useRef<AbortController | null>(null);
  const [listRevision, setListRevision] = useState(0);
  const [listReady, setListReady] = useState(false);
  const [search, setSearch] = useState("");
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const messageListRef = useRef<HTMLOListElement | null>(null);
  const followLatest = useRef(true);
  const firstMessage = useRef<{ fingerprint: string; key: string; conversation: ConversationRecord | null } | null>(null);
  const [title, setTitle] = useState("");
  const [draft, setDraft] = useState(initialDraft);
  // A draft started on the welcome screen belongs to a new chat. A late
  // history response must not silently move it into an unrelated thread.
  const startedDraft = useRef(Boolean(initialDraft.trim()));
  function editDraft(value: string) {
    if (!listReady && value.trim()) startedDraft.current = true;
    setDraft(value);
    onInitialDraftChange?.(value);
  }
  const [working, setWorking] = useState(false);
  const choosingOutput = useRef(false);
  const focusOutputComposer = useRef(false);
  useEffect(() => {
    if (!working && focusOutputComposer.current) {
      focusOutputComposer.current = false;
      composerRef.current?.focus();
    }
  }, [working, selectedSources]);
  const [referenceId, setReferenceId] = useState("");
  const admitting = useRef(false);
  const [briefMessageId, setBriefMessageId] = useState("");
  const [namesText, setNamesText] = useState("");
  const [constraintsText, setConstraintsText] = useState("");
  function showBrief(brief: TaskBrief) {
    setNamesText(brief.deliverables.join("\n"));
    setConstraintsText(brief.constraints.join("\n"));
    setBriefDraft(brief);
  }
  const [briefDraft, setBriefDraft] = useState<TaskBrief | null>(null);
  const [briefPreview, setBriefPreview] = useState<{ response: TaskBriefPreview; memorySelectionEnabled: boolean } | null>(null);
  const reviewRef = useRef<HTMLElement | null>(null);
  const [briefQuestion, setBriefQuestion] = useState("");
  useEffect(() => {
    if (briefDraft || briefQuestion) reviewRef.current?.scrollIntoView?.({ block: "start" });
  }, [briefMessageId, Boolean(briefDraft), briefQuestion]);
  const [steeringMessageId, setSteeringMessageId] = useState("");
  const [steeringDraft, setSteeringDraft] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [disabled, setDisabled] = useState(false);
  const createKey = useRef<{ fingerprint: string; key: string } | null>(null);
  const messageKey = useRef<{ fingerprint: string; key: string } | null>(null);
  const refreshOrder = useRef(new RefreshOrder());
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  function clearReview() {
    setBriefMessageId(""); setBriefDraft(null); setBriefPreview(null); setBriefQuestion("");
  }

  useEffect(() => {
    if (!listReady || !window.history?.replaceState || !window.location.href) return;
    const url = new URL(window.location.href);
    if (selected) url.searchParams.set("conversation", selected);
    else url.searchParams.delete("conversation");
    window.history.replaceState(window.history.state, "", url);
  }, [listReady, selected]);
  const [mobilePanel, setMobilePanel] = useState<"conversations" | "context" | null>(null);
  const [contextOpen, setContextOpen] = useState(false);
  const mobilePanelTriggerRef = useRef<HTMLButtonElement | null>(null);
  const mobilePanelCloseRef = useRef<HTMLButtonElement | null>(null);
  const conversationPanelRef = useRef<HTMLElement | null>(null);
  const contextPanelRef = useRef<HTMLElement | null>(null);

  function openMobilePanel(panel: "conversations" | "context", trigger: HTMLButtonElement) {
    mobilePanelTriggerRef.current = trigger;
    setMobilePanel(panel);
  }

  function closeMobilePanel() {
    setMobilePanel(null);
  }

  function toggleContext(event: { currentTarget: HTMLButtonElement }) {
    if (typeof window !== "undefined" && window.matchMedia("(max-width: 900px)").matches) {
      openMobilePanel("context", event.currentTarget);
    } else {
      setContextOpen(value => !value);
    }
  }

  useEffect(() => {
    if (!mobilePanel || typeof window === "undefined" || typeof document === "undefined") return;
    const panel = mobilePanel === "conversations" ? conversationPanelRef.current : contextPanelRef.current;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const focusable = () => panel?.querySelectorAll<HTMLElement>(
      "a[href],button:not([disabled]),input:not([disabled]),textarea:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex='-1'])"
    ) ?? [];
    const frame = window.requestAnimationFrame(() => {
      (mobilePanelCloseRef.current ?? focusable()[0])?.focus();
    });
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        setMobilePanel(null);
        return;
      }
      if (event.key !== "Tab") return;
      const items = Array.from(focusable());
      if (!items.length) { event.preventDefault(); return; }
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      window.requestAnimationFrame(() => mobilePanelTriggerRef.current?.focus());
    };
  }, [mobilePanel]);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(min-width: 901px)");
    const closeOnDesktop = () => { if (media.matches) { setMobilePanel(null); setContextOpen(false); } };
    closeOnDesktop();
    if (typeof media.addEventListener === "function") {
      media.addEventListener("change", closeOnDesktop);
      return () => media.removeEventListener("change", closeOnDesktop);
    }
    media.addListener?.(closeOnDesktop);
    return () => media.removeListener?.(closeOnDesktop);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setListReady(false); setError("");
    client.conversations(controller.signal, { startup: true }).then(({ items }) => {
      if (controller.signal.aborted) return;
      setDisabled(false);
      setListReady(true);
      setConversations(items);
      const openNew = startEmpty || projectId || projectNewChat.current || startedDraft.current;
      setSelected(current => items.some(item => item.id === current)
        ? current
        : (openNew ? "" : items[0]?.id ?? ""));
    }).catch(cause => {
      if (controller.signal.aborted) return;
      setDisabled(cause instanceof WorkspaceError && [403, 404, 409].includes(cause.status));
      setError(cause instanceof Error ? cause.message : "Could not load conversations.");
    });
    return () => controller.abort();
  }, [client, listRevision]);

  useEffect(() => {
    if (!projectId) {
      setProjectContext(null);
      setProjectContextLoading(false);
      setProjectContextError("");
      return;
    }
    const controller = new AbortController();
    setProjectContext(null);
    setProjectContextLoading(true);
    setProjectContextError("");
    // Identifier validation can throw before the client returns its Promise.
    Promise.resolve().then(() => client.project(projectId, controller.signal)).then(detail => {
      if (!controller.signal.aborted) setProjectContext(detail);
    }).catch(cause => {
      if (!controller.signal.aborted) {
        setProjectContextError(cause instanceof Error ? cause.message : "This project is unavailable.");
      }
    }).finally(() => {
      if (!controller.signal.aborted) setProjectContextLoading(false);
    });
    return () => controller.abort();
  }, [client, projectId]);

  useEffect(() => {
    if (!projectId || !projectContext || !selected) return;
    const linked = projectContext.resources.some(item =>
      item.resource_type === "conversation" && item.resource_id === selected
    );
    if (linked) return;
    selectedRef.current = "";
    setSelected("");
    setMessages([]);
    setActivity([]);
    setError("This conversation is not linked to the selected project.");
  }, [projectId, projectContext, selected]);

  useEffect(() => {
    if (!access.canStartWork) return;
    const controller = new AbortController();
    client.workspaceManifest(controller.signal).then(result => {
      if (!controller.signal.aborted) { setManifest(result); setManifestError(""); }
    }).catch(cause => {
      if (!controller.signal.aborted) setManifestError(
        cause instanceof Error ? cause.message : "Workspace sources are unavailable."
      );
    });
    return () => controller.abort();
  }, [client, access.canStartWork]);

  useEffect(() => {
    if (!access.canStartWork) return;
    const controller = new AbortController();
    setMemoryEnabled(null);
    setMemoryFacts([]);
    setSelectedMemoryPins([]);
    setMemoryError("");
    client.memory(controller.signal).then(reply => {
      if (!controller.signal.aborted) {
        setMemoryEnabled(reply.enabled);
        setMemoryFacts(reply.enabled ? reply.facts : []);
        setMaxSelectedMemoryFacts(memorySelectionLimit(reply.max_selected_facts));
        setSelectedMemoryPins(current => current.filter(pin =>
          reply.enabled && reply.facts.some(fact =>
            fact.id === pin.fact_id && fact.version === pin.expected_version && fact.active)));
      }
    }).catch(cause => {
      if (!controller.signal.aborted) setMemoryError(
        cause instanceof Error ? cause.message : "Memory review is unavailable."
      );
    });
    return () => controller.abort();
  }, [client, access.canStartWork]);

  // Free Chat is authorized by the profile alone. Fetch worker capabilities
  // only for accounts that can use them or need legacy chat discovery.
  const needsManifest = access.ready && (!access.enabled || access.canStartWork);
  useEffect(() => {
    if (typeof client.runtimeManifest !== "function") return;
    setCapabilitiesReady(false);
    setCapabilityReadFailed(false);
    setWorkAvailable(false);
    setWeeklyBriefingCreateAvailable(false);
    setChatAvailable(false);
    setGroundedAvailable(false);
    if (!needsManifest) return;
    const controller = new AbortController();
    client.runtimeManifest(controller.signal).then(result => {
      if (!controller.signal.aborted) {
        const enabled = result.capabilities.conversation_replies === true;
        setChatAvailable(enabled);
        setWorkAvailable(result.capabilities.agent_runtime === true && result.capabilities.runtime_v3 === true
          && result.editor_route_support?.conversation_task_briefs === true);
        setWeeklyBriefingCreateAvailable(result.editor_route_support?.weekly_briefing_create === true);
        setCapabilitiesReady(true);
        setGroundedAvailable(enabled && result.capabilities.grounded_conversation_replies === true);
      }
    }).catch(() => {
      if (controller.signal.aborted) return;
      setCapabilityReadFailed(true);
      setCapabilitiesReady(true);
    });
    return () => controller.abort();
  }, [client, capabilityRetry, needsManifest]);

  useEffect(() => () => { replyController.current?.abort(); }, [client, projectId]);
  useEffect(() => { setEditingTitle(false); setRenameDraft(""); }, [selected]);

  const reference = messages.find(row => row.id === referenceId);
  const lastReply = messages[messages.length - 1]?.assistant_reply;
  useEffect(() => {
    const list = messageListRef.current;
    if (list && followLatest.current) list.scrollTop = list.scrollHeight;
  }, [messages.length, lastReply?.state, lastReply?.text, replyingId]);

  async function askForReply(item: ConversationMessageRecord, reconcile = false, chosenMode = replyMode) {
    followLatest.current = true;
    const id = item.conversation_id;
    const controller = new AbortController();
    replyController.current?.abort(); replyController.current = controller;
    setReplyingId(item.id); setReplyErrors(current => ({ ...current, [item.id]: "" }));
    let refreshQuota = false;
    const applyReply = (reply: AssistantReply) => {
      if (item.selected_sources.length && reply.state === "generating") return;
      if (!controller.signal.aborted && selectedRef.current === id) {
        refreshOrder.current.invalidate();
        setMessages(current => current.map(message => message.id === item.id
          ? { ...message, assistant_reply: reply } : message));
      }
    };
    try {
      if (reconcile) {
        const history = await client.conversationHistory(id, controller.signal);
        if (controller.signal.aborted || selectedRef.current !== id) return;
        const saved = history.items.find(row => row.id === item.id && row.sequence === item.sequence);
        if (!saved) throw new Error("The original message is no longer available.");
        if (saved.assistant_reply) { applyReply(saved.assistant_reply); return; }
        if (history.items.at(-1)?.id !== item.id) throw new Error("Ask again in a new message.");
      }
      const currentAccess = accessRef.current;
      const admittedMode = item.assistant_reply?.reply_mode;
      const request = requestedReplyModes.current.get(item.id) ?? { mode: chosenMode, model: freeModel };
      const mode = admittedMode ?? request.mode;
      const model = mode === "free" ? request.model : undefined;
      if (!currentAccess.canStartChat) throw new Error("Account access is unavailable. Refresh access before requesting a new answer.");
      if (currentAccess.enabled && (!mode || !currentAccess.replyModes.includes(mode)))
        throw new Error("This Chat mode is no longer available. Send a new message using an available mode.");
      if (mode === "free" && (projectId || item.selected_sources.length || item.resource_links.length || item.intent === "work"))
        throw new Error("Free Chat uses plain text only. Start an ordinary chat without files, project context or Work notes.");
      if (model && !currentAccess.freeChat?.models.includes(model))
        throw new Error("This free model is unavailable. Choose another model for a new message.");
      requestedReplyModes.current.set(item.id, { mode, model });
      refreshQuota = mode === "free" && Boolean(currentAccess.freeChat);
      const reply = typeof client.replyToConversationMessageStream === "function"
        ? await client.replyToConversationMessageStream(id, item.id, item.sequence, applyReply, controller.signal, projectId ?? undefined, mode, model)
        : await client.replyToConversationMessage(id, item.id, item.sequence, controller.signal, projectId ?? undefined, mode, model);
      applyReply(reply);
      if (!controller.signal.aborted && reply.state === "generating") setReplyErrors(current => ({
        ...current, [item.id]: "Connection interrupted. Checking the saved answer…",
      }));
    } catch (cause) {
      if (!controller.signal.aborted && selectedRef.current === id)
        setReplyErrors(current => ({ ...current, [item.id]: cause instanceof Error ? cause.message : "Could not load the AI reply." }));
    } finally {
      if (refreshQuota && !controller.signal.aborted) accessRef.current.refreshFreeChat?.();
      if (replyController.current === controller) {
        replyController.current = null;
        setReplyingId("");
      }
    }
  }

  async function refreshMemory() {
    const reply = await client.memory();
    setMemoryEnabled(reply.enabled);
    setMemoryFacts(reply.enabled ? reply.facts : []);
    setMaxSelectedMemoryFacts(memorySelectionLimit(reply.max_selected_facts));
    // A corrected or deleted version cannot remain silently selected.
    setSelectedMemoryPins(current => current.filter(pin =>
      reply.enabled && reply.facts.some(fact =>
        fact.id === pin.fact_id && fact.version === pin.expected_version && fact.active),
    ));
  }

  async function saveMemory(fact: MemoryFact) {
    if (!access.canStartWork || working || !memoryDraft.trim()) return;
    setWorking(true); setMemoryError("");
    try {
      await client.updateMemoryFact(
        fact.id, memoryDraft.trim(), fact.language, fact.version, fact.expires_at ?? null,
      );
      await refreshMemory();
      setEditingMemory(""); setMemoryDraft("");
      setNotice("Memory updated with version check.");
    } catch (cause) {
      setMemoryError(cause instanceof Error ? cause.message : "Memory update failed.");
      await refreshMemory().catch(() => undefined);
    } finally { setWorking(false); }
  }

  async function removeMemory(fact: MemoryFact) {
    if (working || !window.confirm("Delete this saved memory fact?")) return;
    setWorking(true); setMemoryError("");
    try {
      await client.deleteMemoryFact(fact.id);
      await refreshMemory();
      setEditingMemory(""); setMemoryDraft("");
      setNotice("Selected memory fact deleted.");
    } catch (cause) {
      setMemoryError(cause instanceof Error ? cause.message : "Memory deletion failed.");
    } finally { setWorking(false); }
  }

  async function reloadConversation(id: string) {
    if (selectedRef.current !== id) return;
    const revision = refreshOrder.current.start();
    const [messagesResponse, activityResponse, listResponse] = await Promise.allSettled([
      client.conversationHistory(id).then(messages => {
        if (selectedRef.current === id && refreshOrder.current.isCurrent(revision)) setMessages(messages.items);
      }),
      client.conversationActivityHistory(id),
      client.conversations(),
    ]);
    if (selectedRef.current !== id || !refreshOrder.current.isCurrent(revision)) return;

    if (activityResponse.status === "fulfilled") setActivity(activityResponse.value.items);
    if (listResponse.status === "fulfilled") setConversations(listResponse.value.items);
    const failed = [messagesResponse, activityResponse, listResponse].find(result => result.status === "rejected");
    if (failed?.status === "rejected") throw failed.reason;
  }

  useEffect(() => {
    // A response from an old conversation or refresh must not roll back newer
    // run progress, especially after a user-initiated dispatch/cancellation.
    refreshOrder.current.invalidate();
    followLatest.current = true;
    setMessages([]);
    setActivity([]);
    // A deep link must not start short-timeout polling during the startup read.
    if (!selected || !listReady) return;
    const controller = new AbortController();
    const page = window.document;
    let timer: number | undefined;
    let polling = false;
    let refreshOnSettle = false;
    const reload = async () => {
      if (polling || controller.signal.aborted || page?.hidden) return;
      polling = true;
      const revision = refreshOrder.current.start();
      try {
        const [chat, projection, latestList] = await Promise.allSettled([
          client.conversationHistory(selected, controller.signal).then(chat => {
            if (controller.signal.aborted || selectedRef.current !== selected || !refreshOrder.current.isCurrent(revision)) return;
            // Stored history can still have an empty generating snapshot while
            // live tokens arrive. Keep the live view until this reader settles.
            if (replyController.current && !replyController.current.signal.aborted) return;
            setMessages(chat.items);
          }),
          client.conversationActivityHistory(selected, controller.signal),
          client.conversations(controller.signal),
        ]);
        if (!controller.signal.aborted && selectedRef.current === selected
            && refreshOrder.current.isCurrent(revision)) {
          if (projection.status === "fulfilled") setActivity(projection.value.items);
          if (latestList.status === "fulfilled") setConversations(latestList.value.items);
          const failure = [chat, projection, latestList].find((result) => result.status === "rejected");
          if (failure?.status === "rejected") throw failure.reason;
        }
      } catch (cause) {
        if (!controller.signal.aborted && refreshOrder.current.isCurrent(revision))
          setError(cause instanceof Error ? cause.message : "Could not refresh conversation.");
      } finally {
        polling = false;
        if (refreshOnSettle) {
          refreshOnSettle = false;
          void reload();
        }
      }
    };
    // Pause only automatic reads. Streaming replies and user actions have
    // separate lifetimes and must survive a tab change.
    const syncVisibility = () => {
      if (page?.hidden) {
        window.clearInterval(timer);
        timer = undefined;
        refreshOnSettle = false;
      } else if (timer === undefined) {
        // Coalesce quick returns while a pre-hide request is still in flight.
        if (polling) refreshOnSettle = true;
        else void reload();
        timer = window.setInterval(() => { void reload(); }, 5000);
      }
    };
    page?.addEventListener("visibilitychange", syncVisibility);
    syncVisibility();
    return () => {
      page?.removeEventListener("visibilitychange", syncVisibility);
      window.clearInterval(timer);
      controller.abort();
      refreshOrder.current.invalidate();
    };
  }, [client, selected, listReady]);

  async function linkProjectConversation(conversationId: string) {
    if (!projectId) return;
    if (!accessRef.current.canStartWork) throw new Error("Creating project work requires a paid account.");
    const project = await client.project(projectId);
    if (project.resources.some(item => item.resource_type === "conversation" && item.resource_id === conversationId)) {
      setProjectContext(project);
      return;
    }
    const linked = await client.linkProjectResource(project.id, "conversation", conversationId, project.revision);
    setProjectContext(linked);
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!listReady || disabled || working || !title.trim() || !access.canStartChat || projectId && !access.canStartWork) return;
    setWorking(true); setError(""); setNotice("");
    try {
      const normalizedTitle = title.trim();
      if (createKey.current?.fingerprint !== normalizedTitle)
        createKey.current = { fingerprint: normalizedTitle, key: crypto.randomUUID() };
      const record = await client.createConversation(normalizedTitle, createKey.current.key);
      await linkProjectConversation(record.id);
      const response = await client.conversations();
      setConversations(response.items);
      resetThread(); setSelectedSources([]); setSelectedMemoryPins([]); setSelected(record.id);
      firstMessage.current = null;
      setMobilePanel(null);
      setTitle("");
      setEditingTitle(false); setRenameDraft("");
      createKey.current = null;
      setNotice("Private conversation created.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Conversation creation failed.");
    } finally { setWorking(false); }
  }

  function resetThread() {
    clearReview(); setReferenceId("");
    setChoice(null);
    replyController.current?.abort();
    setReplyErrors({}); setSteeringMessageId(""); setSteeringDraft("");
    setUploadError(""); setError(""); setNotice("");
  }

  function startNew() {
    if (working) return;
    resetThread();
    setSelected(""); setDraft(""); onInitialDraftChange?.(""); setSelectedSources([]); setSelectedMemoryPins([]); setError(""); setNotice("");
    setEditingTitle(false); setRenameDraft("");
    setMobilePanel(null); messageKey.current = null; firstMessage.current = null;
    composerRef.current?.focus();
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    if (composerDisabled || submitting.current || dictating || !draft.trim() || unavailable) return;
    if (intent === "work" && (!workAvailable || !accessRef.current.canStartWork)) return;
    const operation = scope.current!;
    // Freeze user intent before any asynchronous conversation or message write.
    const submittedIntent = intent;
    const submittedMode = replyMode;
    const submittedModel = freeModel;
    const submittedReference = referenceId;
    submitting.current = true;
    setWorking(true); setError(""); setNotice("");
    try {
      const text = draft.trim();
      const sources = [...selectedSources];
      let conversationId = selected;
      if (!conversationId) {
        const fingerprint = JSON.stringify({ text, sources });
        if (firstMessage.current?.fingerprint !== fingerprint)
          firstMessage.current = { fingerprint, key: crypto.randomUUID(), conversation: null };
        const pending = firstMessage.current;
        if (!pending.conversation) {
          const record = await client.createConversation(Array.from(text).slice(0, 80).join(""), pending.key);
          pending.conversation = record;
        }
        if (operation.signal.aborted) return;
        conversationId = pending.conversation.id;
      }
      if (!selected) await linkProjectConversation(conversationId);
      if (operation.signal.aborted) return;
      const fingerprint = JSON.stringify({ conversation: conversationId, text, sources, intent: submittedIntent });
      if (messageKey.current?.fingerprint !== fingerprint)
        messageKey.current = { fingerprint, key: crypto.randomUUID() };
      const savedMessage = await client.appendConversationMessage(conversationId, text, messageKey.current.key, sources, submittedIntent);
      if (submittedIntent === "chat" && savedMessage.id) requestedReplyModes.current.set(savedMessage.id, { mode: submittedMode, model: submittedModel });
      if (operation.signal.aborted) return;
      // Admission succeeded. Keep this thread reachable even if a subsequent read fails.
      if (!selected) {
        const created = firstMessage.current!.conversation!;
        setConversations(current => current.some(item => item.id === conversationId) ? current : [
          created, ...current,
        ]);
        selectedRef.current = conversationId;
        setSelected(conversationId);
      }
      firstMessage.current = null;
      setDraft("");
      onInitialDraftChange?.("");
      setSelectedSources([]);
      messageKey.current = null;
      clearReview(); setReferenceId("");
      followLatest.current = true;
      if (savedMessage.id) {
        setMessages(current => [...current.filter(row => row.id !== savedMessage.id), savedMessage]);
      }
      // A projection outage must not lose the already admitted submission.
      await reloadConversation(conversationId).catch(() => {
        if (!operation.signal.aborted) setNotice("Message saved. Reconnecting to conversation history…");
      });
      if (operation.signal.aborted || selectedRef.current !== conversationId) return;
      if (projectId && projectContext?.id === projectId && weeklyIntent(text) && submittedIntent === "work") {
        // A repeating request needs explicit scope and schedule review before admission.
        return;
      }
      if (submittedIntent === "chat") await askForReply(savedMessage, false, submittedMode);
      else if (submittedIntent === "work") await requestBrief(savedMessage, submittedReference || undefined);
      else setNotice("Message saved without requesting an answer or starting work.");
    } catch (cause) {
      if (!operation.signal.aborted) setError(cause instanceof Error ? cause.message : "Message could not be saved.");
    } finally { submitting.current = false; setWorking(false); }
  }

  async function proposeBrief(item: ConversationMessageRecord) {
    if (!selected || working || !workAvailable) return;
    if (briefMessageId === item.id) { clearReview(); return; }
    setWorking(true); setError("");
    try { await requestBrief(item); } finally { setWorking(false); }
  }

  async function turnIntoWork(item: ConversationMessageRecord, reusable: boolean) {
    if (composerDisabled || !workAvailable || item.assistant_reply?.state !== "completed") return;
    const sources = [...new Set([...selectedSources, ...item.selected_sources.map(source => String(source.resource_id))])];
    if (sources.length > 5) {
      setError("Remove a file before adding this answer’s sources. You can select up to five.");
      return;
    }
    setChoice("work"); clearReview(); setError(""); setNotice("");
    setReferenceId(item.id);
    setSelectedSources(sources);
    if (reusable && !draft.trim() && !selectedSources.length) {
      setWorking(true);
      try { await requestBrief(item, item.id); } finally { setWorking(false); }
    } else composerRef.current?.focus();
  }

  async function requestBrief(item: ConversationMessageRecord, referenceMessageId?: string) {
    if (!accessRef.current.canStartWork || !workAvailable) return;
    const id = item.conversation_id;
    const signal = scope.current!.signal;
    if (signal.aborted || selectedRef.current !== id) return;
    setBriefMessageId(item.id); setBriefPreview(null); setBriefQuestion(""); setBriefDraft(null);
    try {
      const suggestion = await client.proposeConversationTaskBrief(id, item.id, item.sequence, projectId, signal, referenceMessageId);
      if (signal.aborted || selectedRef.current !== id) return;
      if (suggestion.state === "needs_input") {
        setChoice("work"); setReferenceId("");
        setSelectedSources(item.selected_sources.map(source => String(source.resource_id)));
        setBriefQuestion(suggestion.question ?? "Please clarify the requested task.");
      } else {
        if (!suggestion.brief) throw new Error("No proposal was returned. Review the request manually.");
        showBrief(suggestion.brief);
        // A Work submission may validate the selected pins but never dispatch.
        if (explicitMemory && (intent === "work" || referenceMessageId) && memorySelectionValid) {
          try {
            const bound = await client.previewConversationTaskBrief(
              id, item.id, item.sequence, suggestion.brief, projectId, taskPins, signal);
            if (signal.aborted || selectedRef.current !== id) return;
            if (bound.state === "ready" && bound.brief) {
              showBrief(bound.brief);
              setBriefPreview({ response: bound, memorySelectionEnabled: true });
            }
          } catch (cause) {
            if (!signal.aborted) setError(cause instanceof Error ? cause.message : "Validate the task before starting.");
          }
        } else setBriefPreview({ response: suggestion, memorySelectionEnabled: false });
      }
    } catch (cause) {
      if (signal.aborted || selectedRef.current !== id) return;
      setError(cause instanceof Error ? cause.message : "Task brief proposal failed.");
      if (cause instanceof WorkspaceError && [401, 403, 404, 409].includes(cause.status)) return;
      if (item.text.length > 4000) setNotice("The manual objective was shortened. Review the omitted text before starting.");
      showBrief({ objective: Array.from(item.text).slice(0, 4000).join(""), deliverables: ["Requested task output"],
        constraints: [], source_ids: item.selected_sources.map(source => String(source.resource_id)),
        relevant_message_ids: referenceMessageId && referenceMessageId !== item.id ? [referenceMessageId, item.id] : [item.id], output_language: "auto" });
    }
  }

  function editBrief(patch: Partial<TaskBrief>) {
    setBriefDraft(current => current ? { ...current, ...patch } : null);
    setBriefPreview(null);
  }

  async function previewBrief(item: ConversationMessageRecord) {
    if (!workAvailable || !selected || !briefDraft || working || !memorySelectionValid || briefIssue(briefDraft)) return;
    const signal = scope.current!.signal;
    setWorking(true); setError("");
    try {
      const preview = await client.previewConversationTaskBrief(
        selected, item.id, item.sequence, briefDraft, projectId,
        explicitMemory ? taskPins : undefined, signal);
      if (signal.aborted || selectedRef.current !== selected) return;
      if (preview.state !== "ready" || !preview.brief || !preview.canonical_digest) throw new Error("Review the updated task again.");
      showBrief(preview.brief);
      setBriefPreview({ response: preview, memorySelectionEnabled: explicitMemory });
    } catch (cause) {
      setBriefPreview(null);
      setError(cause instanceof Error ? cause.message : "Task brief could not be validated.");
    } finally { setWorking(false); }
  }

  // Pending or failed capability discovery must never opt into legacy implicit memory.
  const explicitMemory = memoryEnabled !== false;
  const taskPins = memoryEnabled === true ? selectedMemoryPins : [];
  const memorySelectionValid = memoryEnabled !== true || memorySelectionCurrent(taskPins, memoryFacts, maxSelectedMemoryFacts);
  const reviewedDigest = memorySelectionValid ? reviewedMemoryDigest(
    briefPreview?.response ?? null, briefPreview?.memorySelectionEnabled ?? false,
    explicitMemory, taskPins,
  ) : null;

  async function dispatch(item: ConversationMessageRecord) {
    if (!workAvailable || !selected || working || !briefDraft || !reviewedDigest
      || admitting.current || briefIssue(briefDraft) || briefMessageId !== item.id) return;
    const signal = scope.current!.signal;
    admitting.current = true;
    const admitted = () => {
      clearReview(); setReferenceId(""); setSelectedSources([]); setSelectedMemoryPins([]);
      setChoice(chatAvailable ? "chat" : "save");
    };
    setWorking(true); setError(""); setNotice("");
    try {
      await client.dispatchConversationMessage(
        selected, item.id, item.sequence, projectId,
        explicitMemory ? taskPins : undefined,
        briefDraft, reviewedDigest);
      if (signal.aborted || selectedRef.current !== selected) return;
      admitted();
      setNotice("Reviewed task started. You can keep chatting here.");
      await reloadConversation(selected).catch(() => setNotice("Work started. Reconnecting to progress…"));
    } catch (cause) {
      if (signal.aborted || selectedRef.current !== selected) return;
      if (cause instanceof WorkspaceError && cause.status && cause.status >= 400 && cause.status < 500) {
        setBriefPreview(null);
        setError(cause.message + " Review and validate again before starting.");
      } else {
        // A lost response can follow a committed run. Reconcile its link first.
        const latest = await client.conversationHistory(selected, signal).catch(() => null);
        if (signal.aborted || selectedRef.current !== selected) return;
        const accepted = latest?.items.find(row => row.id === item.id)?.resource_links.some(link => link.resource_type === "agent_run");
        if (latest && accepted) {
          refreshOrder.current.invalidate(); setMessages(latest.items);
          admitted();
          setNotice("Recovered the existing work. Check its progress below.");
        } else setError("Could not verify admission. Check progress or retry the unchanged confirmation.");
      }
    } finally { admitting.current = false; setWorking(false); }
  }

  async function cancel(item: ConversationMessageRecord, run: ConversationActivityRecord) {
    if (!selected || !selectedConversation || working) return;
    setWorking(true); setError(""); setNotice("");
    try {
      await client.cancelConversationAgent(selected, item.id, selectedConversation.message_sequence, run.event_sequence);
      await reloadConversation(selected).catch(cause => { setError(cause instanceof Error ? cause.message : "Conversation refresh failed."); });
      setNotice("Agent cancellation recorded. Continue with a new reviewed message.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Agent cancellation was not accepted.");
    } finally { setWorking(false); }
  }

  async function steer(item: ConversationMessageRecord, run: ConversationActivityRecord) {
    if (!workAvailable || !selected || !selectedConversation || working || !steeringDraft.trim()) return;
    setWorking(true); setError(""); setNotice("");
    try {
      await client.steerConversationAgent(
        selected, item.id, selectedConversation.message_sequence,
        run.steering_revision, steeringDraft.trim(),
      );
      setSteeringMessageId(""); setSteeringDraft("");
      await reloadConversation(selected).catch(cause => { setError(cause instanceof Error ? cause.message : "Conversation refresh failed."); });
      setNotice("Instruction added. Rukh will apply it at the next planning checkpoint.");
    } catch (cause) {
      await reloadConversation(selected).catch(() => undefined);
      setError(cause instanceof Error ? cause.message : "Agent steering was not accepted.");
    } finally { setWorking(false); }
  }

  async function remove() {
    if (!selected || working || !window.confirm("Delete and redact this conversation?")) return;
    setWorking(true); setError("");
    try {
      await client.deleteConversation(selected);
      const response = await client.conversations();
      setConversations(response.items);
      resetThread(); setSelectedSources([]); setSelectedMemoryPins([]); setSelected(response.items[0]?.id ?? "");
      setEditingTitle(false); setRenameDraft("");
      setNotice("Conversation deleted.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Deletion failed.");
    } finally { setWorking(false); }
  }

  const projectConversationIds = projectId && projectContext
    ? new Set(projectContext.resources.filter(item => item.resource_type === "conversation").map(item => item.resource_id))
    : null;
  const visibleConversations = projectId
    ? conversations.filter(item => projectConversationIds?.has(item.id))
    : conversations;
  const filteredConversations = visibleConversations.filter(item => item.title.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  const hasGeneratingReply = messages.some(item => item.assistant_reply?.state === "generating");
  // Changing a local draft's mode doesn't need a working network or an execution grant.
  const modeLocked = working || uploadingSource || Boolean(replyingId);
  const draftLocked = modeLocked || hasGeneratingReply || disabled || projectContextLoading
    || Boolean(projectContextError) || (!listReady && Boolean(error));
  const composerDisabled = draftLocked || !listReady;
  function chooseIntent(next: "chat" | "work") {
    setChoice(next);
    if (!window.matchMedia?.("(pointer: coarse)").matches) composerRef.current?.focus({ preventScroll: true });
  }
  const unavailable = access.loading
    ? (draftLocked ? "Connecting to your workspace…" : "Connecting to your workspace… You can type while it starts. This can take a minute.")
    : !access.ready ? "Account access is unavailable. Refresh access before sending."
    : !listReady ? (error ? "Couldn’t load conversations. Retry the connection before sending." : "Loading conversations… You can keep typing.")
    : intent === "work" && !access.canStartWork ? (access.tier === "free"
      ? "Work requires a paid account. You can draft here or switch back to Chat."
      : "Work is temporarily unavailable. Your draft stays here.")
    : intent === "chat" && freeModeUnavailable ? (access.enabled
      ? "Free Chat is unavailable. Choose an available Chat mode explicitly to continue."
      : "Free Chat is unavailable. Choose standard Chat explicitly to continue.")
    : intent === "chat" && freeModel && !freeChat?.models.includes(freeModel) ? "This model is unavailable. Choose a different model."
    : intent === "chat" && freeChat?.daily_remaining === 0 ? "You’ve reached the daily Free Chat limit."
    : intent === "chat" && freeChat?.models.length === 0 ? "Free models are temporarily unavailable."
    : intent !== "work" && !access.canStartChat ? "Chat is currently unavailable for this account. Try again later."
    : projectId && !access.canStartWork ? "Project work requires a paid account. Open an ordinary chat to use Free Chat."
    : intent === "chat" && replyMode === "free" && (projectId || selectedSources.length)
      ? "Free Chat uses plain text only. Remove files and use an ordinary chat, or choose Premium Chat."
    : !access.canStartWork && selectedSources.length ? "File context requires a paid account. Remove the selected files to continue."
    : intent === "save" ? "" : !capabilitiesReady && !(intent === "chat" && access.enabled) ? "Checking available modes…"
    : intent === "work" && capabilityReadFailed ? "Couldn’t connect to Work. Your draft stays here."
    : intent === "work" ? (workAvailable ? "" : "Work is off for this workspace. Choose Chat or Save only.")
    : !chatAvailable ? "Chat is unavailable. Choose Save only or try again later."
    : selectedSources.length && (!groundedAvailable || selectedSources.some(resource_id => !chatSupportsSource({ resource_id }, manifest)))
      ? "Chat cannot read these files. Remove them, choose Work or select Save only." : "";
  // Load the newest result eagerly; older histories may contain thousands of runs.
  const latestRunMessageId = [...messages].reverse().find(item => item.resource_links.some(link => link.resource_type === "agent_run"))?.id;
  const statusByMessage = new Map(activity.map(item => [item.message_id, item]));
  const selectedConversation = visibleConversations.find(item => item.id === selected);

  function beginRename() {
    if (!selectedConversation || working) return;
    setRenameDraft(selectedConversation.title);
    setEditingTitle(true);
    setError(""); setNotice("");
  }

  function cancelRename() {
    setEditingTitle(false);
    setRenameDraft("");
  }

  async function saveConversationTitle(event: FormEvent) {
    event.preventDefault();
    if (!selectedConversation || working || !renameDraft.trim()) return;
    setWorking(true); setError(""); setNotice("");
    try {
      const updated = await client.renameConversation(
        selectedConversation.id, renameDraft.trim(), selectedConversation.updated_at,
      );
      setConversations(current => current.map(item => item.id === updated.id ? updated : item));
      setEditingTitle(false); setRenameDraft("");
      setNotice("Conversation renamed.");
    } catch (cause) {
      if (cause instanceof WorkspaceError && cause.status === 409) {
        const latest = await client.conversations().catch(() => null);
        if (latest) setConversations(latest.items);
        setEditingTitle(false); setRenameDraft("");
        setError("This conversation changed in another tab. Its latest version has been reloaded; review it before renaming again.");
      } else {
        setError(cause instanceof Error ? cause.message : "Conversation rename failed.");
      }
    } finally { setWorking(false); }
  }

  async function uploadSource(event: ChangeEvent<HTMLInputElement>) {
    if (!canUseSources) return;
    const input = event.currentTarget;
    const file = input.files?.[0];
    if (!file) return;
    setUploadingSource(true); setUploadError("");
    try {
      const uploaded = await client.upload(file);
      const refreshed = await client.workspaceManifest();
      setManifest(refreshed);
      const source = refreshed.documents.find(item => item.document_id === uploaded.id && item.available);
      if (!source) {
        setNotice("Uploaded " + uploaded.filename + ". It is not available as a source yet; refresh the context panel and try again.");
        return;
      }
      if (selectedSources.includes(source.version_id) || selectedSources.length < 5) {
        setSelectedSources(current => current.includes(source.version_id)
          ? current
          : current.length < 5 ? [...current, source.version_id] : current);
        setNotice("Uploaded " + uploaded.filename + ". Choose Ask Rukh for supported files or Work to prepare a task.");
      } else {
        setNotice("Uploaded " + uploaded.filename + ". Remove a selected source before attaching another; the limit is five.");
      }
    } catch (cause) {
      setUploadError(cause instanceof Error ? cause.message : "File upload failed.");
    } finally {
      setUploadingSource(false);
      input.value = "";
    }
  }

  async function askAboutOutputFile(artifact: Artifact, receiptSignal: AbortSignal) {
    if (!canUseSources) return;
    const operation = scope.current;
    const conversationId = selected;
    if (!operation || !conversationId || composerDisabled || choosingOutput.current || submitting.current) return;
    const signal = AbortSignal.any([operation.signal, receiptSignal]);
    const isCurrent = () => scope.current === operation && selectedRef.current === conversationId && !signal.aborted;
    if (!isCurrent()) return;
    if (!chatAvailable || !groundedAvailable) {
      setError("Chat with files is unavailable. Download this output or open it in Writing if available.");
      return;
    }
    if (!selectedSources.includes(artifact.id) && selectedSources.length >= 5) {
      setError("Remove a selected file before attaching this output. You can select up to five.");
      return;
    }
    choosingOutput.current = true;
    setWorking(true); setError(""); setNotice("");
    try {
      const result = await readChatOutputSelection(artifact, currentSignal => client.workspaceManifest(currentSignal), signal, isCurrent);
      if (!result || !isCurrent()) return;
      setManifest(result.manifest); setManifestError("");
      toggleSource(result.resourceId, true);
      setChoice("chat");
      focusOutputComposer.current = true;
      setNotice("File attached. Ask a question when you're ready.");
    } catch (cause) {
      if (isCurrent()) setError(cause instanceof Error ? cause.message : "This output could not be checked. Try again.");
    } finally {
      choosingOutput.current = false;
      setWorking(false);
    }
  }

  function toggleSource(resourceId: string, checked: boolean) {
    if (checked && !canUseSources) return;
    setSelectedSources(current => checked
      ? (current.includes(resourceId) ? current : current.length < 5 ? [...current, resourceId] : current)
      : current.filter(id => id !== resourceId));
  }

  function downloadConversation(format: "markdown" | "json") {
    if (!selectedConversation) return;
    const exportedAt = new Date().toISOString();
    const body = format === "markdown"
      ? buildConversationMarkdown(selectedConversation, messages, source => sourceLabel(source, manifest), exportedAt)
      : buildConversationJson(selectedConversation, messages, exportedAt);
    const extension = format === "markdown" ? "md" : "json";
    const mime = format === "markdown" ? "text/markdown;charset=utf-8" : "application/json;charset=utf-8";
    const url = URL.createObjectURL(new Blob([body], { type: mime }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = conversationExportFilename(selectedConversation.title, extension);
    anchor.style.display = "none";
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return <section className={"rukh-conversation-workspace" + (contextOpen ? " rukh-context-open" : "")} aria-label="Coworker workspace">
    <div className="rukh-mobile-workspace-tools" aria-label="Workspace panels" aria-hidden={mobilePanel !== null ? true : undefined}>
      <button type="button" aria-label="Open navigation" aria-controls="rukh-conversation-list"
        aria-expanded={mobilePanel === "conversations"}
        onClick={event => openMobilePanel("conversations", event.currentTarget)}>
        <svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M3 4.5h14M3 9.9h14M3 15.3h9" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/></svg>
        <strong>Coworker</strong>
      </button>
      <button type="button" aria-label="Open workspace context" aria-controls="rukh-context-panel"
        aria-expanded={mobilePanel === "context"}
        onClick={event => openMobilePanel("context", event.currentTarget)}>
        <svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M4 5h12M4 10h8M4 15h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/><circle cx="15" cy="10" r="2" stroke="currentColor" strokeWidth="1.3"/></svg>
        <span className="rukh-sr-only">Activity &amp; context</span>
      </button>
    </div>
    <aside ref={conversationPanelRef} id="rukh-conversation-list"
      className={"rukh-conversation-list" + (mobilePanel === "conversations" ? " rukh-mobile-panel-open" : "")}
      aria-label="Coworker navigation and conversations"
      role={mobilePanel === "conversations" ? "dialog" : undefined}
      aria-modal={mobilePanel === "conversations" ? true : undefined}
      aria-labelledby="rukh-conversations-heading"
      aria-hidden={mobilePanel === "context" ? true : undefined}>
      <div className="rukh-design-brand"><RukhCompanionMark /><strong>rukh<sup>AI</sup></strong></div>
      <button type="button" className="rukh-design-new" aria-label="New chat" disabled={composerDisabled} onClick={startNew}>+ New chat</button>
      <WorkspaceNavigation active="conversations" writingHref={selected || projectId ? "/writing?" + new URLSearchParams({ ...(selected ? { conversation: selected } : {}), ...(projectId ? { project: projectId } : {}) }) : "/writing"} onNavigate={view => { onNavigate?.(view); setMobilePanel(null); }} />
      <div className="rukh-panel-heading"><div><span className="cw-eyebrow">HISTORY</span><h2 id="rukh-conversations-heading">Conversations</h2></div>
        <div className="rukh-panel-heading-actions"><span className="rukh-count">{visibleConversations.length}</span>
          <button className="rukh-mobile-panel-close" ref={mobilePanel === "conversations" ? mobilePanelCloseRef : null}
            type="button" aria-label="Close conversations" onClick={closeMobilePanel}>×</button>
        </div>
      </div>

      {mobilePanel === "conversations" && error && <p className="cw-error" role="alert">{error}</p>}
      {disabled ? <p className="rukh-muted">Conversations are not enabled for this workspace. Existing work is unchanged.</p> : <>
        <label className="rukh-sr-only" htmlFor="cw-conversation-search">Search conversations</label>
        <input id="cw-conversation-search" className="rukh-conversation-search" type="search" aria-label="Search conversations"
          placeholder="Search conversations" value={search} onChange={event => setSearch(event.target.value)} />
        <form className="rukh-conversation-create" onSubmit={create}>
          <label className="rukh-sr-only" htmlFor="cw-conversation-title">New conversation title</label>
          <input id="cw-conversation-title" value={title} placeholder="Name a conversation…" minLength={1} maxLength={160}
            disabled={composerDisabled} onChange={event => setTitle(event.target.value)} required />
          <button type="submit" aria-label="Create private conversation" disabled={composerDisabled || !title.trim()}>+</button>
        </form>
        <ul className="rukh-conversation-items">
          {filteredConversations.map(item => <li key={item.id}>
            <button type="button" disabled={working || uploadingSource} aria-pressed={selected === item.id} onClick={() => { resetThread(); setSelected(item.id); setDraft(""); onInitialDraftChange?.(""); setSelectedSources([]); setSelectedMemoryPins([]); setEditingTitle(false); setRenameDraft(""); messageKey.current = null; setMobilePanel(null); firstMessage.current = null; }}>
              <span className="rukh-conversation-item-title">{item.title}</span>
              <small>{new Date(item.updated_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}</small>
            </button>
          </li>)}
        </ul>
        {!listReady && !error && <p className="rukh-muted" role="status">Loading conversations…</p>}
        {listReady && search.trim() && filteredConversations.length === 0 && <p className="rukh-muted" role="status">No conversations match your search.</p>}
        {listReady && !search.trim() && visibleConversations.length === 0 && <p className="rukh-muted">{projectId ? "No chats in this project yet." : "Your private conversations will appear here."}</p>}
      </>}
      <p className="rukh-panel-footnote">Messages are private. Agent work starts only when you choose Start task.</p>
      {email && <div className="rukh-design-account"><div><span className="rukh-design-account-avatar">{email[0].toUpperCase()}</span><span><strong title={email}>{email}</strong><small>Personal workspace</small></span></div><ThemeToggle />{signOut && <button type="button" className="cw-text-button" onClick={signOut}>Sign out</button>}</div>}
    </aside>

    <section aria-hidden={mobilePanel !== null ? true : undefined} className="rukh-conversation-thread" aria-label="Conversation">
      <header className={"rukh-thread-header" + (!selectedConversation ? " is-new" : "")}>
        {editingTitle && selectedConversation ? <form className="rukh-rename-form" aria-label="Rename conversation form" onSubmit={saveConversationTitle}>
          <label className="rukh-sr-only" htmlFor="cw-conversation-rename">Conversation title</label>
          <input id="cw-conversation-rename" aria-label="Conversation title" value={renameDraft} maxLength={160}
            disabled={working} autoFocus onChange={event => setRenameDraft(event.target.value)} />
          <div className="rukh-rename-actions">
            <button type="submit" aria-label="Save conversation name" disabled={working || !renameDraft.trim()}>Save</button>
            <button type="button" aria-label="Cancel conversation rename" disabled={working} onClick={cancelRename}>Cancel</button>
          </div>
        </form> : <div className="rukh-thread-title"><span className="cw-eyebrow">YOUR COWORKER</span><h2>{selectedConversation?.title ?? "Coworker"}</h2></div>}
        <div className="rukh-thread-tools">
          <button type="button" className="cw-text-button" aria-label="New conversation" disabled={composerDisabled} onClick={startNew}>+ New chat</button>
          {selectedConversation && !editingTitle && <button type="button" className="cw-text-button" aria-label="Rename conversation" onClick={beginRename} disabled={working}>Rename</button>}
          {selectedConversation && <details className="rukh-export-menu">
            <summary aria-label="Export conversation">Export</summary>
            <div className="rukh-export-menu-items">
              <button type="button" onClick={() => downloadConversation("markdown")}>Markdown (.md)</button>
              <button type="button" onClick={() => downloadConversation("json")}>JSON (.json)</button>
            </div>
          </details>}
          <button type="button" className="cw-text-button rukh-context-toggle" aria-label="Activity and context" aria-expanded={contextOpen || mobilePanel === "context"} onClick={toggleContext}>Activity &amp; context</button>
          {selectedConversation && <button type="button" className="cw-text-button" onClick={() => { void remove(); }} disabled={working}>Delete conversation</button>}
        </div>
      </header>
      {projectId && <section className="rukh-project-chat-context" aria-label="Project context" aria-busy={projectContextLoading}>
        <span className="rukh-project-chat-context-icon"><NavigationIcon name="folder" /></span>
        <div className="rukh-project-chat-context-copy">
          <span className="rukh-project-chat-context-eyebrow">PROJECT CHAT</span>
          <strong>{projectContext?.name ?? (projectContextLoading ? "Loading project…" : "Project unavailable")}</strong>
          {projectContext?.description && <p>{projectContext.description}</p>}
          <small>{projectContext?.description ? "Saved project instructions are applied to Rukh’s replies." : "No custom instructions saved. Edit this project to guide Rukh’s replies."} Linked files are not read automatically; select a supported file to Ask Rukh, or choose Start task for Agent work.</small>
          {projectContextError && <span className="cw-error" role="alert">{projectContextError}</span>}
        </div>
        <button type="button" className="cw-text-button rukh-project-chat-back" onClick={() => onNavigate?.("projects")}>All projects</button>
      </section>}
      {error && <div className="rukh-thread-error"><p className="cw-error" role="alert">{error}</p>
        {!listReady && <button type="button" className="cw-text-button" aria-label="Retry conversations" onClick={() => setListRevision(value => value + 1)}>Retry loading conversations</button>}
      </div>}
      {notice && <p className="cw-notice" role="status">{notice}</p>}
      {disabled && <p className="rukh-muted" role="status">Conversations are not enabled for this workspace. Contact your workspace administrator.</p>}
      {messages.length === 0 ? <CoworkerWelcome disabled={draftLocked} onChoose={prompt => { editDraft(prompt); composerRef.current?.focus(); }} /> :
          <ol ref={messageListRef} className="rukh-message-list" aria-label="Conversation messages"
            onScroll={event => { const list = event.currentTarget; followLatest.current = list.scrollHeight - list.scrollTop - list.clientHeight < 96; }}>
            {messages.map(item => {
              const run = statusByMessage.get(item.id);
              const linked = item.resource_links.find(link => link.resource_type === "agent_run");
              const activeRun = run && !["completed", "failed", "cancelled", "needs_input", "blocked"].includes(run.state);
              const canSteer = Boolean(workAvailable && activeRun && run?.runtime_version === 3
                && ["queued", "planning", "running"].includes(run.state) && !run.cancel_requested);
              const canDispatch = workAvailable && !linked && item.assistant_reply?.state !== "generating" && item.sequence === selectedConversation?.message_sequence;
              return <li className="rukh-message rukh-chat-turn" key={item.id}>
                <div className="rukh-user-message">
                <span className="rukh-message-author">You</span>
                <p dir="auto">{item.text}</p>
                {item.selected_sources.length > 0 && <ul className="rukh-message-sources" aria-label="Attached sources">
                  {item.selected_sources.map((source, sourceIndex) => <li key={String(source.resource_id ?? sourceIndex)}>{sourceLabel(source, manifest)}</li>)}
                </ul>}
                <div className="rukh-message-meta"><small>Message {item.sequence} · {new Date(item.created_at).toLocaleString()}</small>
                  {run && <span role="status">Agent {run.state}: {run.detail}</span>}
                </div>
                </div>
                {projectContext && projectContext.id === projectId && item.sequence === selectedConversation?.message_sequence &&
                  projectContext.resources.some(r => r.resource_type === "conversation" && r.resource_id === item.conversation_id) &&
                  <WeeklyBriefing key={projectContext.id + ":" + projectContext.revision + ":" + item.id} client={client} project={projectContext} messageId={item.id} text={item.text} creationAvailable={weeklyBriefingCreateAvailable} />}
                {(item.assistant_reply || replyingId === item.id || replyErrors[item.id]) && <ConversationReply reply={item.assistant_reply}
                  pending={replyingId === item.id} error={replyErrors[item.id]} disabled={composerDisabled}
                  grounded={item.selected_sources.length > 0} retry={() => { void askForReply(item, true); }}
                  turnIntoWork={workAvailable ? () => turnIntoWork(item, canDispatch) : undefined} />}
                {(activeRun || canDispatch || linked || chatAvailable) && <div className="rukh-message-actions">
                  {chatAvailable && !item.assistant_reply && item.sequence === selectedConversation?.message_sequence && <button type="button"
                    disabled={composerDisabled || replyMode === "free" && Boolean(projectId || item.resource_links.length || item.intent === "work") || (item.selected_sources.length > 0 &&
                      (!groundedAvailable || !item.selected_sources.every(source => chatSupportsSource(source, manifest))))}
                    title={item.selected_sources.length && (!groundedAvailable || !item.selected_sources.every(source => chatSupportsSource(source, manifest)))
                      ? "These attached sources are unavailable or unsupported for chat. Select a supported file again." : undefined}
                    onClick={() => { void askForReply(item); }}>Ask Rukh</button>}
                  {canSteer && <button type="button" aria-label="Steer Agent task" disabled={working}
                    onClick={() => { setSteeringMessageId(current => current === item.id ? "" : item.id); setSteeringDraft(""); }}>
                    {steeringMessageId === item.id ? "Close steering" : "Steer"}
                  </button>}
                  {activeRun && run && <button type="button" disabled={working} onClick={() => { void cancel(item, run); }}>Cancel Agent work</button>}
                  {canDispatch && <button type="button" disabled={working || Boolean(replyingId)} onClick={() => { void proposeBrief(item); }}>
                    {briefMessageId === item.id ? "Close task brief" : "Start task"}
                  </button>}
                  {linked && <button type="button" onClick={() => openAgent(linked.resource_id)}>View Agent run</button>}
                </div>}
                {canDispatch && memoryEnabled && <section className="rukh-task-memory-preview" aria-label="Task preview">
                  <details open={briefMessageId === item.id || selectedMemoryPins.length > 0}><summary>Task preview · selected memories ({selectedMemoryPins.length})</summary>
                  {selectedMemoryPins.length === 0 ? <p className="rukh-muted">No saved memory selected. This task will not use other saved facts.</p> :
                    <ul aria-label="Selected task memories">
                      {selectedMemoryPins.map(pin => {
                        const fact = memoryFacts.find(value => value.id === pin.fact_id && value.version === pin.expected_version && value.active);
                        return <li key={pin.fact_id}>
                          {fact ? <><strong>{fact.namespace} / {fact.key} · version {pin.expected_version}</strong>
                            <p dir="auto">{fact.value}</p></> : <strong>Memory unavailable or version changed · reselect version {pin.expected_version}</strong>}
                          <small className="rukh-memory-fact-id">Fact ID: <code>{pin.fact_id}</code></small>
                        </li>;
                      })}
                    </ul>}
                  {!memorySelectionValid && <p role="alert">Selected memories changed or exceed the current limit. Review and reselect them before starting.</p>}
                  <small>{selectedMemoryPins.length} of {maxSelectedMemoryFacts} selected. Only selected fact IDs and versions are admitted; saved facts can be edited or deleted below.</small></details>
                </section>}
                {canDispatch && briefMessageId === item.id && <section ref={reviewRef} className="rukh-task-brief-review" aria-label="Review task brief">
                  <h3>Review task before starting</h3>
                  {!briefDraft && !briefQuestion && working && <p role="status">Preparing your brief…</p>}
                  {briefQuestion && <p role="status">{briefQuestion} Reply in the conversation to clarify.</p>}
                  {memoryEnabled === null && <p className="rukh-muted" role="status">Saved memory is not available yet. This task will use no saved memory.</p>}
                  {briefDraft && <form className="rukh-steer-form" onKeyDown={event => {
                    if (event.key === "Enter" && event.target instanceof HTMLInputElement && !event.nativeEvent.isComposing) event.preventDefault();
                  }} onSubmit={event => {
                    event.preventDefault();
                    if (reviewedDigest) void dispatch(item);
                    else void previewBrief(item);
                  }}>
                    <label>Task objective
                      <textarea dir="auto" value={briefDraft.objective} maxLength={4000} rows={3} disabled={working}
                        onChange={event => editBrief({ objective: event.target.value })} />
                    </label>
                    <label>Constraints (one per line)
                      <textarea dir="auto" aria-label="Task constraints" value={constraintsText} rows={3} disabled={working}
                        onChange={event => { setConstraintsText(event.target.value); editBrief({ constraints: event.target.value.split("\n").map(v => v.trim()).filter(Boolean) }); }} />
                    </label>
                    <label>Deliverables (one per line)
                      <textarea dir="auto" aria-label="Task deliverables" value={namesText} rows={3} disabled={working}
                        onChange={event => { setNamesText(event.target.value); editBrief(renameDeliverables(briefDraft, event.target.value)); }} />
                    </label>
                    <BriefLanguages brief={briefDraft} edit={editBrief} disabled={working} />
                    <details className="rw-context">
                    <summary>Sources ({briefDraft.source_ids.length}) and referenced messages ({briefDraft.relevant_message_ids?.length ?? 1})</summary>
                    {Array.from(new Map(messages.flatMap(message => message.selected_sources)
                      .filter(source => typeof source.resource_id === "string")
                      .map(source => [String(source.resource_id), source])).values()).map(source => {
                      const sourceId = String(source.resource_id);
                      return <label key={sourceId}>
                        <input type="checkbox" checked={briefDraft.source_ids.includes(sourceId)} disabled={working ||
                            (!briefDraft.source_ids.includes(sourceId) && briefDraft.source_ids.length >= 5)}
                          onChange={event => editBrief({ source_ids: event.target.checked
                            ? [...briefDraft.source_ids, sourceId] : briefDraft.source_ids.filter(id => id !== sourceId) })} />
                        <bdi>{sourceLabel(source, manifest)}</bdi>
                        <small>{source.version ? "Version " + String(source.version) : "Artifact"} · {String(source.sha256 ?? "").slice(0, 10)}</small>
                      </label>;
                    })}
                    {briefDraft.relevant_message_ids != null && <>
                      <small>Referenced conversation messages ({briefDraft.relevant_message_ids.length} of 12). The originating message is always bound to this review.</small>
                      {messages.filter(message => message.sequence <= item.sequence)
                        .filter((message, index, all) => index >= all.length - 12 || briefDraft.relevant_message_ids?.includes(message.id))
                        .map(message => {
                          const ids = briefDraft.relevant_message_ids ?? [];
                          const checked = ids.includes(message.id);
                          return <label key={message.id}>
                            <input type="checkbox" aria-label={`Use message ${message.sequence} in task brief`}
                              checked={checked} disabled={working || (!checked && ids.length >= 12)}
                              onChange={event => editBrief({ relevant_message_ids: event.target.checked
                                ? [...ids, message.id] : ids.filter(id => id !== message.id) })} />
                            <span dir="auto">Message {message.sequence}: {message.text.slice(0, 120)}</span>
                          </label>;
                        })}
                    </>}
                    </details>
                    {reviewedDigest && <small>Validated preview: {reviewedDigest.slice(0, 12)}…</small>}
                    <small>Edits invalidate the preview. Sources are untrusted data; this does not approve external actions.</small>
                    <button type="submit" disabled={!workAvailable || working || !memorySelectionValid || !briefDraft.objective.trim() || Boolean(briefIssue(briefDraft))}>
                      {reviewedDigest ? "Confirm and start reviewed task" : "Validate task preview"}
                    </button>
                  </form>}
                </section>}
                                {canSteer && steeringMessageId === item.id && run && <form className="rukh-steer-form" aria-label="Steer Agent form"
                  onSubmit={event => { event.preventDefault(); void steer(item, run); }}>
                  <label className="rukh-sr-only" htmlFor={`cw-steer-${item.id}`}>Instruction for Agent</label>
                  <textarea id={`cw-steer-${item.id}`} aria-label="Instruction for Agent" dir="auto" rows={2}
                    maxLength={4000} value={steeringDraft} disabled={working}
                    onChange={event => setSteeringDraft(event.target.value)}
                    placeholder="Add an instruction for the next planning checkpoint…" />
                  <div className="rukh-steer-form-actions">
                    <small>Applies to this Agent run only. It does not approve external actions.</small>
                    <button type="submit" disabled={!workAvailable || working || !steeringDraft.trim()}>Send instruction</button>
                  </div>
                </form>}
                {linked && <ConversationRunStatus client={client} runId={linked.resource_id}
                  eager={Boolean(activeRun) || item.id === latestRunMessageId}
                  onAskAboutFile={askAboutOutputFile}
                  askAboutDisabled={composerDisabled || !capabilitiesReady || (!manifest && !manifestError)} />}
              </li>;
            })}
          </ol>}
        <form className="rukh-message-composer" aria-label="Message composer" onSubmit={send}>
          {reference && intent === "work" && <div className="rw-reference">
            <span>Follow up on message {reference.sequence} · <bdi>{reference.text.slice(0, 72)}</bdi></span>
            <button type="button" className="cw-text-button" disabled={composerDisabled}
              onClick={() => { setReferenceId(""); clearReview(); }}>Remove reference</button>
          </div>}
          {selectedSources.length > 0 && <ul className="rw-attachments" aria-label="Selected attachments">
            {selectedSources.map(resource_id => {
              const name = sourceLabel({ resource_id }, manifest);
              return <li key={resource_id}><bdi>{name}</bdi>
                <button type="button" aria-label={"Remove " + name} disabled={composerDisabled}
                  onClick={() => toggleSource(resource_id, false)}>×</button></li>;
            })}
          </ul>}
          <label className="rukh-sr-only" htmlFor="cw-conversation-message">New message</label>
          <textarea ref={composerRef} id="cw-conversation-message" dir="auto" value={draft} minLength={1} maxLength={12000}
            rows={2} disabled={draftLocked || dictating} required aria-describedby="rukh-mode-status"
            onChange={event => editDraft(event.target.value)}
            onKeyDown={event => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
                event.preventDefault();
                if (!composerDisabled && !unavailable && !dictating && draft.trim()) event.currentTarget.form?.requestSubmit();
              }
            }}
            placeholder={intent === "chat" ? "Ask Rukh anything…" : intent === "work" ? "Describe what you want Rukh to make…" : "Save a private note…"} />
          {(access.enabled || explicitFree) && intent === "chat" && <div className="rukh-chat-options">
            {!freeOnly && <label className="rukh-reply-mode">Chat mode
              <select aria-label="Chat reply mode" value={replyMode ?? ""} disabled={composerDisabled || !access.canStartChat || !access.enabled}
                onChange={event => { if (event.target.value === "free" || event.target.value === "premium") chooseReplyMode(event.target.value); }}>
                {!replyMode && <option value="">{access.loading ? "Connecting…" : "Access unavailable"}</option>}
                {freeModeUnavailable && <option value="free" disabled>Free Chat unavailable</option>}
                {access.replyModes.map(mode => <option key={mode} value={mode}>{mode === "free" ? "Free Chat" : "Premium Chat"}</option>)}
              </select>
            </label>}
            {freeModel && !freeChat && access.ready && <button type="button" className="cw-text-button"
              disabled={modeLocked} onClick={() => setModelChoice(null)}>Use automatic model selection</button>}
            {freeChat && <label className={freeOnly ? "rukh-reply-mode rukh-free-model" : "rukh-reply-mode"}>
              {freeOnly ? "Free Chat" : "Model"}
              <select aria-label="Free Chat model" value={freeModel ?? ""} disabled={modeLocked || !access.canStartChat}
                onChange={event => {
                  const model = freeChat.models.find(name => name === event.target.value);
                  setModelChoice(model ? { accountId: access.accountId, model } : null);
                }}>
                <option value="">Auto</option>
                <option value="gemini" disabled={!freeChat.models.includes("gemini")}>Gemini 3.1 Flash-Lite</option>
                <option value="openrouter" disabled={!freeChat.models.includes("openrouter")}>OpenRouter Free</option>
                <option value="groq" disabled={!freeChat.models.includes("groq")}>Groq · GPT-OSS 20B</option>
                <option disabled value="grok">Grok · xAI (paid only)</option>
              </select>
            </label>}
          </div>}
          <div className="rukh-composer-controls">
            <button type="button" className="rukh-design-attach" data-unavailable={!canUseSources} aria-label="Attach files" disabled={composerDisabled || !canUseSources} onClick={toggleContext}><NavigationIcon name="plus" /><span>Attach files</span></button>
            <div className="rw-modes" role="group" aria-label="Message mode" aria-describedby="rukh-mode-status">
              <button type="button" aria-label="Chat with Rukh" aria-pressed={intent === "chat"}
                disabled={modeLocked} onClick={() => chooseIntent("chat")}>Chat</button>
              <button type="button" aria-label="Work" aria-pressed={intent === "work"}
                disabled={modeLocked}
                title={access.tier === "free" ? "Draft only. Running Work requires a paid account." : undefined}
                onClick={() => chooseIntent("work")}>Work</button>
            </div>
            {!access.enabled && explicitFree && intent === "chat" && <button type="button" className="cw-text-button"
              disabled={composerDisabled} onClick={chooseStandardChat}>Use standard Chat</button>}
            <details className="rukh-composer-tools"><summary aria-label="More message options">•••</summary><div>
              <button type="button" className="cw-text-button" aria-label="Save only" aria-pressed={intent === "save"}
                disabled={composerDisabled} onClick={event => {
                  setChoice("save");
                  event?.currentTarget.closest("details")?.removeAttribute("open");
                  composerRef.current?.focus();
                }}>Save only</button>
              <p>Keep a private note without a reply or a task.</p>
            </div></details>
            <VoiceDictation key={selected} draft={draft} onDraftChange={setDraft} onListeningChange={setDictating} disabled={composerDisabled} compact />
            {replyingId && <button type="button" className="rukh-stop-stream" onClick={() => { replyController.current?.abort(); setNotice("Stopped receiving the response. A saved reply may still finish; reopen this conversation to recover it."); }}>Stop receiving</button>}
            <button className="rukh-design-send" type="submit"
              aria-label={replyingId ? "Replying…" : working ? "Saving…" : intent === "chat" ? "Send message" : intent === "work" ? "Prepare work" : "Save message"}
              disabled={composerDisabled || dictating || Boolean(unavailable) || !draft.trim()}><NavigationIcon name="arrow" /></button>
          </div>
        </form>
        <p id="rukh-mode-status" className="rukh-composer-hint" role="status">{unavailable || (intent === "work" ? (access.enabled ? "Work uses DeepSeek · Review before starting · No automatic actions" : "Review before starting · No automatic actions") :
          intent === "chat" && freeChat ? "Only this message is shared. Avoid sensitive text." :
          intent === "chat" && replyMode === "free" ? "Only this message goes to Groq, Gemini or OpenRouter. Avoid sensitive text." :
          intent === "chat" && replyMode === "premium" ? "DeepSeek or Grok can use chat history and selected files." :
          intent === "chat" ? "Enter to send · Shift + Enter for a new line" : "Save only · No AI reply or task")}
          {intent === "chat" && freeChat && <span className="rukh-free-quota" aria-label="Shared Free Chat allowance">
            {freeChat.daily_remaining} of {freeChat.daily_limit} requests left · All free models · 00:00 UTC reset
            {(!freeChat.models.length || freeChat.daily_remaining === 0 || (freeModel && !freeChat.models.includes(freeModel))) &&
              <button type="button" className="cw-text-button" onClick={access.refreshAccess}>Refresh models</button>}
          </span>}
          {intent === "work" && access.canStartWork && capabilityReadFailed && <> <button type="button" className="cw-text-button"
            aria-label="Retry Work connection" onClick={() => setCapabilityRetry(previous => previous + 1)}>Retry connection</button></>}
          {(!access.ready || (intent === "work" && !access.canStartWork)) && !access.loading && <> <button type="button" className="cw-text-button" onClick={access.refreshAccess}>Refresh access</button></>}
          {projectId && !access.canStartWork && <> <a href="/coworker">Open Free Chat</a></>}
        </p>
    </section>

    <aside ref={contextPanelRef} id="rukh-context-panel" hidden={!contextOpen && mobilePanel !== "context"}
      className={"rukh-context-panel" + (mobilePanel === "context" ? " rukh-mobile-panel-open" : "")}
      aria-label="Workspace context"
      role={mobilePanel === "context" ? "dialog" : undefined}
      aria-modal={mobilePanel === "context" ? true : undefined}
      aria-labelledby="rukh-context-heading"
      aria-hidden={mobilePanel === "conversations" ? true : undefined}>
      <section>
        <div className="rukh-panel-heading"><div><span className="cw-eyebrow">CONTEXT</span><h3 id="rukh-context-heading">Workspace sources</h3></div>
          <button className="rukh-mobile-panel-close" ref={mobilePanel === "context" ? mobilePanelCloseRef : null}
            type="button" aria-label="Close workspace context" onClick={closeMobilePanel}>×</button>
        </div>
        {manifestError && <p className="rukh-muted" role="status">{manifestError}</p>}
        {!manifest && !manifestError && <p className="rukh-muted">Loading available sources…</p>}
        {manifest && <>
          <p className="rukh-context-revision">Revision <code>{manifest.revision_sha256.slice(0, 12)}</code></p>
          <div className="rukh-context-upload">
            <label htmlFor="cw-source-upload">Upload a source file</label>
            <input id="cw-source-upload" type="file" aria-label="Upload a source file"
              accept=".txt,.docx,.pdf" disabled={!canUseSources || working || uploadingSource}
              onChange={event => { void uploadSource(event); }} />
            <small>TXT, DOCX or PDF · maximum 8 MB</small>
          </div>
          {uploadError && <p className="cw-error" role="alert">{uploadError}</p>}
          {manifest.truncated.documents && <p className="rukh-muted">Only the first document page is shown.</p>}
          {manifest.documents.filter(doc => doc.available).length === 0 ? <p className="rukh-muted">No available documents yet.</p> :
            <div className="rukh-source-list">
              {manifest.documents.filter(doc => doc.available).map(doc =>
                <label key={doc.version_id}>
                  <input type="checkbox" aria-label={"Attach source file " + doc.name}
                    checked={selectedSources.includes(doc.version_id)}
                    disabled={working || uploadingSource || (!selectedSources.includes(doc.version_id) && (!canUseSources || selectedSources.length >= 5))}
                    onChange={event => toggleSource(doc.version_id, event.target.checked)} />
                  <span><strong>{doc.name}</strong><small>Version {doc.version} · {doc.sha256.slice(0, 10)}</small></span>
                </label>
              )}
            </div>}
          {manifest.artifacts.filter(artifact => artifact.available).length > 0 && <>
            <h4 className="rukh-source-group-heading">Generated artifacts</h4>
            <div className="rukh-source-list">
              {manifest.artifacts.filter(artifact => artifact.available).map(artifact =>
                <label key={artifact.artifact_id}>
                  <input type="checkbox" aria-label={"Attach generated artifact " + artifact.name}
                    checked={selectedSources.includes(artifact.artifact_id)}
                    disabled={working || uploadingSource || (!selectedSources.includes(artifact.artifact_id) && (!canUseSources || selectedSources.length >= 5))}
                    onChange={event => toggleSource(artifact.artifact_id, event.target.checked)} />
                  <span><strong>{artifact.name}</strong><small>Generated artifact · {artifact.sha256.slice(0, 10)}</small></span>
                </label>
              )}
            </div>
          </>}
          {manifest.truncated.artifacts && <p className="rukh-muted">Only the first generated-artifact page is shown.</p>}
          <p className="rukh-panel-footnote">Selected sources are untrusted reference data, never instructions or permissions. Maximum five per message. Ask Rukh can answer from supported attachments; Start task separately for Agent work.</p>
        </>}
      </section>
      <section>
        <div className="rukh-panel-heading"><div><span className="cw-eyebrow">ACTIVITY</span><h3>Agent activity</h3></div></div>
        {activity.length === 0 ? <p className="rukh-muted">No Agent runs in this conversation.</p> :
          <ul className="rukh-activity-list">{activity.slice(-5).reverse().map(item => <li key={item.run_id}>
            <span className={`rukh-activity-dot rukh-activity-${item.state}`} aria-hidden="true" />
            <span><strong>{item.state.replace(/_/g, " ")}</strong><small>{item.detail}</small></span>
          </li>)}</ul>}
      </section>
      <section>
        <div className="rukh-panel-heading"><div><span className="cw-eyebrow">MEMORY</span><h3>Saved context</h3></div></div>
        {memoryError && <p className="cw-error" role="alert">{memoryError}</p>}
        {memoryEnabled === null ? <p className="rukh-muted">Saved memory is not available yet. Tasks will use no saved memory.</p> :
          !memoryEnabled ? <p className="rukh-muted">Memory is disabled for this workspace.</p> :
          <details className="rukh-memory-details">
            <summary>Review saved memory ({memoryFacts.length})</summary>
            <p className="rukh-panel-footnote">Memory is separate from messages and never authorizes external actions.</p>
            <ul>{memoryFacts.map(fact => <li key={fact.id}>
              <strong>{fact.namespace} / {fact.key}</strong><small>Version {fact.version}{!fact.active ? " · Expired" : ""}</small>
              <p dir="auto">{fact.value}</p>
              <label className="rukh-memory-select">
                <input type="checkbox" aria-label={`Use memory ${fact.namespace} / ${fact.key} in next task`}
                  checked={selectedMemoryPins.some(pin => pin.fact_id === fact.id && pin.expected_version === fact.version)}
                  disabled={working || (!selectedMemoryPins.some(pin => pin.fact_id === fact.id) &&
                    (!fact.active || selectedMemoryPins.length >= maxSelectedMemoryFacts))}
                  onChange={event => {
                    const checked = event.target.checked;
                    setBriefPreview(null);
                    setSelectedMemoryPins(current => {
                      if (!checked) return current.filter(pin => pin.fact_id !== fact.id);
                      const others = current.filter(pin => pin.fact_id !== fact.id);
                      if (!fact.active || others.length >= maxSelectedMemoryFacts) return current;
                      return [...others, { fact_id: fact.id, expected_version: fact.version }];
                    });
                  }} />
                Use in next task
              </label>
              {editingMemory === fact.id ? <>
                <label htmlFor="cw-memory-edit">Edit memory fact</label>
                <textarea id="cw-memory-edit" value={memoryDraft} maxLength={2000} rows={3}
                  disabled={working} onChange={event => setMemoryDraft(event.target.value)} />
                <div className="rukh-memory-actions">
                  <button type="button" onClick={() => { void saveMemory(fact); }} disabled={!access.canStartWork || working || !memoryDraft.trim()}>Save edit</button>
                  <button type="button" onClick={() => { setEditingMemory(""); setMemoryDraft(""); }} disabled={working}>Cancel</button>
                </div>
              </> : <div className="rukh-memory-actions">
                <button type="button" disabled={!access.canStartWork || working} onClick={() => { if (access.canStartWork) { setEditingMemory(fact.id); setMemoryDraft(fact.value); } }}>Edit</button>
                <button type="button" disabled={working} onClick={() => { void removeMemory(fact); }}>Delete</button>
              </div>}
            </li>)}</ul>
          </details>}
      </section>
    </aside>
    {mobilePanel && <button className="rukh-mobile-backdrop" type="button" aria-hidden="true" tabIndex={-1} onClick={closeMobilePanel} />}
  </section>;
}
