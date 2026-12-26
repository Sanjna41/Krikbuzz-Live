import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "./AuthContext";
import { communityApi, type ChatMessage } from "./communityApi";

export function CommunityPanel({ matchId, chatRevision }: { matchId: string; chatRevision: number }) {
  const { token } = useAuth();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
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
          setMessages(previous => {
            const merged = new Map(previous.map(row => [row.id, row]));
            for (const row of rows) merged.set(row.id, row);
            return [...merged.values()].sort((a, b) => a.id - b.id).slice(-50);
          });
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

  async function send(event: FormEvent) {
    event.preventDefault();
    if (!token || !text.trim() || sending) return;
    setSending(true); setChatError("");
    try {
      await communityApi.send(matchId, text.trim(), token);
      setText(""); setRevision(n => n + 1);
    } catch (err) { setChatError(err instanceof Error ? err.message : "Message failed."); }
    finally { setSending(false); }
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
    <section className="panel prediction-panel" id="match-chat" aria-labelledby="match-chat-title">
      <span className="eyebrow">FAN ZONE</span><h2 id="match-chat-title">Match chat</h2>
      {messages.length ? <ul className="community-messages">{messages.map(m =>
        <li key={m.id}><strong>Fan {m.user_id}</strong> · {m.text}</li>)}</ul>
        : chatLoading ? <p className="muted" role="status">Loading chat…</p>
          : !chatLoadError && <p className="muted">No messages yet.</p>}
      {chatLoadError && <p className="prediction-error" role="alert">{chatLoadError} {" "}
        <button className="text-button" onClick={() => refreshRef.current()}>Retry chat</button></p>}
      {token ? <form className="community-form" onSubmit={event => void send(event)}>
        <label>Message<input value={text} maxLength={500} onChange={e => setText(e.target.value)} required /></label>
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
