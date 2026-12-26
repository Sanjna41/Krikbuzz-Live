import type { Ball, Match } from "./types";

const apiBase = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

export interface InningsSummary {
  match_id: string;
  innings: number;
  status: "pending" | "ready" | "fallback" | "insufficient";
  statistics: {
    runs: number; wickets: number; legal_balls: number; overs: string; run_rate: number | null;
    bat_runs: number; extras: number; bowling_runs: number; fours: number; sixes: number;
  } | null;
  highlights: { over: number | null; text: string }[];
}

export interface Commentary {
  seq: number;
  innings: number;
  text: string;
  source: "ai" | "fallback";
}

async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${apiBase}${path}`, { signal });
  if (!response.ok) {
    if (response.status === 404) throw new Error("Match not found.");
    throw new Error("The cricket service is unavailable. Please try again.");
  }
  return response.json() as Promise<T>;
}

export const api = {
  inningsSummaries: (id: string, signal?: AbortSignal, before?: number) =>
    get<{ summaries: InningsSummary[] }>(
      `/api/matches/${encodeURIComponent(id)}/innings-summaries` +
      (before === undefined ? "" : `?before=${before}`), signal),
  commentary: (id: string, since: number, through: number, signal?: AbortSignal) =>
    get<{ commentary: Commentary[] }>(
      `/api/matches/${encodeURIComponent(id)}/commentary?since=${since}&through=${through}`, signal),
  matches: (signal?: AbortSignal) => get<Match[]>("/api/matches", signal),
  score: (id: string, signal?: AbortSignal) =>
    get<{ ball: Ball | null }>(`/api/matches/${encodeURIComponent(id)}/score`, signal),
  balls: (id: string, signal?: AbortSignal) =>
    get<{ balls: Ball[] }>(`/api/matches/${encodeURIComponent(id)}/balls?since=0`, signal),
  history: (id: string, before?: number, signal?: AbortSignal) =>
    get<{ balls: Ball[]; has_older: boolean }>(
      `/api/matches/${encodeURIComponent(id)}/history?limit=120${before ? `&before=${before}` : ""}`, signal),
};

export function socketUrl(id: string, since: number): string {
  const url = new URL(import.meta.env.VITE_WS_BASE_URL || "/ws", window.location.href);
  if (url.protocol === "http:" || url.protocol === "https:") {
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  }
  url.searchParams.set("matchId", id);
  url.searchParams.set("since", String(since));
  return url.toString();
}
