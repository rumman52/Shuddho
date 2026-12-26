import { fetchWithTimeout, FetchTimeoutError } from "../lib/fetchWithTimeout";

export type ChatMessage = { role: "user" | "assistant"; content: string; truncated?: boolean };

export function isChatEntry({ pathname, search, hash }: Pick<Location, "pathname" | "search" | "hash">) {
  return !search && !hash && ["/", "/coworker", "/chat"].includes(pathname.replace(/\/+$/, "") || "/");
}

// Include only complete, recent turns from this page. No saved conversations or files.
export function recentMessages(history: ChatMessage[], current: ChatMessage): ChatMessage[] {
  let total = current.content.length;
  let start = history.length;
  while (start >= 2 && history.length - start < 8) {
    const answer = history[start - 1].content;
    total += history[start - 2].content.length + answer.length;
    if (total > 16000 || answer.length > 12000) break;
    start -= 2;
  }
  return [...history.slice(start), current].map(({ role, content }) => ({ role, content }));
}

export async function requestReply(history: ChatMessage[], current: ChatMessage, signal: AbortSignal): Promise<ChatMessage> {
  const response = await fetchWithTimeout("/api/chat", {
    method: "POST", signal, redirect: "error", mode: "same-origin", cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages: recentMessages(history, current) }),
  }, 55000);
  if (!response.ok) throw new ChatError(response.status);
  const result = await response.json();
  if (typeof result?.reply !== "string" || !result.reply.trim()) throw new ChatError(502);
  return { role: "assistant", content: result.reply, truncated: result.truncated === true };
}

class ChatError extends Error {
  constructor(readonly status: number) { super(); }
}

export function replyError(error: unknown): string {
  const status = error instanceof ChatError ? error.status : 0;
  if (status === 429) return "Too many messages. Wait a minute and try again.";
  if (status === 403) return "We couldn't verify this browser. Refresh the page and try again.";
  if (status === 413 || status === 400) return "Please shorten your message and try again.";
  if (error instanceof FetchTimeoutError || status === 504) return "The reply took too long. You can send your message again.";
  return "Chat is unavailable right now. Your message is still here. Please try again later.";
}
