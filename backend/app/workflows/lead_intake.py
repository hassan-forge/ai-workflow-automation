"""Website form -> clean -> dedupe -> AI enrich -> screen -> score -> CRM -> Slack.

Support requests that arrive through the sales form are handed to the support_triage workflow
as a child run instead of being scored as leads.
"""

import re
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.engine import PermanentError, Skip, Step, StepContext, Workflow
from app.integrations.slack import hot_lead_message
from app.workflows.scoring import FREE_EMAIL_DOMAINS, score_lead

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.IGNORECASE)


class LeadIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str
    company: str | None = Field(default=None, max_length=160)
    message: str = Field(min_length=1, max_length=5000)
    source: str = "website"
    # Demo only: makes the CRM step time out twice so the dashboard shows a retry.
    simulate: str | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not EMAIL.match(v):
            raise ValueError("not a valid email address")
        return v

    @field_validator("name", "message")
    @classmethod
    def _strip(cls, v: str) -> str:
        return " ".join(v.split())

    @field_validator("company")
    @classmethod
    def _company(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        return v or None


def validate(ctx: StepContext) -> dict[str, Any]:
    lead = LeadIn.model_validate(ctx.payload)
    return {"lead": lead.model_dump()}


def dedupe(ctx: StepContext) -> dict[str, Any]:
    existing = ctx.deps.db.get_contact(ctx.data["lead"]["email"])
    return {
        "existing_contact": existing is not None,
        "previous_tier": existing["tier"] if existing else None,
    }


def enrich(ctx: StepContext) -> dict[str, Any]:
    lead = ctx.data["lead"]
    signals = ctx.deps.model.extract_lead(lead["message"])
    domain = lead["email"].split("@", 1)[1]
    return {
        "signals": signals.model_dump(),
        "email_domain": domain,
        "free_email": domain in FREE_EMAIL_DOMAINS,
        "model": ctx.deps.model.name,
    }


def screen(ctx: StepContext) -> dict[str, Any]:
    intent = ctx.data["signals"]["intent"]
    if intent == "spam":
        raise Skip("spam: not added to the CRM")
    if intent == "job_seeker":
        raise Skip("job application: not a sales lead")
    if intent == "support":
        lead = ctx.data["lead"]
        child, _ = ctx.deps.db.enqueue(
            "support_triage",
            {
                "email": lead["email"],
                "subject": f"Via contact form: {ctx.data['signals']['summary'][:80]}",
                "body": lead["message"],
            },
            idempotency_key=f"handoff:{ctx.run_id}",
            parent_run_id=ctx.run_id,
            now=ctx.now,
        )
        raise Skip(f"support request: handed to support_triage {child['id']}")
    return {"screened": True}


def score(ctx: StepContext) -> dict[str, Any]:
    value, tier, reasons = score_lead(
        ctx.data["signals"], ctx.data["free_email"], bool(ctx.data["lead"].get("company"))
    )
    return {"score": value, "tier": tier, "reasons": reasons}


def upsert_crm(ctx: StepContext) -> dict[str, Any]:
    lead = {**ctx.data["lead"], "budget_usd": ctx.data["signals"].get("budget_usd")}
    return ctx.deps.crm.upsert_contact(
        ctx.run_id,
        ctx.attempt,
        lead,
        ctx.data["tier"],
        ctx.data["score"],
        ctx.data["signals"]["summary"],
        simulate=ctx.data["lead"].get("simulate"),
    )


def alert_sales(ctx: StepContext) -> dict[str, Any]:
    lead = {**ctx.data["lead"], "budget_usd": ctx.data["signals"].get("budget_usd")}
    if not ctx.data.get("crm_id"):
        raise PermanentError("no CRM id to link in the alert")
    message = hot_lead_message(
        lead,
        ctx.data["score"],
        ctx.data["reasons"],
        ctx.data["signals"]["summary"],
        ctx.data["crm_id"],
    )
    result = ctx.deps.slack.post(ctx.run_id, message)
    return {"slack_alerted": True, "slack_delivered": result["delivered"]}


WORKFLOW = Workflow(
    name="lead_intake",
    description="Qualify website enquiries with AI, write them to the CRM and alert sales on hot "
    "leads.",
    steps=(
        Step("validate", validate, description="Check and normalise the form fields"),
        Step("dedupe", dedupe, description="Look up the email in the CRM mirror"),
        Step("enrich", enrich, description="AI reads intent, budget and timeline"),
        Step("screen", screen, description="Drop spam and job mail, hand support to triage"),
        Step("score", score, description="Rule-based score and tier with reasons"),
        Step("upsert_crm", upsert_crm, description="Create or update the CRM contact"),
        Step(
            "alert_sales",
            alert_sales,
            when=lambda d: d.get("tier") == "hot",
            description="Slack alert, hot leads only",
        ),
    ),
    samples={
        "hot_lead": {
            "name": "Sara Malik",
            "email": "sara@northwind-logistics.com",
            "company": "Northwind Logistics",
            "message": "We need a customer portal with AI document search built ASAP. "
            "Budget is around $25k and we want to start this month.",
        },
        "warm_lead": {
            "name": "Tom Reed",
            "email": "tom.reed@gmail.com",
            "message": "Looking for pricing on a small internal dashboard. "
            "Probably within two months, budget $4,000.",
        },
        "spam": {
            "name": "Rank Boost",
            "email": "offers@rankboost.biz",
            "message": "We offer SEO services and high quality backlinks to rank your website.",
        },
        "support_via_form": {
            "name": "Ana Costa",
            "email": "ana@costa-studio.pt",
            "company": "Costa Studio",
            "message": "Our export is not working since yesterday and shows an error 500.",
        },
        "flaky_crm": {
            "name": "Lee Chen",
            "email": "lee@brightpath.io",
            "company": "BrightPath",
            "message": "Need a quote to build an AI chatbot for our clinic. Budget $12k, "
            "this quarter.",
            "simulate": "crm_timeout",
        },
    },
)
