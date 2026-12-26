import { useRef, useState, useEffect } from "react";
import { api, type Commentary } from "./api";

const POLL_MS = 15000;
const REQUEST_TIMEOUT_MS = 6000;
const MAX_RECENT_PAGES = 2;

// Bound each read independently while retaining cancellation on unmount.
async function fetchCommentary(id: string, since: number, through: number, signal: AbortSignal) {
  const request = new AbortController();
  const cancel = () => request.abort();
  if (signal.aborted) cancel();
  else signal.addEventListener("abort", cancel, { once: true });
  let timedOut = false;
  const timer = window.setTimeout(() => { timedOut = true; request.abort(); }, REQUEST_TIMEOUT_MS);
  try {
    return await api.commentary(id, since, through, request.signal);
  } catch (err) {
    if (timedOut) throw new Error("Commentary took too long to load. Please retry.");
    if (!signal.aborted && err instanceof TypeError)
      throw new Error("Unable to connect to commentary. Please try again.");
    throw err;
  } finally {
    window.clearTimeout(timer);
    signal.removeEventListener("abort", cancel);
  }
}
const EMPTY = new Map<number, Commentary>();
const EMPTY_LIST: Commentary[] = [];

export function useCommentary(id: string | undefined, first: number | undefined, last: number | undefined) {
  const [state, setState] = useState<{
    id: string | undefined; entries: Map<number, Commentary>; loading: boolean; error: string | null;
  }>({ id: undefined, entries: EMPTY, loading: false, error: null });
  const [attempt, setAttempt] = useState(0);
  const range = useRef({ first, last });
  range.current = { first, last };
  const hasRange = first !== undefined && last !== undefined;

  useEffect(() => {
    if (!id || !hasRange) return;
    const controller = new AbortController();
    let pending = false;
    setState(previous => ({ id, entries: previous.id === id ? previous.entries : new Map(), loading: true, error: null }));

    async function refresh() {
      if (pending || controller.signal.aborted) return;
      const { first: startSeq, last: endSeq } = range.current;
      if (startSeq === undefined || endSeq === undefined) return;
      pending = true;
      try {
        const rows: Commentary[] = [];
        for (let since = startSeq - 1; since < endSeq; since += 500) {
          const page = await fetchCommentary(id!, since, Math.min(since + 500, endSeq), controller.signal);
          rows.push(...page.commentary);
        }
        if (!controller.signal.aborted) {
          setState({ id, entries: new Map(rows.map(row => [row.seq, row])), loading: false, error: null });
        }
      } catch (err) {
        if (!controller.signal.aborted) setState(previous => ({ ...previous, loading: false,
          error: err instanceof Error ? err.message : "Unable to load commentary." }));
      } finally {
        pending = false;
      }
    }

    void refresh();
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [id, hasRange, attempt]);

  const current = state.id === id && hasRange ? state : { entries: EMPTY, loading: hasRange, error: null };
  return { ...current, retry: () => setAttempt(n => n + 1) };
}


export function useRecentCommentary(id: string | undefined, innings: number | undefined, last: number | undefined) {
  const [state, setState] = useState<{
    id: string | undefined; innings: number | undefined; entries: Commentary[]; loading: boolean; error: string | null;
  }>({ id: undefined, innings: undefined, entries: EMPTY_LIST, loading: false, error: null });
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(last);
  latest.current = last;
  const hasRange = !!id && innings !== undefined && last !== undefined && last > 0;

  useEffect(() => {
    if (!id || innings === undefined || !hasRange) return;
    const controller = new AbortController();
    let pending = false;
    setState(previous => ({ id, innings, entries: previous.id === id && previous.innings === innings
      ? previous.entries : [], loading: true, error: null }));

    async function refresh() {
      const end = latest.current;
      if (pending || controller.signal.aborted || end === undefined || end < 1) return;
      pending = true;
      try {
        const found = new Map<number, Commentary>();
        // Limit work when the current innings has no commentary yet.
        for (let through = end, pageCount = 0; through > 0 && found.size < 6 && pageCount < MAX_RECENT_PAGES; pageCount++) {
          const since = Math.max(0, through - 500);
          const page = await fetchCommentary(id!, since, through, controller.signal);
          for (const row of page.commentary) {
            if (row.innings === innings && row.seq > since && row.seq <= through) found.set(row.seq, row);
          }
          through = since;
        }
        const entries = [...found.values()].sort((a, b) => a.seq - b.seq).slice(-6);
        if (!controller.signal.aborted && (latest.current === undefined || latest.current >= end))
          setState({ id, innings, entries, loading: false, error: null });
      } catch (err) {
        if (!controller.signal.aborted) setState(previous => ({ ...previous, loading: false,
          error: err instanceof Error ? err.message : "Unable to load commentary." }));
      } finally {
        pending = false;
      }
    }

    void refresh();
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [id, innings, hasRange, attempt]);

  const current = state.id === id && state.innings === innings && hasRange
    ? state : { entries: EMPTY_LIST, loading: hasRange, error: null };
  return { ...current, retry: () => setAttempt(n => n + 1) };
}
