import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "./AuthContext";
import { communityApi, type ChatMessage } from "./communityApi";

export function CommunityPanel({ matchId }: { matchId: string }) {
  const { token } = useAuth();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [text, setText] = useState("");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [chatError, setChatError] = useState("");
  const [askError, setAskError] = useState("");
  const [sending, setSending] = useState(false);
  const [asking, setAsking] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    async function refresh() {
      if (pending) return;
      pending = true;
      try {
        const rows = await communityApi.chat(matchId, controller.signal);
        if (!controller.signal.aborted) setMessages(rows);
      } catch {
        // Posting errors are shown separately. Keep the last received messages.
      } finally { pending = false; }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 4000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [matchId, revision]);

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
    <section className="panel prediction-panel">
      <span className="eyebrow">FAN ZONE</span><h2>Match chat</h2>
      {messages.length ? <ul className="community-messages">{messages.map(m =>
        <li key={m.id}><strong>Fan {m.user_id}</strong> · {m.text}</li>)}</ul>
        : <p className="muted">No messages yet.</p>}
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
