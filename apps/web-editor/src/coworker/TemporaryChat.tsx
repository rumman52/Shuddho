import { useEffect, useRef, useState, type FormEvent } from "react";
import { RukhCompanionMark } from "./CoworkerWelcome";
import ThemeToggle from "../components/ThemeToggle";
import NavigationIcon from "./WorkspaceNavigationIcon";
import MarkdownMessage from "./MarkdownMessage";
import { replyError, requestReply, type ChatMessage } from "./temporaryChatClient";
import "./temporary-chat.css";

export default function TemporaryChat() {
  const [history, setHistory] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState<ChatMessage | null>(null);
  const [error, setError] = useState("");
  const active = useRef<AbortController | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const log = useRef<HTMLOListElement>(null);

  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => {
    const list = log.current;
    if (!list) return;
    if (pending) list.scrollTop = list.scrollHeight;
    else list.lastElementChild?.scrollIntoView({ block: "nearest" });
  }, [pending, history]);

  function stop() {
    active.current?.abort();
    active.current = null;
    setPending(null);
    if (pending) setDraft(pending.content);
    input.current?.focus();
  }

  function newChat() {
    stop();
    setHistory([]);
    setDraft("");
    setError("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (active.current || !draft.trim()) return;
    const message: ChatMessage = { role: "user", content: draft.trim() };
    const controller = new AbortController();
    active.current = controller;
    setPending(message);
    setError("");
    setDraft("");
    try {
      const answer = await requestReply(history, message, controller.signal);
      if (!controller.signal.aborted) setHistory([...history, message, answer]);
    } catch (failure) {
      if (controller.signal.aborted) return;
      setDraft(draft);
      setError(replyError(failure));
    } finally {
      if (!controller.signal.aborted) {
        active.current = null;
        setPending(null);
        input.current?.focus();
      }
    }
  }

  return <main className="rukh-coworker-app rukh-temporary" aria-label="Rukh AI Chat">
    <header className="rukh-design-header">
      <a className="rukh-design-brand" href="/workspaces" aria-label="All workspaces">
        <RukhCompanionMark /><strong>rukh<sup>AI</sup></strong>
      </a>
      <a className="rukh-saved" href="/coworker?view=conversations">Saved chats</a>
      <button type="button" className="rukh-design-new" aria-label="New chat" onClick={newChat}>+ New chat</button>
      <ThemeToggle />
    </header>
    {!history.length && !pending ? <section className="rukh-chat-welcome">
      <RukhCompanionMark />
      <h1>What’s on your mind?</h1>
      <p>Ask in Bangla, English or any language you prefer.</p>
    </section> : <ol ref={log} role="log" aria-label="Chat messages" aria-live="polite" className="rukh-chat-log">
      {(pending ? [...history, pending] : history).map((message, i) =>
        <li key={i} className={"rukh-chat-" + message.role}>
          {message.role === "user" ? <p dir="auto">{message.content}</p> : <>
            <strong>Rukh AI</strong>
            <MarkdownMessage content={message.content} />
            {message.truncated && <small>Reply shortened. Ask me to continue.</small>}
          </>}
        </li>)}
      {pending && <li role="status">Rukh is replying…</li>}
    </ol>}
    <div className="rukh-entry-bottom">
      {error && <p className="rukh-entry-error" role="alert">{error}</p>}
      <form className="rukh-entry-composer" aria-label="Start a conversation" onSubmit={submit}>
        <textarea ref={input} id="rukh-first-message" aria-label="Message Rukh AI" rows={2} dir="auto"
          placeholder="Message Rukh AI…" value={draft} maxLength={4000} readOnly={Boolean(pending)}
          onChange={event => { setDraft(event.target.value); setError(""); }}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
              event.preventDefault();
              if (!pending) event.currentTarget.form?.requestSubmit();
            }
          }} />
        <div className="rukh-entry-composer-footer">
          <span>Temporary chat</span>
          {pending
            ? <button type="button" key="stop" className="rukh-entry-send" aria-label="Stop reply" onClick={stop}>■</button>
            : <button type="submit" key="send" className="rukh-entry-send" aria-label="Send message" disabled={!draft.trim()}><NavigationIcon name="arrow" /></button>}
        </div>
      </form>
      <p className="rukh-entry-hint">Messages go to DeepSeek. Rukh clears this chat when you refresh or leave.</p>
    </div>
  </main>;
}
