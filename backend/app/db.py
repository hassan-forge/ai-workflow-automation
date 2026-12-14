"""SQLite storage for runs, step history, the outbox and the local contact mirror.

SQLite keeps the demo to one process and one file. Every query lives in this module, so moving
to Postgres means rewriting this file and nothing else. The claim query maps directly onto
`SELECT ... FOR UPDATE SKIP LOCKED`.
"""

import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    workflow TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    context TEXT NOT NULL DEFAULT '{}',
    idempotency_key TEXT NOT NULL,
    parent_run_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_run_at REAL NOT NULL,
    last_error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL,
    UNIQUE (workflow, idempotency_key)
);
CREATE INDEX IF NOT EXISTS runs_due ON runs (status, next_run_at);
CREATE INDEX IF NOT EXISTS runs_created ON runs (created_at);
CREATE INDEX IF NOT EXISTS runs_parent ON runs (parent_run_id);

CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs (id),
    name TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    status TEXT NOT NULL,
    output TEXT,
    error TEXT,
    started_at REAL NOT NULL,
    finished_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS steps_run ON steps (run_id);

CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    target TEXT,
    body TEXT NOT NULL,
    delivered INTEGER NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    email TEXT PRIMARY KEY,
    crm_id TEXT NOT NULL,
    name TEXT,
    company TEXT,
    tier TEXT,
    last_run_id TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""

ACTIVE = ("queued", "retrying")
TERMINAL = ("succeeded", "failed", "skipped")


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for key in ("payload", "context", "output", "body"):
        if key in out and isinstance(out[key], str):
            with suppress(json.JSONDecodeError):
                out[key] = json.loads(out[key])
    return out


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        # One short-lived connection per operation keeps the API thread and the worker thread
        # from sharing a handle. WAL lets readers keep going while the worker writes.
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
        finally:
            conn.close()

    # ---- runs -------------------------------------------------------------------------------

    def enqueue(
        self,
        workflow: str,
        payload: dict[str, Any],
        idempotency_key: str,
        parent_run_id: str | None = None,
        now: float | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Insert a run. Returns (run, created). A repeated key returns the original run."""
        now = time.time() if now is None else now
        run_id = "run_" + uuid.uuid4().hex[:16]
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO runs (id, workflow, status, payload, idempotency_key, parent_run_id,
                                  next_run_at, created_at, updated_at)
                VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?)
                ON CONFLICT (workflow, idempotency_key) DO NOTHING
                """,
                (
                    run_id,
                    workflow,
                    json.dumps(payload),
                    idempotency_key,
                    parent_run_id,
                    now,
                    now,
                    now,
                ),
            )
            created = cur.rowcount == 1
            row = conn.execute(
                "SELECT * FROM runs WHERE workflow = ? AND idempotency_key = ?",
                (workflow, idempotency_key),
            ).fetchone()
        return _row(row), created  # type: ignore[return-value]

    def claim_due(self, now: float | None = None) -> dict[str, Any] | None:
        """Atomically move the oldest due run to "running" and bump its attempt counter."""
        now = time.time() if now is None else now
        with self.connect() as conn:
            row = conn.execute(
                """
                UPDATE runs
                SET status = 'running', attempts = attempts + 1, updated_at = ?
                WHERE id = (
                    SELECT id FROM runs
                    WHERE status IN ('queued', 'retrying') AND next_run_at <= ?
                    ORDER BY next_run_at
                    LIMIT 1
                )
                RETURNING *
                """,
                (now, now),
            ).fetchone()
        return _row(row)

    def requeue_stale(self, lease_seconds: float, now: float | None = None) -> int:
        """Hand runs held by a crashed worker back to the queue."""
        now = time.time() if now is None else now
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE runs SET status = 'retrying', next_run_at = ?, updated_at = ?,
                       last_error = 'worker lease expired'
                WHERE status = 'running' AND updated_at < ?
                """,
                (now, now, now - lease_seconds),
            )
        return cur.rowcount

    def save_context(self, run_id: str, context: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE runs SET context = ?, updated_at = ? WHERE id = ?",
                (json.dumps(context), time.time(), run_id),
            )

    def schedule_retry(self, run_id: str, at: float, error: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """UPDATE runs SET status = 'retrying', next_run_at = ?, last_error = ?,
                   updated_at = ? WHERE id = ?""",
                (at, error, time.time(), run_id),
            )

    def finish(self, run_id: str, status: str, error: str | None = None) -> None:
        assert status in TERMINAL
        now = time.time()
        with self.connect() as conn:
            conn.execute(
                """UPDATE runs SET status = ?, last_error = ?, finished_at = ?, updated_at = ?
                   WHERE id = ?""",
                (status, error, now, now, run_id),
            )

    def replay(self, run_id: str, now: float | None = None) -> bool:
        """Put a failed run back on the queue. Steps that already succeeded are not repeated."""
        now = time.time() if now is None else now
        with self.connect() as conn:
            cur = conn.execute(
                """UPDATE runs SET status = 'queued', attempts = 0, next_run_at = ?,
                   last_error = NULL, finished_at = NULL, updated_at = ?
                   WHERE id = ? AND status = 'failed'""",
                (now, now, run_id),
            )
        return cur.rowcount == 1

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            return _row(conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())

    def list_runs(
        self, status: str | None = None, workflow: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM runs WHERE 1 = 1"
        args: list[Any] = []
        if status:
            sql += " AND status = ?"
            args.append(status)
        if workflow:
            sql += " AND workflow = ?"
            args.append(workflow)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        with self.connect() as conn:
            return [_row(r) for r in conn.execute(sql, args).fetchall()]  # type: ignore[misc]

    def list_children(self, parent_run_id: str) -> list[dict[str, Any]]:
        """Runs started by another run (a hand-off), oldest first. Not limited to recent runs."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs WHERE parent_run_id = ? ORDER BY created_at",
                (parent_run_id,),
            ).fetchall()
        return [_row(r) for r in rows]  # type: ignore[misc]

    def stats(self, since: float) -> dict[str, Any]:
        with self.connect() as conn:
            by_status = {
                r["status"]: r["n"]
                for r in conn.execute(
                    "SELECT status, COUNT(*) AS n FROM runs WHERE created_at >= ? GROUP BY status",
                    (since,),
                )
            }
            avg = conn.execute(
                """SELECT AVG(finished_at - created_at) FROM runs
                   WHERE status = 'succeeded' AND created_at >= ?""",
                (since,),
            ).fetchone()[0]
            retried = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE attempts > 1 AND created_at >= ?", (since,)
            ).fetchone()[0]
        done = sum(by_status.get(s, 0) for s in TERMINAL)
        return {
            "by_status": by_status,
            "total": sum(by_status.values()),
            "success_rate": (by_status.get("succeeded", 0) / done) if done else None,
            "avg_seconds": round(avg, 3) if avg is not None else None,
            "retried": retried,
        }

    # ---- steps ------------------------------------------------------------------------------

    def record_step(
        self,
        run_id: str,
        name: str,
        attempt: int,
        status: str,
        started_at: float,
        output: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO steps (run_id, name, attempt, status, output, error, started_at,
                                      finished_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    name,
                    attempt,
                    status,
                    json.dumps(output) if output is not None else None,
                    error,
                    started_at,
                    time.time(),
                ),
            )

    def completed_steps(self, run_id: str) -> set[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT name FROM steps WHERE run_id = ? AND status IN ('succeeded', 'skipped')",
                (run_id,),
            ).fetchall()
        return {r["name"] for r in rows}

    def list_steps(self, run_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM steps WHERE run_id = ? ORDER BY id", (run_id,)
            ).fetchall()
        return [_row(r) for r in rows]  # type: ignore[misc]

    # ---- outbox -----------------------------------------------------------------------------

    def add_outbox(
        self, run_id: str, channel: str, target: str | None, body: dict[str, Any], delivered: bool
    ) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """INSERT INTO outbox (run_id, channel, target, body, delivered, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (run_id, channel, target, json.dumps(body), int(delivered), time.time()),
            )
        return int(cur.lastrowid or 0)

    def list_outbox(self, run_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if run_id:
                rows = conn.execute(
                    "SELECT * FROM outbox WHERE run_id = ? ORDER BY id", (run_id,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM outbox ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [_row(r) for r in rows]  # type: ignore[misc]

    # ---- contacts (local CRM mirror used for dedupe) ----------------------------------------

    def get_contact(self, email: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            return _row(conn.execute("SELECT * FROM contacts WHERE email = ?", (email,)).fetchone())

    def upsert_contact(
        self, email: str, crm_id: str, name: str, company: str | None, tier: str, run_id: str
    ) -> bool:
        """Returns True when the contact was created, False when it was updated."""
        now = time.time()
        with self.connect() as conn:
            existed = conn.execute("SELECT 1 FROM contacts WHERE email = ?", (email,)).fetchone()
            conn.execute(
                """
                INSERT INTO contacts (email, crm_id, name, company, tier, last_run_id, created_at,
                                      updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (email) DO UPDATE SET
                    name = excluded.name, company = COALESCE(excluded.company, contacts.company),
                    tier = excluded.tier, last_run_id = excluded.last_run_id,
                    updated_at = excluded.updated_at
                """,
                (email, crm_id, name, company, tier, run_id, now, now),
            )
        return existed is None
