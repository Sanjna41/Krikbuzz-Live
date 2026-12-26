const base = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
export interface ChatMessage { id: number; user_id: number; text: string; created_at: string }

export class CommunityApiError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
    this.name = "CommunityApiError";
  }
}

async function request<T>(url: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(base + url, init);
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new CommunityApiError(response.status, typeof body?.detail === "string" ? body.detail : "Request failed. Please try again.");
  return body as T;
}

const matchPath = (id: string) => `/api/matches/${encodeURIComponent(id)}`;
export const communityApi = {
  chat: (id: string, signal?: AbortSignal, afterId?: number) => request<ChatMessage[]>(
    matchPath(id) + "/chat" + (afterId === undefined ? "" : `?after_id=${afterId}`), { signal }),
  send: (id: string, text: string, token: string) => request<ChatMessage>(matchPath(id) + "/chat", {
    method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ text }),
  }),
  ask: (id: string, question: string) => request<{ answer: string }>(matchPath(id) + "/ask", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }),
  }),
};
