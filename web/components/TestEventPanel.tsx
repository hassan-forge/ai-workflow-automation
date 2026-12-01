"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { WorkflowInfo } from "@/lib/types";

const LABELS: Record<string, string> = {
  hot_lead: "Hot lead",
  warm_lead: "Warm lead",
  spam: "Spam",
  support_via_form: "Support via sales form",
  flaky_crm: "Flaky CRM (retries)",
  outage: "Outage, enterprise",
  how_to: "How-to question",
};

export function TestEventPanel({
  workflows,
  onSent,
}: {
  workflows: WorkflowInfo[];
  onSent: (runId: string) => void;
}) {
  const [choice, setChoice] = useState("");
  // Workflows arrive after the first render, so fall back to the first one until the user picks.
  const selected = choice || workflows[0]?.name || "";
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const wf = workflows.find((w) => w.name === selected);

  async function send(sample: string) {
    setBusy(sample);
    setError(null);
    try {
      const { run_id } = await api.test(selected, sample);
      onSent(run_id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="card">
      <h2>Send a test event</h2>
      <select value={selected} onChange={(e) => setChoice(e.target.value)}>
        {workflows.map((w) => (
          <option key={w.name} value={w.name}>
            {w.name}
          </option>
        ))}
      </select>
      {wf && <p className="note">{wf.description}</p>}
      <div className="samples">
        {wf &&
          Object.keys(wf.samples).map((s) => (
            <button key={s} className="btn" disabled={busy !== null} onClick={() => send(s)}>
              {busy === s ? "Sending…" : (LABELS[s] ?? s)}
            </button>
          ))}
      </div>
      {error && <p className="err">{error}</p>}

      {wf && (
        <>
          <h2>Steps</h2>
          <ol className="pipeline">
            {wf.steps.map((s) => (
              <li key={s.name} className={s.conditional ? "cond" : ""}>
                <div className="name">{s.name}</div>
                <div className="note">
                  {s.description}
                  {s.conditional && " (conditional)"}
                </div>
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}
