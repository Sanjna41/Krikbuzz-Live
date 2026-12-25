import { useEffect, useRef, useState } from "react";
import { api, socketUrl } from "./api";
import type { Ball, Connection } from "./types";
import { useAuth } from "./AuthContext";

type Mode = "snapshot" | "history";
interface FeedState {
  balls: Ball[];
  loading: boolean;
  error: string | null;
  connection: Connection;
  hasOlder: boolean;
  olderLoading: boolean;
  olderError: string | null;
}

const initial: FeedState = {
  balls: [], loading: true, error: null, connection: "RECONNECTING",
  hasOlder: false, olderLoading: false, olderError: null,
};

export function useLiveFeed(id: string, mode: Mode, chat = false) {
  const { token } = useAuth();
  const [state, setState] = useState<FeedState>(initial);
  const [attempt, setAttempt] = useState(0);
  const [chatRevision, setChatRevision] = useState(0);
  const loadOlderRef = useRef<() => void>(() => {});

  useEffect(() => {
    const abort = new AbortController();
    let disposed = false;
    let initialized = false;
    let loading = false;
    let last = 0;
    let failures = 0;
    let socket: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let first = 0;
    let olderLoading = false;
    setState(initial);

    function schedule() {
      if (disposed || timer) return;
      const online = navigator.onLine;
      setState(s => ({ ...s, connection: online ? "RECONNECTING" : "DISCONNECTED" }));
      if (!online) return;
      const delay = Math.min(8000, 500 * 2 ** Math.min(failures++, 4));
      timer = setTimeout(() => { timer = undefined; connect(); }, delay);
    }


    function connect() {
      if (disposed || !initialized || socket || !navigator.onLine) {
        if (!disposed && !navigator.onLine) {
          setState(s => ({ ...s, connection: "DISCONNECTED" }));
        }
        return;
      }


      setState(s => ({ ...s, connection: "RECONNECTING" }));

      const ws = new WebSocket(socketUrl(id, last), chat ? ["krikbuzz.chat.v1"] : []);
      socket = ws;
      let ready = false;

      ws.onopen = () => {
        if (disposed || socket !== ws) return;
        ws.send(JSON.stringify(token ? { type: "auth", token } : { type: "auth" }));
      };

      ws.onmessage = message => {
        if (disposed || socket !== ws) return;

        try {
          const event = JSON.parse(String(message.data));

          if (event.type === "ready") {
            ready = true;
            failures = 0;
            if (chat) setChatRevision(n => n + 1);

            setState(s => ({
              ...s,
              connection: "LIVE",
              error: null,
            }));
            return;
          }

          if (!ready) {
            ws.close();
            return;
          }

          if (event.type === "error") {
            ws.close();
            return;
          }
          if (chat && event.type === "chat" && event.match_id === id) {
            // Reconcile from PostgreSQL rather than advancing a cursor from a notification.
            setChatRevision(n => n + 1);
            return;
          }

          if (
            event.type !== "ball" ||
            event.match_id !== id ||
            !Number.isSafeInteger(event.seq) ||
            event.seq <= 0
          ) {
            return;
          }

          if (event.seq <= last) return;

          if (event.seq !== last + 1) {
            ws.close();
            return;
          }

          last = event.seq;

          setState(s => ({
            ...s,
            balls: mode === "snapshot" ? [event] : [...s.balls, event],
          }));
        } catch {
          ws.close();
        }
      };

      ws.onerror = () => ws.close();

      ws.onclose = event => {
        if (socket !== ws) return;

        socket = null;

        if (event.code === 1008) {
          setState(s => ({
            ...s,
            connection: "DISCONNECTED",
            error: "Live connection rejected. Please sign in again or refresh the match.",
          }));
          return;
        }

        schedule();
      };
    }
    async function load() {
      if (loading || disposed) return;
      loading = true;
      setState(s => ({ ...s, loading: true, error: null }));
      try {
        const page = mode === "history" ? await api.history(id, undefined, abort.signal) : null;
        const result = page ? page.balls
          : [(await api.score(id, abort.signal)).ball].filter((b): b is Ball => b !== null);
        if (disposed) return;
        const unique = [...new Map(result.filter(b => b.match_id === id)
          .map(b => [b.seq, b] as const)).values()].sort((a, b) => a.seq - b.seq);
        last = unique.at(-1)?.seq ?? 0;
        first = unique[0]?.seq ?? 0;
        initialized = true;
        setState({ ...initial, balls: unique, loading: false, hasOlder: page?.has_older ?? false });
        connect();
      } catch (error) {
        if (!disposed) setState(s => ({
          ...s, loading: false, connection: "DISCONNECTED",
          error: error instanceof Error ? error.message : "Unable to load match data.",
        }));
      } finally {
        loading = false;
      }
    }

    loadOlderRef.current = () => {
      if (disposed || olderLoading || !first || mode !== "history") return;
      olderLoading = true;
      setState(s => ({ ...s, olderLoading: true, olderError: null }));
      void api.history(id, first, abort.signal).then(page => {
        if (disposed) return;
        const older = page.balls.filter(b => b.match_id === id && b.seq < first);
        if (older.length) first = older[0].seq;
        setState(s => ({
          ...s, balls: [...older, ...s.balls], hasOlder: page.has_older, olderLoading: false,
        }));
      }).catch(error => {
        if (!disposed) setState(s => ({
          ...s, olderLoading: false, olderError: error instanceof Error ? error.message : "Unable to load history.",
        }));
      }).finally(() => { olderLoading = false; });
    };

    function online() {
      if (timer) { clearTimeout(timer); timer = undefined; }
      if (!initialized) void load();
      else connect();
    }
    function offline() {
      if (timer) { clearTimeout(timer); timer = undefined; }
      if (socket) {
        const current = socket;
        socket = null;
        current.onclose = null;
        current.close();
      }
      setState(s => ({ ...s, connection: "DISCONNECTED" }));
    }
    window.addEventListener("online", online);
    window.addEventListener("offline", offline);
    void load();
    return () => {
      disposed = true;
      loadOlderRef.current = () => {};
      abort.abort();
      if (timer) clearTimeout(timer);
      window.removeEventListener("online", online);
      window.removeEventListener("offline", offline);
      if (socket) {
        socket.onclose = null;
        socket.onmessage = null;
        socket.close();
      }
    };
  }, [id, mode, attempt, token, chat]);

  return { ...state, chatRevision, retry: () => setAttempt(n => n + 1), loadOlder: () => loadOlderRef.current() };
}
