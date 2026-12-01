"""Slack incoming-webhook messages built with Block Kit."""

from typing import Any

from app.integrations.outbound import Outbound


def _fields(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "type": "section",
        "fields": [{"type": "mrkdwn", "text": f"*{k}*\n{v}"} for k, v in pairs],
    }


def hot_lead_message(
    lead: dict[str, Any], score: int, reasons: list[str], summary: str, crm_id: str
) -> dict[str, Any]:
    budget = lead.get("budget_usd")
    return {
        "text": f"Hot lead: {lead['name']} ({score}/100)",
        "blocks": [
            {"type": "header", "text": {"type": "plain_text", "text": f"Hot lead · {score}/100"}},
            {"type": "section", "text": {"type": "mrkdwn", "text": f"> {summary}"}},
            _fields(
                [
                    ("Name", lead["name"]),
                    ("Company", lead.get("company") or "not given"),
                    ("Email", lead["email"]),
                    ("Budget", f"${budget:,}" if budget else "not stated"),
                ]
            ),
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": "Why: " + "; ".join(reasons)},
                    {"type": "mrkdwn", "text": f"CRM: `{crm_id}`"},
                ],
            },
        ],
    }


def escalation_message(ticket: dict[str, Any], triage: dict[str, Any]) -> dict[str, Any]:
    title = f"{triage['priority'].title()} · {ticket['subject']}"[:150]
    return {
        "text": f"{triage['priority'].upper()} ticket: {ticket['subject']}",
        "blocks": [
            {"type": "header", "text": {"type": "plain_text", "text": title}},
            _fields(
                [
                    ("Customer", ticket["email"]),
                    ("Plan", ticket.get("plan") or "unknown"),
                    ("Category", triage["category"]),
                    ("Sentiment", triage["sentiment"]),
                ]
            ),
            {"type": "section", "text": {"type": "mrkdwn", "text": f"> {triage['summary']}"}},
        ],
    }


class Slack:
    def __init__(self, outbound: Outbound, webhook_url: str | None) -> None:
        self.outbound = outbound
        self.webhook_url = webhook_url

    def post(self, run_id: str, message: dict[str, Any]) -> dict[str, Any]:
        return self.outbound.send(run_id, "slack", self.webhook_url, message)
