const base = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

export type Bucket = "0-5" | "6-10" | "11+";
export interface Target { innings: number; over: number }
export interface Prediction {
  innings: number;
  id: number;
  over_number: number;
  bucket: Bucket;
  status: "pending" | "scored" | "void";
  points: number | null;
  actual_bucket: Bucket | null;
}
export interface Leader {
  rank: number;
  user_id: number;
  username: string;
  total_points: number;
  correct_predictions: number;
}

export class PredictionApiError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
    this.name = "PredictionApiError";
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(base + path, init);
  const data = await response.json().catch(error => {
    if (init.signal?.aborted) throw error;
    return null;
  });
  if (!response.ok) {
    throw new PredictionApiError(response.status, typeof data?.detail === "string" ? data.detail :
      response.status === 422 ? "Please check your prediction." : "Unable to load predictions. Please try again.");
  }
  return data as T;
}

// Bound reads, including response-body parsing. Submissions are never retried.
export const PREDICTION_READ_TIMEOUT_MS = 8000;

async function read<T>(path: string, init: RequestInit = {}): Promise<T> {
  const controller = new AbortController();
  const parent = init.signal;
  const cancel = () => controller.abort();
  if (parent?.aborted) cancel();
  else parent?.addEventListener("abort", cancel, { once: true });
  let timedOut = false;
  const timer = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, PREDICTION_READ_TIMEOUT_MS);
  try {
    return await request<T>(path, { ...init, signal: controller.signal });
  } catch (error) {
    if (timedOut) throw new Error("Prediction request timed out. Please try again.");
    throw error;
  } finally {
    window.clearTimeout(timer);
    parent?.removeEventListener("abort", cancel);
  }
}

const path = (id: string) => `/api/matches/${encodeURIComponent(id)}`;
const bearer = (token: string) => ({ Authorization: `Bearer ${token}` });

export const predictionApi = {
  options: (id: string, signal?: AbortSignal) =>
    read<{ buckets: Bucket[]; target: Target | null }>(path(id) + "/prediction-options", { signal }),
  mine: (id: string, token: string, signal?: AbortSignal) =>
    read<Prediction[]>(path(id) + "/predictions/me", { headers: bearer(token), signal }),
  leaderboard: (id: string, signal?: AbortSignal) =>
    read<Leader[]>(path(id) + "/leaderboard", { signal }),
  submit: (id: string, target: Target, bucket: Bucket, token: string) =>
    request<Prediction>(path(id) + "/predictions", {
      method: "POST", headers: { ...bearer(token), "Content-Type": "application/json" },
      body: JSON.stringify({ ...target, bucket }),
    }),
};
