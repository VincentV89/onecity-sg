import { getToken, setToken } from "./auth";
import type { Health, JobView, Question, Release, RunEvent, RunView } from "./types";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public retryAfter?: string | null) {
    super(message);
  }
}

const BASE = "/api/v1";

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body) headers.set("Content-Type", "application/json");
  const r = await fetch(BASE + path, { ...init, headers, cache: "no-store" });
  if (r.status === 401) setToken(null);
  if (!r.ok) {
    let body: { code?: string; message?: string } = {};
    try {
      body = await r.json();
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(r.status, body.code || `HTTP_${r.status}`, body.message || r.statusText, r.headers.get("Retry-After"));
  }
  return (await r.json()) as T;
}

const key = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

export const api = {
  health: () => call<Health>("/health"),
  releases: () => call<Release[]>("/releases"),
  questions: (releaseId?: string) => call<Question[]>(`/questions${releaseId ? `?release_id=${encodeURIComponent(releaseId)}` : ""}`),
  submitRun: (body: { question: string; release_id: string; context_enabled: boolean; duckdb_enabled: boolean; gold_id?: string | null }) =>
    call<RunView>("/runs", { method: "POST", body: JSON.stringify(body), headers: { "Idempotency-Key": key() } }),
  run: (id: string) => call<RunView>(`/runs/${encodeURIComponent(id)}`),
  cancel: (id: string) => call<RunView>(`/runs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  compare: (body: { question: string; release_id: string; gold_id?: string | null; execution: "sequential" | "parallel"; seed: number }) =>
    call<JobView>("/compare", { method: "POST", body: JSON.stringify(body), headers: { "Idempotency-Key": key() } }),
  performance: (body: { release_id: string; workload_ids: string[]; repetitions: number; seed: number }) =>
    call<JobView>("/performance", { method: "POST", body: JSON.stringify(body), headers: { "Idempotency-Key": key() } }),
  job: (id: string) => call<JobView>(`/jobs/${encodeURIComponent(id)}`),
  exportUrl: (kind: "runs" | "jobs", id: string, format: "json" | "csv") => `${BASE}/${kind}/${encodeURIComponent(id)}/export?format=${format}`,
};

export async function download(url: string, filename: string): Promise<void> {
  const r = await fetch(url, { headers: { Authorization: `Bearer ${getToken() ?? ""}` } });
  if (!r.ok) throw new ApiError(r.status, "EXPORT_FAILED", "Export failed");
  const blob = await r.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

/** SSE over fetch (EventSource cannot send Authorization). Reconnects with Last-Event-ID; stops after terminal. */
export function streamEvents(runId: string, onEvent: (e: RunEvent) => void, onDone: () => void): () => void {
  let cursor = 0;
  let stopped = false;
  const controller = { abort: () => {} };
  const terminal = new Set(["completed", "abstained", "partial", "blocked", "failed", "cancelled"]);
  async function loop(attempt: number): Promise<void> {
    if (stopped) return;
    const ac = new AbortController();
    controller.abort = () => ac.abort();
    try {
      const headers: Record<string, string> = { Authorization: `Bearer ${getToken() ?? ""}` };
      if (cursor) headers["Last-Event-ID"] = String(cursor);
      const r = await fetch(`${BASE}/runs/${encodeURIComponent(runId)}/events`, { headers, signal: ac.signal });
      if (!r.ok || !r.body) throw new Error(`stream HTTP ${r.status}`);
      const reader = r.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          const data = chunk.split("\n").find((l) => l.startsWith("data: "));
          if (!data) continue;
          const ev = JSON.parse(data.slice(6)) as RunEvent;
          if (ev.sequence <= cursor) continue;
          cursor = ev.sequence;
          onEvent(ev);
          if (terminal.has(ev.type)) {
            stopped = true;
            onDone();
            return;
          }
        }
      }
    } catch {
      if (stopped) return;
    }
    if (!stopped) setTimeout(() => loop(attempt + 1), Math.min(5000, 300 * 2 ** attempt));
  }
  loop(0);
  return () => {
    stopped = true;
    controller.abort();
  };
}
