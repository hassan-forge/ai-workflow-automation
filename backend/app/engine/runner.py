"""Executes runs: claim, step through, persist, retry or dead-letter."""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from app.engine.workflow import PermanentError, Skip, StepContext, TransientError, Workflow

if TYPE_CHECKING:
    from app.deps import Deps

log = logging.getLogger("automation.runner")


def backoff_delay(
    attempt: int, base: float, cap: float, rng: Callable[[], float] = random.random
) -> float:
    """Exponential backoff with equal jitter.

    attempt 1 waits about base, attempt 2 about 2x base, and so on up to cap. Half of the delay is
    random so a burst of failures does not come back as a burst of retries.
    """
    exp = min(cap, base * (2 ** (attempt - 1)))
    return exp / 2 + rng() * exp / 2


def _describe(exc: Exception) -> str:
    """Short, readable error text for the dashboard. Pydantic errors become "field: problem"."""
    if isinstance(exc, ValidationError):
        parts = []
        for err in exc.errors():
            field = ".".join(str(p) for p in err["loc"]) or "payload"
            parts.append(f"{field}: {err['msg'].removeprefix('Value error, ')}")
        return "invalid input. " + "; ".join(parts)
    return str(exc) or exc.__class__.__name__


class Runner:
    def __init__(
        self,
        registry: dict[str, Workflow],
        deps: Deps,
        clock: Callable[[], float] = time.time,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self.registry = registry
        self.deps = deps
        self.db = deps.db
        self.settings = deps.settings
        self.clock = clock
        self.rng = rng

    def run_once(self) -> str | None:
        """Claim and execute one due run. Returns its id, or None when nothing is due."""
        run = self.db.claim_due(self.clock())
        if run is None:
            return None
        self.execute(run)
        return run["id"]

    def drain(self, limit: int = 100) -> int:
        """Run everything that is due right now. Used by tests and the CLI."""
        count = 0
        while count < limit and self.run_once():
            count += 1
        return count

    def execute(self, run: dict[str, Any]) -> None:
        run_id, attempt = run["id"], run["attempts"]
        workflow = self.registry.get(run["workflow"])
        if workflow is None:
            self.db.finish(run_id, "failed", f"unknown workflow {run['workflow']!r}")
            return

        data: dict[str, Any] = dict(run.get("context") or {})
        done = self.db.completed_steps(run_id)

        for step in workflow.steps:
            if step.name in done:
                continue  # finished on an earlier attempt; its output is already in data
            started = self.clock()

            if step.when is not None and not step.when(data):
                self.db.record_step(
                    run_id,
                    step.name,
                    attempt,
                    "skipped",
                    started,
                    output={"reason": "condition not met"},
                )
                continue

            ctx = StepContext(
                run_id=run_id,
                attempt=attempt,
                payload=run["payload"],
                data=data,
                deps=self.deps,
                now=started,
            )
            try:
                output = step.fn(ctx) or {}
            except Skip as exc:
                self.db.record_step(
                    run_id, step.name, attempt, "skipped", started, output={"reason": str(exc)}
                )
                self.db.save_context(run_id, data)
                self.db.finish(run_id, "skipped", str(exc))
                log.info("run %s skipped at %s: %s", run_id, step.name, exc)
                return
            except TransientError as exc:
                self._fail_transient(run_id, step.name, attempt, started, exc)
                return
            except (PermanentError, ValidationError) as exc:
                self._fail_permanent(run_id, step.name, attempt, started, exc)
                return
            except Exception as exc:  # noqa: BLE001 - an unknown error is a bug, not a blip
                log.exception("run %s crashed in %s", run_id, step.name)
                self._fail_permanent(run_id, step.name, attempt, started, exc)
                return

            data.update(output)
            self.db.record_step(run_id, step.name, attempt, "succeeded", started, output=output)
            self.db.save_context(run_id, data)

        self.db.finish(run_id, "succeeded")
        log.info("run %s succeeded on attempt %s", run_id, attempt)

    def _fail_transient(
        self, run_id: str, step: str, attempt: int, started: float, exc: Exception
    ) -> None:
        error = f"{step}: {exc}"
        self.db.record_step(run_id, step, attempt, "failed", started, error=str(exc))
        if attempt >= self.settings.max_attempts:
            self.db.finish(run_id, "failed", f"gave up after {attempt} attempts. {error}")
            log.warning("run %s dead-lettered: %s", run_id, error)
            return
        delay = backoff_delay(
            attempt, self.settings.backoff_base_seconds, self.settings.backoff_max_seconds, self.rng
        )
        self.db.schedule_retry(run_id, self.clock() + delay, error)
        log.info("run %s retry %s in %.1fs: %s", run_id, attempt + 1, delay, error)

    def _fail_permanent(
        self, run_id: str, step: str, attempt: int, started: float, exc: Exception
    ) -> None:
        message = _describe(exc)
        self.db.record_step(run_id, step, attempt, "failed", started, error=message)
        self.db.finish(run_id, "failed", f"{step}: {message}")
