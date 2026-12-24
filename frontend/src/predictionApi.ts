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

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(base + path, init);
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(typeof data?.detail === "string" ? data.detail :
      response.status === 422 ? "Please check your prediction." : "Unable to load predictions. Please try again.");
  }
  return data as T;
}

const path = (id: string) => `/api/matches/${encodeURIComponent(id)}`;
const bearer = (token: string) => ({ Authorization: `Bearer ${token}` });

export const predictionApi = {
  options: (id: string, signal?: AbortSignal) =>
    request<{ buckets: Bucket[]; target: Target | null }>(path(id) + "/prediction-options", { signal }),
  mine: (id: string, token: string, signal?: AbortSignal) =>
    request<Prediction[]>(path(id) + "/predictions/me", { headers: bearer(token), signal }),
  leaderboard: (id: string, signal?: AbortSignal) =>
    request<Leader[]>(path(id) + "/leaderboard", { signal }),
  submit: (id: string, target: Target, bucket: Bucket, token: string) =>
    request<Prediction>(path(id) + "/predictions", {
      method: "POST", headers: { ...bearer(token), "Content-Type": "application/json" },
      body: JSON.stringify({ ...target, bucket }),
    }),
};
