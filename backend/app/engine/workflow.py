"""The small vocabulary every workflow is written in.

A workflow is an ordered list of steps. Each step reads the trigger payload plus whatever earlier
steps returned, and returns a dict that is merged into the run's context and saved before the next
step starts. That saved context is what lets a retried run pick up at the step that failed
instead of sending the same Slack message twice.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.deps import Deps


class TransientError(Exception):
    """Worth retrying: timeouts, rate limits, 5xx from a downstream API."""


class PermanentError(Exception):
    """Retrying will not help: bad input, a 4xx, a missing record."""


class Skip(Exception):  # noqa: N818 - reads better at the call site than SkipRun
    """End the run early on purpose (spam, a hand-off). The run is marked skipped, not failed."""


@dataclass
class StepContext:
    run_id: str
    attempt: int
    payload: dict[str, Any]
    data: dict[str, Any]
    deps: Deps
    now: float = 0.0  # the runner's clock, so steps that enqueue work stay testable


StepFn = Callable[[StepContext], "dict[str, Any] | None"]


@dataclass(frozen=True)
class Step:
    name: str
    fn: StepFn
    # Optional guard. When it returns False the step is recorded as skipped and the run goes on.
    when: Callable[[dict[str, Any]], bool] | None = None
    description: str = ""


@dataclass(frozen=True)
class Workflow:
    name: str
    description: str
    steps: tuple[Step, ...]
    samples: dict[str, dict[str, Any]] = field(default_factory=dict)

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "steps": [
                {"name": s.name, "description": s.description, "conditional": s.when is not None}
                for s in self.steps
            ],
            "samples": self.samples,
        }
