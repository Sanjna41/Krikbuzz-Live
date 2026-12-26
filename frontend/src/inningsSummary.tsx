import { useEffect, useRef, useState } from "react";
import { api, type InningsSummary } from "./api";

export function InningsSummaryPanel({ matchId }: { matchId: string }) {
  const [rows, setRows] = useState<InningsSummary[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const retry = useRef<() => void>(() => {});
  const loadOlder = useRef<() => void>(() => {});
  const [hasOlder, setHasOlder] = useState(false);
  const [olderLoading, setOlderLoading] = useState(false);
  const [olderError, setOlderError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    let olderPending = false;
    let olderLoaded = false;
    let oldest: number | undefined;
    setRows([]); setSelected(null); setLoading(true); setError("");
    setHasOlder(false); setOlderLoading(false); setOlderError("");
    async function load() {
      if (pending || controller.signal.aborted) return;
      pending = true;
      const request = new AbortController();
      const cancel = () => request.abort();
      controller.signal.addEventListener("abort", cancel, { once: true });
      const timer = window.setTimeout(cancel, 10000);
      try {
        const data = await api.inningsSummaries(matchId, request.signal);
        if (controller.signal.aborted) return;
        if (!olderLoaded) {
          oldest = data.summaries[data.summaries.length - 1]?.innings;
          setHasOlder(data.summaries.length === 50);
        }
        setRows(previous => {
          const merged = new Map(previous.map(row => [row.innings, row]));
          data.summaries.forEach(row => merged.set(row.innings, row));
          return [...merged.values()].sort((a, b) => b.innings - a.innings);
        });
        setSelected(previous => previous ?? data.summaries[0]?.innings ?? null);
        setError("");
      } catch {
        if (!controller.signal.aborted) setError("Unable to load innings summaries. Please retry.");
      } finally {
        window.clearTimeout(timer);
        controller.signal.removeEventListener("abort", cancel);
        pending = false;
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    async function older() {
      if (olderPending || oldest === undefined || controller.signal.aborted) return;
      olderPending = true; setOlderLoading(true); setOlderError("");
      const request = new AbortController();
      const cancel = () => request.abort();
      controller.signal.addEventListener("abort", cancel, { once: true });
      const timer = window.setTimeout(cancel, 10000);
      try {
        const data = await api.inningsSummaries(matchId, request.signal, oldest);
        if (controller.signal.aborted) return;
        setRows(previous => {
          const merged = new Map(previous.map(row => [row.innings, row]));
          data.summaries.forEach(row => merged.set(row.innings, row));
          return [...merged.values()].sort((a, b) => b.innings - a.innings);
        });
        olderLoaded = true;
        if (data.summaries.length) oldest = data.summaries[data.summaries.length - 1].innings;
        setHasOlder(data.summaries.length === 50);
      } catch {
        if (!controller.signal.aborted) setOlderError("Unable to load older innings. Please retry.");
      } finally {
        window.clearTimeout(timer);
        controller.signal.removeEventListener("abort", cancel);
        olderPending = false;
        if (!controller.signal.aborted) setOlderLoading(false);
      }
    }
    loadOlder.current = () => void older();
    retry.current = () => void load();
    void load();
    const timer = window.setInterval(() => void load(), 30000);
    return () => { controller.abort(); window.clearInterval(timer);
      retry.current = () => {}; loadOlder.current = () => {}; };
  }, [matchId]);

  const summary = rows.find(row => row.innings === selected);
  return <section className="panel innings-summary" aria-label="AI innings summary">
    <span className="eyebrow">MATCH INSIGHTS</span><h2>AI innings summary</h2>
    {loading ? <p className="muted" role="status">Loading innings summaries…</p> : null}
    {error && <p className="prediction-error" role="alert">{error}{" "}
      <button className="text-button" onClick={() => retry.current()}>Retry</button></p>}
    {!loading && !error && !rows.length && <p className="muted">Summaries appear after an innings is completed.</p>}
    {rows.length > 0 && <label className="match-selector">Innings
      <select value={selected ?? ""} onChange={e => setSelected(Number(e.target.value))}>
        {rows.map(row => <option key={row.innings} value={row.innings}>Innings {row.innings}</option>)}
      </select>
    </label>}
    {hasOlder && <button className="text-button" disabled={olderLoading}
      onClick={() => loadOlder.current()}>{olderLoading ? "Loading older innings…" : "Load older innings"}</button>}
    {olderError && <p role="alert">{olderError}</p>}
    {summary?.status === "pending" && <p className="muted" role="status">Summary is being prepared. Check back shortly.</p>}
    {summary?.statistics && Object.keys(summary.statistics).length > 0 && <p className="muted">
      {summary.statistics.runs}/{summary.statistics.wickets} · {summary.statistics.overs} overs
      {summary.statistics.run_rate !== null && " · RR " + summary.statistics.run_rate.toFixed(2)}
    </p>}
    {summary?.status === "fallback" && <p className="muted">Verified highlights · AI selection will be retried.</p>}
    {summary?.status === "ready" && <p className="muted">AI-selected highlights from recorded deliveries.</p>}
    {summary && summary.status === "insufficient" && <p className="muted">Three verified highlights are not yet available.</p>}
    {summary && summary.highlights.length > 0 && <ol className="innings-highlights">
      {summary.highlights.map((highlight, index) => <li key={index}>{highlight.text}</li>)}
    </ol>}
  </section>;
}
