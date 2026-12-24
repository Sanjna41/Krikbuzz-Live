import { useEffect, useState } from "react";
import { api, type Commentary } from "./api";

export function useCommentary(id: string | undefined, first: number | undefined, last: number | undefined) {
  const [entries, setEntries] = useState<Map<number, Commentary>>(new Map());
  useEffect(() => {
    setEntries(new Map());
    if (!id || first === undefined || last === undefined) return;
    const controller = new AbortController();
    let pending = false;
    async function refresh() {
      if (pending || controller.signal.aborted) return;
      pending = true;
      try {
        const rows: Commentary[] = [];
        for (let start = first! - 1; start < last!; start += 500) {
          const page = await api.commentary(id!, start, Math.min(start + 500, last!), controller.signal);
          rows.push(...page.commentary);
        }
        if (!controller.signal.aborted) setEntries(new Map(rows.map(row => [row.seq, row])));
      } catch {
        // Commentary is optional for the feed. Retry on the next poll.
      } finally {
        pending = false;
      }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 10000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [id, first, last]);
  return entries;
}
