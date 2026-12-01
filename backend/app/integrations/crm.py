"""CRM writes.

The CRM sits behind a plain webhook (a HubSpot workflow, a Zapier catch hook, your own endpoint),
so this code does not care which CRM it is. A local `contacts` table mirrors what was sent so the
dedupe step can answer "have we seen this email" without a round trip.
"""

import hashlib
from typing import Any

from app.db import Database
from app.engine.workflow import TransientError
from app.integrations.outbound import Outbound

LIFECYCLE = {"hot": "sales_qualified", "warm": "marketing_qualified", "cold": "lead"}


def crm_id_for(email: str) -> str:
    return "c_" + hashlib.sha1(email.encode()).hexdigest()[:12]


class CRM:
    def __init__(self, outbound: Outbound, db: Database, webhook_url: str | None) -> None:
        self.outbound = outbound
        self.db = db
        self.webhook_url = webhook_url

    def upsert_contact(
        self,
        run_id: str,
        attempt: int,
        lead: dict[str, Any],
        tier: str,
        score: int,
        summary: str,
        simulate: str | None = None,
    ) -> dict[str, Any]:
        # Demo hook: lets the dashboard show a retry without a real flaky CRM. Dry-run only.
        if simulate == "crm_timeout" and self.outbound.settings.dry_run and attempt < 3:
            raise TransientError("crm: timed out (simulated)")

        crm_id = crm_id_for(lead["email"])
        body = {
            "action": "upsert_contact",
            "id": crm_id,
            "email": lead["email"],
            "name": lead["name"],
            "company": lead.get("company"),
            "lifecycle_stage": LIFECYCLE[tier],
            "lead_score": score,
            "note": summary,
            "source": lead.get("source", "website"),
        }
        result = self.outbound.send(run_id, "crm", self.webhook_url, body)
        created = self.db.upsert_contact(
            lead["email"], crm_id, lead["name"], lead.get("company"), tier, run_id
        )
        return {
            "crm_id": crm_id,
            "crm_action": "created" if created else "updated",
            "delivered": result["delivered"],
        }

    def create_ticket(
        self, run_id: str, ticket: dict[str, Any], triage: dict[str, Any]
    ) -> dict[str, Any]:
        ticket_id = "t_" + hashlib.sha1(f"{run_id}".encode()).hexdigest()[:10]
        body = {
            "action": "create_ticket",
            "id": ticket_id,
            "email": ticket["email"],
            "subject": ticket["subject"],
            "category": triage["category"],
            "priority": triage["priority"],
            "draft_reply": triage["suggested_reply"],
        }
        result = self.outbound.send(run_id, "crm", self.webhook_url, body)
        return {"ticket_id": ticket_id, "delivered": result["delivered"]}
