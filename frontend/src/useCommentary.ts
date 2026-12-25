import { useRef, useState, useEffect } from "react";
import { api, type Commentary } from "./api";

const POLL_MS = 15000;
const EMPTY = new Map<number, Commentary>();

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
          const page = await api.commentary(id!, since, Math.min(since + 500, endSeq), controller.signal);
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
