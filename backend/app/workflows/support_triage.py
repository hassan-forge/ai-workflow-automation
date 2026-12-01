"""Support email -> AI triage -> escalate urgent ones to Slack -> ticket with a draft reply."""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.engine import Step, StepContext, Workflow
from app.integrations.slack import escalation_message


class TicketIn(BaseModel):
    email: str = Field(min_length=3)
    subject: str = Field(default="", max_length=300)
    body: str = Field(min_length=1, max_length=20000)
    plan: Literal["free", "pro", "enterprise"] | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return v.strip().lower()


def validate(ctx: StepContext) -> dict[str, Any]:
    return {"ticket": TicketIn.model_validate(ctx.payload).model_dump()}


def triage(ctx: StepContext) -> dict[str, Any]:
    t = ctx.data["ticket"]
    result = ctx.deps.model.triage_ticket(t["subject"], t["body"])
    return {"triage": result.model_dump(), "model": ctx.deps.model.name}


def needs_escalation(data: dict[str, Any]) -> bool:
    priority = data["triage"]["priority"]
    plan = data["ticket"].get("plan")
    return priority == "urgent" or (priority == "high" and plan == "enterprise")


def escalate(ctx: StepContext) -> dict[str, Any]:
    result = ctx.deps.slack.post(
        ctx.run_id, escalation_message(ctx.data["ticket"], ctx.data["triage"])
    )
    return {"escalated": True, "slack_delivered": result["delivered"]}


def create_ticket(ctx: StepContext) -> dict[str, Any]:
    return ctx.deps.crm.create_ticket(ctx.run_id, ctx.data["ticket"], ctx.data["triage"])


WORKFLOW = Workflow(
    name="support_triage",
    description="Categorise and prioritise support email, escalate urgent ones and open a ticket "
    "with a draft reply.",
    steps=(
        Step("validate", validate, description="Check the email fields"),
        Step("triage", triage, description="AI picks category, priority and drafts a reply"),
        Step(
            "escalate",
            escalate,
            when=needs_escalation,
            description="Slack escalation for urgent, or high on enterprise",
        ),
        Step("create_ticket", create_ticket, description="Open the ticket with the draft reply"),
    ),
    samples={
        "outage": {
            "email": "ops@acme-retail.com",
            "subject": "Dashboard down for all users",
            "body": "Since 9am none of our staff can access the dashboard. "
            "This is production and it is unacceptable.",
            "plan": "enterprise",
        },
        "how_to": {
            "email": "maria@smallshop.co",
            "subject": "How do I export invoices?",
            "body": "Hi, how do I export last month's invoices as CSV? Thanks!",
            "plan": "pro",
        },
    },
)
