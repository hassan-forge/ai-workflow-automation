export type RunStatus = "queued" | "running" | "retrying" | "succeeded" | "failed" | "skipped";

export type Json = Record<string, unknown>;

export interface Run {
  id: string;
  workflow: string;
  status: RunStatus;
  payload: Json;
  context: Json;
  idempotency_key: string;
  parent_run_id: string | null;
  attempts: number;
  next_run_at: number;
  last_error: string | null;
  created_at: number;
  updated_at: number;
  finished_at: number | null;
}

export interface StepRecord {
  id: number;
  name: string;
  attempt: number;
  status: "succeeded" | "failed" | "skipped";
  output: Json | null;
  error: string | null;
  started_at: number;
  finished_at: number;
}

export interface OutboxMessage {
  id: number;
  run_id: string;
  channel: "slack" | "crm";
  target: string | null;
  body: Json;
  delivered: number;
  created_at: number;
}

export interface RunDetail extends Run {
  steps: StepRecord[];
  outbox: OutboxMessage[];
  children: { id: string; workflow: string; status: RunStatus }[];
}

export interface WorkflowInfo {
  name: string;
  description: string;
  steps: { name: string; description: string; conditional: boolean }[];
  samples: Record<string, Json>;
}

export interface Stats {
  by_status: Partial<Record<RunStatus, number>>;
  total: number;
  success_rate: number | null;
  avg_seconds: number | null;
  retried: number;
}

export interface Health {
  ok: boolean;
  model: string;
  dry_run: boolean;
  workflows: string[];
}
