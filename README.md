# AI Workflow Automation

[![CI](https://github.com/hassan-forge/ai-workflow-automation/actions/workflows/ci.yml/badge.svg)](https://github.com/hassan-forge/ai-workflow-automation/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A small workflow engine for the kind of automation most businesses ask for first: a form or an app sends a webhook, AI reads it, and the result goes to the CRM and to Slack. It covers the parts that break once real traffic hits a Zapier or n8n flow: duplicate webhooks, a CRM that times out, a model call you don't want to pay for twice, and nobody being able to see why a lead never arrived.

Two workflows ship with it:

- **lead_intake** reads a website enquiry, has the model pull out intent, budget and timeline, scores it with plain rules, writes it to the CRM and pings sales in Slack when it's hot. Spam and job applications are dropped. Support requests that came in through the sales form are handed to the support workflow.
- **support_triage** has the model categorise and prioritise a support email, escalates outages to Slack, and opens a ticket with a draft reply for a human to edit.

It comes in two parts: a **FastAPI backend** (webhooks, queue, worker, workflows) and a **Next.js dashboard** that shows every run step by step, what was sent out, and lets you retry a failed run from the step that failed.

| Runs | One run, step by step |
|---|---|
| ![Dashboard with stats, test events and the runs table](docs/dashboard.png) | ![Run detail showing two CRM timeouts, the retry, and the Slack alert](docs/run-detail.png) |

<sub>Screenshots use the built-in offline model in dry-run mode, so they run with no API key and nothing is sent anywhere. The run on the right is the `flaky_crm` sample: the CRM times out twice, the third try works, and the model call and Slack alert each happen exactly once.</sub>

### Walkthrough

![Walkthrough of the app](docs/walkthrough.gif)

<sub>A 20-second walkthrough: a hot lead goes straight through; the `flaky_crm` sample hits two CRM timeouts, backs off, succeeds on the third try and only then alerts Slack.</sub>

## Features

- [x] Signed webhooks (HMAC-SHA256 over timestamp and body) with a replay window
- [x] Idempotency: a resent webhook returns the original run instead of creating a second one
- [x] Durable queue in SQLite with an atomic claim, so several workers never take the same run
- [x] Retries with exponential backoff and jitter for timeouts, 429s and 5xx
- [x] Permanent errors (bad input, 4xx) fail at once instead of burning retries
- [x] Resume: a retried run starts at the step that failed, so earlier side effects are not repeated
- [x] Dead letter and one-click replay from the dashboard
- [x] Recovery of runs left behind by a crashed worker (lease timeout)
- [x] Conditional steps and workflow-to-workflow hand-off (parent and child runs)
- [x] AI steps with structured outputs (OpenAI) or an offline rule-based model
- [x] Lead scoring in code with the reasons spelled out, not hidden inside a prompt
- [x] Slack Block Kit messages and a CRM webhook that works with HubSpot, Zapier, n8n or your own API
- [x] Dry-run mode that records every outbound message instead of sending it
- [x] Next.js dashboard with live run status, step history, outbound messages and retry
- [x] 45 tests, ruff, CI, Docker Compose with a separately scalable worker

## How it works

```mermaid
flowchart LR
    S[Website form / app / Stripe-style sender] -- signed POST --> H[/hooks/workflow/]
    H -- verify signature<br/>dedupe by key --> Q[(runs queue)]
    H -. 202 in milliseconds .-> S
    Q --> W[Worker]
    W --> ST[Steps]
    ST -- AI --> M[LLM: structured output]
    ST --> CRM[CRM webhook]
    ST --> SL[Slack]
    ST -- every step saved --> Q
    D[Dashboard] -- runs, retry --> API[Admin API] --> Q
```

The webhook endpoint does almost nothing: it checks the signature, stores the event and answers `202` straight away. Senders give up and resend when a request is slow, so the model call and the CRM write never happen inside the request.

A worker claims the oldest due run with one `UPDATE ... RETURNING` statement and walks through its steps. Each step gets the payload plus everything earlier steps returned, and its own output is saved before the next step starts. That saved state is what makes retries safe:

| What went wrong | What happens |
|---|---|
| CRM timed out, Slack returned 503, model rate-limited | `TransientError`. Retried after 2s, 4s, 8s… (with jitter, capped). After `MAX_ATTEMPTS` the run is marked failed. |
| CRM returned 400, payload is missing an email | `PermanentError` or a validation error. Failed on the spot; retrying would fail the same way. |
| A step raised something unexpected | Treated as permanent and logged with the traceback. It's a bug, so it should not loop. |
| Spam, a job application, a hand-off | `Skip`. The run ends as skipped, not failed, with the reason shown. |
| Worker died mid-run | The next worker to start puts runs older than the lease back on the queue. |

On a retry the runner skips every step that already succeeded. In the `flaky_crm` run above, `enrich` (the model call) and `alert_sales` (the Slack message) each ran once even though the run took three attempts.

### Writing a workflow

A workflow is a list of plain functions. Return a dict to pass data forward, raise to stop.

```python
def score(ctx: StepContext) -> dict:
    value, tier, reasons = score_lead(ctx.data["signals"], ctx.data["free_email"], ...)
    return {"score": value, "tier": tier, "reasons": reasons}


def alert_sales(ctx: StepContext) -> dict:
    ctx.deps.slack.post(ctx.run_id, hot_lead_message(...))
    return {"slack_alerted": True}


WORKFLOW = Workflow(
    name="lead_intake",
    description="Qualify website enquiries and alert sales on hot leads.",
    steps=(
        Step("validate", validate),
        Step("enrich", enrich),
        Step("score", score),
        Step("upsert_crm", upsert_crm),
        Step("alert_sales", alert_sales, when=lambda d: d["tier"] == "hot"),
    ),
)
```

Register it in `app/workflows/__init__.py` and it gets a webhook URL, dashboard entry and retries for free.

## Run it

### Local, no API key

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload            # API and worker on :8000, offline model, dry run

cd ../web
npm install
npm run dev                              # dashboard on :3000
```

Open http://localhost:3000 and click the sample buttons, or send a real signed webhook:

```bash
python scripts/send_event.py lead_intake hot_lead
python scripts/send_event.py lead_intake flaky_crm      # watch it retry in the dashboard
python scripts/send_event.py support_triage outage
```

### Docker

```bash
cp .env.example .env                     # set WEBHOOK_SECRET and ADMIN_TOKEN
docker compose up --build
docker compose up --scale worker=3       # more workers, same queue
```

### With a real model and real Slack

In `.env`:

```bash
LLM_PROVIDER=openai
OPENAI_API_KEY=sk-...
DRY_RUN=false
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
CRM_WEBHOOK_URL=https://your-crm-endpoint
```

## Sending webhooks

Sign `{timestamp}.{raw body}` with your secret and send both headers. It's the same scheme Stripe and Slack use.

```python
import hashlib, hmac, json, time, httpx

body = json.dumps({"name": "Sara", "email": "sara@acme.com", "message": "Need a quote"}).encode()
ts = str(int(time.time()))
sig = "sha256=" + hmac.new(SECRET.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()

httpx.post("https://your-host/hooks/lead_intake", content=body, headers={
    "Content-Type": "application/json",
    "X-Timestamp": ts,
    "X-Signature": sig,
    "Idempotency-Key": "form-submission-8812",   # optional; defaults to a hash of the body
})
```

| Response | Meaning |
|---|---|
| `202 {"run_id": "...", "duplicate": false}` | Stored and queued |
| `200 {"run_id": "...", "duplicate": true}` | Seen this one before; nothing new was queued |
| `401` | Missing, wrong or expired signature |
| `404` | No workflow with that name |

## API

| Method | Path | Auth | What it does |
|---|---|---|---|
| `POST` | `/hooks/{workflow}` | Signature | Public entry point for senders |
| `GET` | `/workflows` | Admin | Workflows, their steps and sample payloads |
| `POST` | `/workflows/{name}/test` | Admin | Queue a sample or custom payload (used by the dashboard) |
| `GET` | `/runs?status=&workflow=` | Admin | Latest runs |
| `GET` | `/runs/{id}` | Admin | One run with step history, outbound messages and child runs |
| `POST` | `/runs/{id}/retry` | Admin | Replay a failed run from the step that failed |
| `GET` | `/stats?hours=24` | Admin | Counts by status, success rate, average time, retries |
| `GET` | `/outbox` | Admin | Everything sent (or captured in dry run) |
| `GET` | `/health` | None | Model, dry-run flag, workflow names |

Admin routes check the `X-Admin-Token` header when `ADMIN_TOKEN` is set. The dashboard adds it on the server side, so the token never reaches the browser.

## Tests

```bash
cd backend && pytest
```

45 tests, no network and no sleeping (the runner takes an injectable clock). They cover signature checks including replay with a fresh timestamp, idempotent enqueue, backoff maths, resume after a transient failure, giving up after the last attempt, permanent errors, skips, conditional steps, replay of a dead letter, lease recovery, hand-off child runs on the run detail, and both workflows end to end through the API.

## Project layout

```
backend/
  app/
    main.py              FastAPI app: webhook, admin API, worker lifecycle
    security.py          HMAC signing and verification
    db.py                SQLite schema and every query (runs, steps, outbox, contacts)
    worker.py            Polling worker; runs in-process or as `python -m app.worker`
    deps.py              Everything a step may touch, built once and injected
    engine/
      workflow.py        Step, Workflow, TransientError, PermanentError, Skip
      runner.py          Claim, step through, save, retry with backoff, dead-letter
    workflows/
      lead_intake.py     Enquiry -> enrich -> screen -> score -> CRM -> Slack
      support_triage.py  Email -> triage -> escalate -> ticket with draft reply
      scoring.py         Lead score rules with reasons
    integrations/
      outbound.py        One place for HTTP, dry run and error mapping
      slack.py           Block Kit messages
      crm.py             CRM webhook and local contact mirror
    llm/
      base.py            Output schemas and the model protocol
      openai_provider.py Structured outputs, SDK retries off, errors mapped
      fake_provider.py   Offline keyword rules
  tests/
web/
  app/page.tsx           Stats, test events, runs table
  app/runs/[id]/page.tsx Step history, outbound messages, retry
  app/api/[...path]/     Server-side proxy that adds the admin token
scripts/send_event.py    Signed sender, standard library only
```

## Configuration

Set in the environment or `.env` ([`.env.example`](.env.example)).

| Variable | Default | What it does |
|---|---|---|
| `LLM_PROVIDER` | `fake` | `fake` (offline keyword rules) or `openai` |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | `gpt-4o-mini` | OpenAI credentials and model |
| `WEBHOOK_SECRET` | `dev-secret-change-me` | Shared secret senders sign with. Change it |
| `SIGNATURE_TOLERANCE_SECONDS` | `300` | Oldest signed request accepted |
| `ADMIN_TOKEN` | empty | Required on admin routes when set |
| `DRY_RUN` | `true` | Record outbound messages instead of sending them |
| `SLACK_WEBHOOK_URL` / `CRM_WEBHOOK_URL` | | Where alerts and CRM writes go |
| `MAX_ATTEMPTS` | `5` | Tries before a run is dead-lettered |
| `BACKOFF_BASE_SECONDS` / `BACKOFF_MAX_SECONDS` | `2` / `300` | Retry delay start and cap |
| `RUN_WORKER_INLINE` | `true` | Run the worker inside the API process |

## Security

- **Every webhook is signed.** HMAC-SHA256 over the timestamp and the raw body, compared in constant time. A wrong secret, a changed body or a request older than five minutes is rejected with 401.
- **Replays do nothing.** A resent request is matched by its idempotency key and returns the original run.
- **Admin routes are separate from webhooks.** Runs, retries and test events need `X-Admin-Token`. The dashboard adds it on its own server, so the token never reaches the browser, and the dashboard proxy only forwards the admin routes.
- **Nothing leaves the machine by default.** `DRY_RUN=true` stores Slack and CRM messages in the outbox table until you turn it off.
- **The model decides nothing on its own.** It extracts signals into a fixed schema; scoring, routing and every outbound call are plain code. Inputs are validated with Pydantic before any step runs.
- **Secrets stay out of git.** `.env` is ignored, and the containers run as a non-root user.

## What's deliberately not here

- **Postgres.** SQLite keeps the demo to one file. Every query is in `db.py`, and the claim query maps directly onto `SELECT ... FOR UPDATE SKIP LOCKED` when you move.
- **A visual workflow builder.** Workflows are Python, reviewed in pull requests and covered by tests. If a non-developer needs to edit flows, that's the point where n8n or Zapier earns its place, with this engine behind it for the parts that need guarantees.
- **Exactly-once delivery to Slack or the CRM.** No system can promise that over HTTP. Steps are saved as they finish so a retry does not resend, and the CRM call is an upsert keyed on email so a resend after a crash is harmless.
- **Scheduled triggers (cron).** Every run starts from a webhook. A cron job that POSTs to `/hooks/...` covers it without new code.
- **Login for the dashboard.** It uses a shared admin token. Put it behind your SSO or VPN.

## Troubleshooting

| Problem | Fix |
|---|---|
| `401 signature does not match` | The signature must be over the exact bytes you send. Serialise the JSON once and send that same string. |
| `401 timestamp outside the allowed window` | The sender's clock is off, or a request is being replayed. Check NTP, or raise `SIGNATURE_TOLERANCE_SECONDS`. |
| Runs stay `queued` | No worker is running. Locally `RUN_WORKER_INLINE=true`; in Docker check `docker compose logs worker`. |
| Dashboard shows "API not reachable" | Set `API_URL` for the web app (for example `http://localhost:8000`). |
| Dashboard shows 401 | `ADMIN_TOKEN` is set on the API; give the web app the same value. |
| Nothing arrives in Slack | `DRY_RUN` is on by default. Set it to `false` and set `SLACK_WEBHOOK_URL`. Captured messages are under each run. |
| `database is locked` | Two processes are writing to a SQLite file on a network drive. Keep the file on local disk, or move to Postgres. |

## License

MIT
