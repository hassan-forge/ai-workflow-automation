import type { Health, Run, RunDetail, Stats, WorkflowInfo } from "./types";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/${path}`, { cache: "no-store", ...init });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error((body as { detail?: string }).detail ?? `HTTP ${res.status}`);
  }
  return body as T;
}

export const api = {
  health: () => call<Health>("health"),
  workflows: () => call<WorkflowInfo[]>("workflows"),
  stats: () => call<Stats>("stats"),
  runs: (status?: string) => call<Run[]>(`runs${status ? `?status=${status}` : ""}`),
  run: (id: string) => call<RunDetail>(`runs/${id}`),
  retry: (id: string) => call<{ run_id: string }>(`runs/${id}/retry`, { method: "POST" }),
  test: (workflow: string, sample: string) =>
    call<{ run_id: string }>(`workflows/${workflow}/test`, {
      method: "POST",
      body: JSON.stringify({ sample }),
    }),
};

export function ago(ts: number): string {
  const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  return `${Math.round(s / 3600)}h ago`;
}

export function ms(seconds: number): string {
  const v = seconds * 1000;
  return v < 1000 ? `${Math.round(v)} ms` : `${(v / 1000).toFixed(1)} s`;
}
