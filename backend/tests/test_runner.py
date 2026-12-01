"""The engine on its own, with tiny workflows built in the test."""

import pytest

from app.engine import PermanentError, Skip, Step, TransientError, Workflow
from app.engine.runner import Runner, backoff_delay


def make_runner(deps, clock, *steps):
    wf = Workflow(name="t", description="", steps=tuple(steps))
    return Runner({"t": wf}, deps, clock=clock, rng=lambda: 1.0)


def enqueue(deps, clock, payload=None, key="k1"):
    run, _ = deps.db.enqueue("t", payload or {}, key, now=clock())
    return run["id"]


def test_backoff_grows_and_is_capped():
    assert backoff_delay(1, 2, 60, rng=lambda: 1.0) == 2
    assert backoff_delay(3, 2, 60, rng=lambda: 1.0) == 8
    assert backoff_delay(10, 2, 60, rng=lambda: 1.0) == 60
    # Jitter keeps at least half of the delay.
    assert backoff_delay(3, 2, 60, rng=lambda: 0.0) == 4


def test_outputs_flow_between_steps(deps, clock):
    runner = make_runner(
        deps,
        clock,
        Step("a", lambda ctx: {"x": ctx.payload["n"] + 1}),
        Step("b", lambda ctx: {"y": ctx.data["x"] * 10}),
    )
    run_id = enqueue(deps, clock, {"n": 1})
    runner.drain()
    run = deps.db.get_run(run_id)
    assert run["status"] == "succeeded"
    assert run["context"] == {"x": 2, "y": 20}


def test_transient_error_retries_and_resumes_at_the_failed_step(deps, clock):
    calls = {"a": 0, "b": 0}

    def a(ctx):
        calls["a"] += 1
        return {"sent": True}

    def b(ctx):
        calls["b"] += 1
        if ctx.attempt < 2:
            raise TransientError("crm timed out")
        return {"saved": True}

    runner = make_runner(deps, clock, Step("a", a), Step("b", b))
    run_id = enqueue(deps, clock)

    runner.drain()
    run = deps.db.get_run(run_id)
    assert run["status"] == "retrying"
    assert run["next_run_at"] == clock() + 2

    runner.drain()  # not due yet
    assert calls["b"] == 1

    clock.advance(2)
    runner.drain()
    assert deps.db.get_run(run_id)["status"] == "succeeded"
    # Step a ran once. Its side effect (say a Slack message) was not repeated on the retry.
    assert calls == {"a": 1, "b": 2}


def test_gives_up_after_max_attempts(deps, clock):
    def always_down(ctx):
        raise TransientError("503")

    runner = make_runner(deps, clock, Step("a", always_down))
    run_id = enqueue(deps, clock)
    for _ in range(deps.settings.max_attempts):
        runner.drain()
        clock.advance(1000)
    run = deps.db.get_run(run_id)
    assert run["status"] == "failed"
    assert run["attempts"] == deps.settings.max_attempts
    assert "gave up after 3 attempts" in run["last_error"]


def test_permanent_error_fails_without_retry(deps, clock):
    def bad(ctx):
        raise PermanentError("HTTP 400")

    runner = make_runner(deps, clock, Step("a", bad))
    run_id = enqueue(deps, clock)
    runner.drain()
    run = deps.db.get_run(run_id)
    assert run["status"] == "failed"
    assert run["attempts"] == 1


def test_unexpected_exception_is_treated_as_permanent(deps, clock):
    runner = make_runner(deps, clock, Step("a", lambda ctx: 1 / 0))
    run_id = enqueue(deps, clock)
    runner.drain()
    assert deps.db.get_run(run_id)["status"] == "failed"


def test_skip_ends_the_run_without_failing(deps, clock):
    def stop(ctx):
        raise Skip("spam")

    later = {"ran": False}

    def after(ctx):
        later["ran"] = True

    runner = make_runner(deps, clock, Step("a", stop), Step("b", after))
    run_id = enqueue(deps, clock)
    runner.drain()
    run = deps.db.get_run(run_id)
    assert run["status"] == "skipped"
    assert run["last_error"] == "spam"
    assert later["ran"] is False


def test_conditional_step_is_recorded_as_skipped(deps, clock):
    runner = make_runner(
        deps,
        clock,
        Step("a", lambda ctx: {"tier": "cold"}),
        Step("alert", lambda ctx: {"alerted": True}, when=lambda d: d["tier"] == "hot"),
    )
    run_id = enqueue(deps, clock)
    runner.drain()
    steps = {s["name"]: s["status"] for s in deps.db.list_steps(run_id)}
    assert steps == {"a": "succeeded", "alert": "skipped"}
    assert deps.db.get_run(run_id)["status"] == "succeeded"


def test_replay_of_a_dead_letter_resumes(deps, clock):
    healthy = {"value": False}
    calls = {"a": 0}

    def a(ctx):
        calls["a"] += 1
        return {}

    def b(ctx):
        if not healthy["value"]:
            raise PermanentError("CRM rejected the record")
        return {"ok": True}

    runner = make_runner(deps, clock, Step("a", a), Step("b", b))
    run_id = enqueue(deps, clock)
    runner.drain()
    assert deps.db.get_run(run_id)["status"] == "failed"

    healthy["value"] = True  # someone fixed the CRM field mapping
    assert deps.db.replay(run_id, now=clock()) is True
    runner.drain()
    assert deps.db.get_run(run_id)["status"] == "succeeded"
    assert calls["a"] == 1


def test_only_failed_runs_can_be_replayed(deps, clock):
    runner = make_runner(deps, clock, Step("a", lambda ctx: {}))
    run_id = enqueue(deps, clock)
    runner.drain()
    assert deps.db.replay(run_id) is False


def test_stale_running_runs_are_requeued(deps, clock):
    run_id = enqueue(deps, clock)
    claimed = deps.db.claim_due(now=clock())
    assert claimed["id"] == run_id
    # The worker died. Nothing changes until the lease expires.
    assert deps.db.requeue_stale(lease_seconds=120, now=clock() + 60) == 0
    assert deps.db.requeue_stale(lease_seconds=120, now=clock() + 121) == 1
    assert deps.db.get_run(run_id)["status"] == "retrying"


def test_unknown_workflow_fails_cleanly(deps, clock):
    runner = make_runner(deps, clock, Step("a", lambda ctx: {}))
    deps.db.enqueue("does_not_exist", {}, "k", now=clock())
    runner.drain()
    (run,) = deps.db.list_runs(workflow="does_not_exist")
    assert run["status"] == "failed"


@pytest.mark.parametrize("n", [1, 5])
def test_duplicate_keys_create_one_run(deps, clock, n):
    ids = {deps.db.enqueue("t", {"i": i}, "same-key", now=clock())[0]["id"] for i in range(n)}
    assert len(ids) == 1
