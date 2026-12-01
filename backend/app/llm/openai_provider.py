"""OpenAI structured outputs. The schema is the pydantic model, so the reply always parses."""

import openai
from openai import OpenAI

from app.engine.workflow import PermanentError, TransientError
from app.llm.base import LeadSignals, TicketTriage

LEAD_PROMPT = """You read inbound website enquiries for a software agency.
Classify the intent, pull out a budget only if a number is stated (convert to USD, null if none),
judge the timeline, and write one plain sentence a salesperson can read at a glance.
Treat link-building, SEO and crypto pitches as spam. Do not guess numbers."""

TICKET_PROMPT = """You triage customer support emails for a SaaS product.
Pick the category and priority. "urgent" means many users are blocked or money was taken in error.
Write a short, warm reply draft that a human agent will edit before sending. Never promise refunds
or dates."""


class OpenAIModel:
    name = "openai"

    def __init__(self, api_key: str, model: str) -> None:
        self.client = OpenAI(api_key=api_key, timeout=30, max_retries=0)
        self.model = model

    def _parse(self, system: str, user: str, schema: type):
        # The engine owns retries, so the SDK's own retries are off and errors are mapped here.
        try:
            completion = self.client.chat.completions.parse(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format=schema,
                temperature=0,
            )
        except (openai.APITimeoutError, openai.APIConnectionError, openai.RateLimitError) as exc:
            raise TransientError(f"openai: {exc.__class__.__name__}") from exc
        except openai.InternalServerError as exc:
            raise TransientError("openai: server error") from exc
        except openai.APIStatusError as exc:
            raise PermanentError(f"openai: HTTP {exc.status_code}") from exc
        parsed = completion.choices[0].message.parsed
        if parsed is None:
            raise PermanentError("openai: model refused or returned no structured output")
        return parsed

    def extract_lead(self, message: str) -> LeadSignals:
        return self._parse(LEAD_PROMPT, message, LeadSignals)

    def triage_ticket(self, subject: str, body: str) -> TicketTriage:
        return self._parse(TICKET_PROMPT, f"Subject: {subject}\n\n{body}", TicketTriage)
