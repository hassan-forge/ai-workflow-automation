from typing import Literal, Protocol

from pydantic import BaseModel, Field

Intent = Literal["buying", "partnership", "job_seeker", "support", "spam", "other"]
Timeline = Literal["now", "this_quarter", "later", "unknown"]


class LeadSignals(BaseModel):
    """What the model reads out of a free-text enquiry. Scoring happens in code, not here."""

    intent: Intent
    budget_usd: int | None = Field(description="Stated budget in USD, null if not stated")
    timeline: Timeline
    summary: str = Field(description="One sentence a salesperson can read in Slack")


class TicketTriage(BaseModel):
    category: Literal["billing", "bug", "how_to", "account", "feedback", "other"]
    priority: Literal["urgent", "high", "normal", "low"]
    sentiment: Literal["angry", "neutral", "positive"]
    summary: str
    suggested_reply: str = Field(description="Short draft reply for a human agent to edit")


class AutomationModel(Protocol):
    name: str

    def extract_lead(self, message: str) -> LeadSignals: ...

    def triage_ticket(self, subject: str, body: str) -> TicketTriage: ...
