import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "./AuthContext";
import { CommunityApiError, communityApi, type ChatMessage } from "./communityApi";

export function CommunityPanel({ matchId, chatRevision }: { matchId: string; chatRevision: number }) {
  const { token, user } = useAuth();
  const sendingRef = useRef(false);
  const messageList = useRef<HTMLDivElement>(null);
  const followLatest = useRef(true);
  const historyLoaded = useRef(false);
  const messagesRef = useRef<ChatMessage[]>([]);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [hasNewMessages, setHasNewMessages] = useState(false);
  const [text, setText] = useState("");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [chatError, setChatError] = useState("");
  const [chatLoading, setChatLoading] = useState(true);
  const [chatLoadError, setChatLoadError] = useState("");
  const [askError, setAskError] = useState("");
  const [sending, setSending] = useState(false);
  const [asking, setAsking] = useState(false);
  const [revision, setRevision] = useState(0);
  const refreshRef = useRef<() => void>(() => {});

  useEffect(() => {
    if (window.location.hash !== "#match-chat") return;
    const frame = window.requestAnimationFrame(() => document.getElementById("match-chat")?.scrollIntoView());
    return () => window.cancelAnimationFrame(frame);
  }, [matchId]);

  useEffect(() => {
    const controller = new AbortController();
    setChatLoading(true);
    setChatLoadError("");
    historyLoaded.current = false;
    messagesRef.current = [];
    followLatest.current = true;
    setHasNewMessages(false);
    setMessages([]);
    let pending = false;
    let again = false;
    let cursor: number | undefined;
    async function refresh() {
      if (pending) { again = true; return; }
      pending = true;
      try {
        do {
          again = false;
          const rows = await communityApi.chat(matchId, controller.signal, cursor);
          if (controller.signal.aborted) return;
          setChatLoadError("");
          cursor = rows.at(-1)?.id ?? cursor ?? 0;
          const existing = messagesRef.current;
          const existingIds = new Set(existing.map(row => row.id));
          const addedMessages = rows.some(row => !existingIds.has(row.id));
          const merged = new Map(existing.map(row => [row.id, row]));
          for (const row of rows) merged.set(row.id, row);
          const next = [...merged.values()].sort((a, b) => a.id - b.id);
          messagesRef.current = next;
          setMessages(next);
          if (historyLoaded.current && addedMessages && !followLatest.current) setHasNewMessages(true);
          historyLoaded.current = true;
          // An incremental page can contain at most 50 messages.
          if (rows.length === 50 && cursor !== undefined) again = true;
        } while (again && !controller.signal.aborted);
      } catch (err) {
        if (!controller.signal.aborted) setChatLoadError(err instanceof Error ? err.message : "Unable to load chat.");
      } finally {
        pending = false;
        if (!controller.signal.aborted) setChatLoading(false);
      }
    }
    refreshRef.current = () => void refresh();
    void refresh();
    const timer = window.setInterval(() => void refresh(), 4000);
    return () => { controller.abort(); window.clearInterval(timer); refreshRef.current = () => {}; };
  }, [matchId]);

  useEffect(() => { refreshRef.current(); }, [chatRevision, revision]);

  useEffect(() => {
    const list = messageList.current;
    if (list && followLatest.current) list.scrollTop = list.scrollHeight;
  }, [messages]);

  async function send(event: FormEvent) {
    event.preventDefault();
    if (!token || !text.trim() || sendingRef.current) return;
    sendingRef.current = true;
    setSending(true); setChatError("");
    try {
      await communityApi.send(matchId, text.trim(), token);
      setText(""); setRevision(n => n + 1);
    } catch (err) {
      const messages: Record<number, string> = {
        422: "Your message did not pass moderation. Please revise it before sending.",
        429: "You are sending messages too quickly. Please wait a few seconds.",
        503: "Chat moderation is temporarily unavailable. Please try again later.",
      };
      setChatError(err instanceof CommunityApiError ? messages[err.status] || err.message
        : "Unable to send your message. Please try again.");
    } finally { sendingRef.current = false; setSending(false); }
  }
  async function ask(event: FormEvent) {
    event.preventDefault();
    if (!question.trim() || asking) return;
    setAsking(true); setAskError(""); setAnswer("");
    try { setAnswer((await communityApi.ask(matchId, question.trim())).answer); }
    catch (err) { setAskError(err instanceof Error ? err.message : "Question failed."); }
    finally { setAsking(false); }
  }
  return <div className="prediction-stack">
    <section className="panel prediction-panel chat-panel" id="match-chat" aria-labelledby="match-chat-title">
      <span className="eyebrow">FAN ZONE</span><h2 id="match-chat-title">Match chat</h2>
      <p className="muted chat-intro">Discuss the match with other fans.</p>
      <div className="chat-scroll-shell">
      <div className="chat-window" ref={messageList} role="region" aria-label="Conversation history" tabIndex={0} onScroll={event => {
        const list = event.currentTarget;
        followLatest.current = list.scrollHeight - list.scrollTop - list.clientHeight < 48;
        if (followLatest.current) setHasNewMessages(false);
      }}>
        {messages.length ? <ol className="chat-list" aria-label="Conversation" aria-live="polite" aria-relevant="additions">{messages.map(m => {
          const own = m.user_id === user?.id;
          const date = new Date(m.created_at);
          return <li key={m.id} className={"chat-item" + (own ? " chat-item-own" : "")}>
            <div className="chat-bubble">
              <div className="chat-meta"><strong>{own ? (user?.name || "You") + " (you)" : "Fan #" + m.user_id}</strong>
                {!Number.isNaN(date.getTime()) && <time dateTime={m.created_at}>{date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>}
              </div>
              <p>{m.text}</p>
            </div>
          </li>;
        })}</ol> : chatLoading ? <p className="muted chat-state" role="status">Loading chat…</p>
          : !chatLoadError && <p className="muted chat-state">No messages yet. Start the conversation.</p>}
      </div>
      {hasNewMessages && <button type="button" className="chat-new-messages" onClick={() => {
        followLatest.current = true;
        setHasNewMessages(false);
        if (messageList.current) messageList.current.scrollTop = messageList.current.scrollHeight;
      }}>New messages ↓</button>}
      </div>
      {chatLoadError && <p className="prediction-error" role="alert">{chatLoadError}{" "}
        <button className="text-button" onClick={() => refreshRef.current()}>Retry chat</button></p>}
      {token ? <form className="community-form chat-composer" onSubmit={event => void send(event)}>
        <label>Message<textarea value={text} maxLength={500} onChange={e => setText(e.target.value)}
          placeholder="Write a message…" rows={2} required /></label>
        <button className="button button-primary" disabled={sending || !text.trim()}>{sending ? "Sending…" : "Send"}</button>
      </form> : <Link className="button button-secondary" to="/login">Sign in to chat</Link>}
      {chatError && <p className="prediction-error" role="alert">{chatError}</p>}
    </section>
    <section className="panel prediction-panel">
      <span className="eyebrow">MATCH INSIGHTS</span><h2>Ask the Match</h2>
      <form className="community-form" onSubmit={event => void ask(event)}>
        <label>Question<input value={question} maxLength={500} onChange={e => setQuestion(e.target.value)} required /></label>
        <button className="button button-primary" disabled={asking || !question.trim()}>{asking ? "Asking…" : "Ask"}</button>
      </form>
      {answer && <p role="status">{answer}</p>}
      {askError && <p className="prediction-error" role="alert">{askError}</p>}
    </section>
  </div>;
}
