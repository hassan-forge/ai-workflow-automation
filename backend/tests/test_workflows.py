"""The two real workflows, end to end through the runner with the offline model."""

from app.llm.fake_provider import FakeModel
from app.workflows.lead_intake import WORKFLOW as LEAD
from app.workflows.scoring import score_lead
from app.workflows.support_triage import WORKFLOW as SUPPORT


def run_sample(deps, runner, clock, workflow, sample, key="k"):
    run, _ = deps.db.enqueue(workflow.name, workflow.samples[sample], key, now=clock())
    runner.drain()
    return deps.db.get_run(run["id"])


def channels(deps, run_id):
    return [m["channel"] for m in deps.db.list_outbox(run_id)]


def test_hot_lead_goes_to_crm_and_slack(deps, runner, clock):
    run = run_sample(deps, runner, clock, LEAD, "hot_lead")
    assert run["status"] == "succeeded"
    ctx = run["context"]
    assert ctx["tier"] == "hot"
    assert ctx["signals"]["budget_usd"] == 25_000
    assert ctx["crm_action"] == "created"
    assert channels(deps, run["id"]) == ["crm", "slack"]
    slack = deps.db.list_outbox(run["id"])[1]["body"]
    assert "Hot lead" in slack["text"]


def test_warm_lead_goes_to_crm_only(deps, runner, clock):
    run = run_sample(deps, runner, clock, LEAD, "warm_lead")
    assert run["context"]["tier"] == "warm"
    assert run["context"]["free_email"] is True
    assert channels(deps, run["id"]) == ["crm"]


def test_spam_is_skipped_and_never_reaches_the_crm(deps, runner, clock):
    run = run_sample(deps, runner, clock, LEAD, "spam")
    assert run["status"] == "skipped"
    assert channels(deps, run["id"]) == []
    assert deps.db.get_contact("offers@rankboost.biz") is None


def test_support_request_is_handed_to_triage(deps, runner, clock):
    run = run_sample(deps, runner, clock, LEAD, "support_via_form")
    assert run["status"] == "skipped"
    assert "support_triage" in run["last_error"]
    (child,) = deps.db.list_runs(workflow="support_triage")
    assert child["parent_run_id"] == run["id"]
    assert child["status"] == "succeeded"  # drained in the same pass
    assert child["context"]["triage"]["category"] == "bug"


def test_repeat_contact_is_updated_not_duplicated(deps, runner, clock):
    first = run_sample(deps, runner, clock, LEAD, "hot_lead", key="a")
    second = run_sample(deps, runner, clock, LEAD, "hot_lead", key="b")
    assert first["context"]["existing_contact"] is False
    assert second["context"]["existing_contact"] is True
    assert second["context"]["crm_action"] == "updated"


def test_flaky_crm_retries_then_alerts_once(deps, runner, clock):
    run = run_sample(deps, runner, clock, LEAD, "flaky_crm")
    assert run["status"] == "retrying"
    for _ in range(3):
        clock.advance(100)
        runner.drain()
    run = deps.db.get_run(run["id"])
    assert run["status"] == "succeeded"
    assert run["attempts"] == 3
    failed = [s for s in deps.db.list_steps(run["id"]) if s["status"] == "failed"]
    assert [s["name"] for s in failed] == ["upsert_crm", "upsert_crm"]
    # The enrich step (the paid model call) ran once across all three attempts.
    enrich_runs = [s for s in deps.db.list_steps(run["id"]) if s["name"] == "enrich"]
    assert len(enrich_runs) == 1
    assert channels(deps, run["id"]) == ["crm", "slack"]


def test_invalid_email_fails_permanently(deps, runner, clock):
    run, _ = deps.db.enqueue(
        "lead_intake", {"name": "X", "email": "nope", "message": "hi"}, "k", now=clock()
    )
    runner.drain()
    run = deps.db.get_run(run["id"])
    assert run["status"] == "failed"
    assert run["attempts"] == 1
    assert "email" in run["last_error"]


def test_outage_on_enterprise_is_escalated(deps, runner, clock):
    run = run_sample(deps, runner, clock, SUPPORT, "outage")
    assert run["context"]["triage"]["priority"] == "urgent"
    assert channels(deps, run["id"]) == ["slack", "crm"]


def test_how_to_question_is_not_escalated(deps, runner, clock):
    run = run_sample(deps, runner, clock, SUPPORT, "how_to")
    assert run["context"]["triage"]["category"] == "how_to"
    steps = {s["name"]: s["status"] for s in deps.db.list_steps(run["id"])}
    assert steps["escalate"] == "skipped"
    assert channels(deps, run["id"]) == ["crm"]


def test_scoring_explains_itself():
    score, tier, reasons = score_lead(
        {"intent": "buying", "budget_usd": 12_000, "timeline": "now"},
        free_email=False,
        has_company=True,
    )
    assert (score, tier) == (100, "hot")
    assert any("budget" in r for r in reasons)

    score, tier, _ = score_lead(
        {"intent": "other", "budget_usd": None, "timeline": "unknown"},
        free_email=True,
        has_company=False,
    )
    assert tier == "cold"


def test_fake_model_reads_budgets():
    model = FakeModel()
    assert model.extract_lead("Budget $12k, need it soon").budget_usd == 12_000
    assert model.extract_lead("We can spend 8,500 USD").budget_usd == 8_500
    assert model.extract_lead("No idea on budget yet").budget_usd is None
