"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { StatusBadge } from "@/components/StatusBadge";
import { TestEventPanel } from "@/components/TestEventPanel";
import { ago, api } from "@/lib/api";
import type { Health, Run, Stats, WorkflowInfo } from "@/lib/types";

const FILTERS = ["all", "retrying", "failed", "succeeded", "skipped"] as const;

function summary(run: Run): string {
  const c = run.context as Record<string, unknown>;
  if (run.status === "skipped" || run.status === "failed" || run.status === "retrying") {
    return run.last_error ?? "";
  }
  if (c.tier) return `${String(c.tier)} lead · score ${String(c.score)}`;
  const triage = c.triage as { category?: string; priority?: string } | undefined;
  if (triage) return `${triage.category} · ${triage.priority}`;
  return "";
}

export default function Dashboard() {
  const router = useRouter();
  const [health, setHealth] = useState<Health | null>(null);
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("all");
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [s, r] = await Promise.all([
        api.stats(),
        api.runs(filter === "all" ? undefined : filter),
      ]);
      setStats(s);
      setRuns(r);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [filter]);

  useEffect(() => {
    api.health().then(setHealth).catch(() => {});
    api.workflows().then(setWorkflows).catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 1500);
    return () => clearInterval(id);
  }, [refresh]);

  const rate = stats?.success_rate;

  return (
    <>
      <div className="detail-head">
        <h1>Runs</h1>
        {health && (
          <>
            <span className="badge b-dry">model: {health.model}</span>
            {health.dry_run && <span className="badge b-dry">dry run, nothing leaves the box</span>}
          </>
        )}
      </div>

      <div className="stats">
        <div className="card stat">
          <h2>Runs · 24h</h2>
          <div className="value">{stats?.total ?? "–"}</div>
        </div>
        <div className="card stat">
          <h2>Success rate</h2>
          <div className="value">{rate == null ? "–" : `${Math.round(rate * 100)}%`}</div>
        </div>
        <div className="card stat">
          <h2>Avg time to done</h2>
          <div className="value">{stats?.avg_seconds == null ? "–" : `${stats.avg_seconds}s`}</div>
        </div>
        <div className="card stat">
          <h2>Needed a retry</h2>
          <div className="value">{stats?.retried ?? "–"}</div>
        </div>
      </div>

      {error && <p className="err">{error}</p>}

      <div className="grid">
        <TestEventPanel workflows={workflows} onSent={() => refresh()} />

        <section className="card">
          <div className="tabs">
            {FILTERS.map((f) => (
              <button
                key={f}
                className={`tab ${filter === f ? "active" : ""}`}
                onClick={() => setFilter(f)}
              >
                {f}
                {f !== "all" && stats?.by_status[f] ? ` · ${stats.by_status[f]}` : ""}
              </button>
            ))}
          </div>
          <table>
            <thead>
              <tr>
                <th>Status</th>
                <th>Workflow</th>
                <th>Result</th>
                <th>Tries</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id} className="row" onClick={() => router.push(`/runs/${run.id}`)}>
                  <td>
                    <StatusBadge status={run.status} />
                  </td>
                  <td>
                    <div className="mono">{run.workflow}</div>
                    <div className="note">{String((run.payload as { email?: string }).email ?? "")}</div>
                  </td>
                  <td className={run.status === "failed" ? "err" : "note"}>{summary(run)}</td>
                  <td>{run.attempts}</td>
                  <td className="note">{ago(run.created_at)}</td>
                </tr>
              ))}
              {runs.length === 0 && (
                <tr>
                  <td colSpan={5} className="note">
                    No runs yet. Send a test event on the left, or a signed webhook with
                    scripts/send_event.py.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </section>
      </div>
    </>
  );
}
