"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";
import { OutboxMessage } from "@/components/OutboxMessage";
import { StatusBadge } from "@/components/StatusBadge";
import { ago, api, ms } from "@/lib/api";
import type { RunDetail } from "@/lib/types";

const ACTIVE = new Set(["queued", "running", "retrying"]);

export default function RunPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [run, setRun] = useState<RunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);

  const load = useCallback(async () => {
    try {
      setRun(await api.run(id));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  // Keep polling while the run can still change.
  useEffect(() => {
    if (!run || !ACTIVE.has(run.status)) return;
    const t = setInterval(load, 1000);
    return () => clearInterval(t);
  }, [run, load]);

  async function retry() {
    setRetrying(true);
    try {
      await api.retry(id);
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRetrying(false);
    }
  }

  if (error && !run) return <p className="err">{error}</p>;
  if (!run) return <p className="muted">Loading…</p>;

  const nextIn = Math.max(0, Math.round(run.next_run_at - Date.now() / 1000));

  return (
    <>
      <p>
        <Link href="/" className="note">
          ← All runs
        </Link>
      </p>
      <div className="detail-head">
        <h1 className="mono">{run.workflow}</h1>
        <StatusBadge status={run.status} />
        <span className="note">
          {run.id} · attempt {run.attempts} · {ago(run.created_at)}
        </span>
        {run.status === "failed" && (
          <button className="btn primary" onClick={retry} disabled={retrying}>
            {retrying ? "Queuing…" : "Retry from the failed step"}
          </button>
        )}
      </div>

      {run.last_error && (
        <p className={run.status === "failed" ? "err" : "note"}>
          {run.status === "retrying" ? `Retrying in ${nextIn}s. ` : ""}
          {run.last_error}
        </p>
      )}
      {run.parent_run_id && (
        <p className="note">
          Started by <Link href={`/runs/${run.parent_run_id}`}>{run.parent_run_id}</Link>
        </p>
      )}
      {run.children.map((c) => (
        <p key={c.id} className="note">
          Handed off to {c.workflow} <Link href={`/runs/${c.id}`}>{c.id}</Link>{" "}
          <StatusBadge status={c.status} />
        </p>
      ))}

      <div className="detail-grid">
        <section className="card">
          <h2>Step history</h2>
          <ol className="timeline">
            {run.steps.map((s) => (
              <li key={s.id} className={s.status}>
                <div className="row-head">
                  <span className="mono">{s.name}</span>
                  <StatusBadge status={s.status} />
                  <span className="note">
                    try {s.attempt} · {ms(s.finished_at - s.started_at)}
                  </span>
                </div>
                {s.error && <div className="err">{s.error}</div>}
                {s.output && Object.keys(s.output).length > 0 && (
                  <details>
                    <summary>output</summary>
                    <pre>{JSON.stringify(s.output, null, 2)}</pre>
                  </details>
                )}
              </li>
            ))}
            {run.steps.length === 0 && <li className="note">Waiting for a worker…</li>}
          </ol>
        </section>

        <div className="stack">
          <section className="card">
            <h2>Outbound messages</h2>
            {run.outbox.length === 0 ? (
              <p className="note">Nothing sent by this run.</p>
            ) : (
              run.outbox.map((m) => <OutboxMessage key={m.id} msg={m} />)
            )}
          </section>
          <section className="card">
            <h2>Trigger payload</h2>
            <pre>{JSON.stringify(run.payload, null, 2)}</pre>
          </section>
        </div>
      </div>
    </>
  );
}
