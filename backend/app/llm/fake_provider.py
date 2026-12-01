"""Deterministic keyword rules so the whole system runs and tests offline.

Good enough to demo the routing. Not meant to compete with the real model.
"""

import re

from app.llm.base import Intent, LeadSignals, TicketTriage, Timeline

_SPAM = ("seo services", "backlinks", "guest post", "rank your website", "crypto", "casino")
_JOBS = ("job", "hiring me", "resume", "cv ", "internship", "open position")
_PARTNER = ("partner", "reseller", "white label", "white-label", "referral")
_SUPPORT = ("not working", "bug", "error", "refund", "can't log", "cannot log", "broken")
_BUYING = ("quote", "pricing", "build", "need", "looking for", "proposal", "demo", "hire you")

_BUDGET = re.compile(
    r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(k)?\b|\b(\d[\d,]*)\s*(k)?\s*(?:usd|dollars)\b", re.IGNORECASE
)


def _has(text: str, words: tuple[str, ...]) -> bool:
    return any(w in text for w in words)


def _budget(message: str) -> int | None:
    match = _BUDGET.search(message)
    if not match:
        return None
    number = match.group(1) or match.group(3)
    k = match.group(2) or match.group(4)
    value = float(number.replace(",", ""))
    return int(value * 1000 if k else value)


def _timeline(text: str) -> Timeline:
    if re.search(r"asap|urgent|this week|immediately|right away", text):
        return "now"
    if re.search(
        r"this quarter|next month|within (a|one|two|\d) months?|by (jan|feb|mar|q\d)", text
    ):
        return "this_quarter"
    if re.search(r"next year|later|just exploring|no rush", text):
        return "later"
    return "unknown"


class FakeModel:
    name = "fake"

    def extract_lead(self, message: str) -> LeadSignals:
        text = message.lower()
        intent: Intent
        if _has(text, _SPAM):
            intent = "spam"
        elif _has(text, _JOBS):
            intent = "job_seeker"
        elif _has(text, _SUPPORT):
            intent = "support"
        elif _has(text, _PARTNER):
            intent = "partnership"
        elif _has(text, _BUYING):
            intent = "buying"
        else:
            intent = "other"
        first_sentence = re.split(r"(?<=[.!?])\s", message.strip(), maxsplit=1)[0]
        return LeadSignals(
            intent=intent,
            budget_usd=_budget(message),
            timeline=_timeline(text),
            summary=first_sentence[:200],
        )

    def triage_ticket(self, subject: str, body: str) -> TicketTriage:
        text = f"{subject}\n{body}".lower()
        if _has(text, ("how do i", "how to", "where can i")):
            category = "how_to"
        elif _has(text, ("charge", "invoice", "refund", "billing", "payment")):
            category = "billing"
        elif _has(
            text, ("error", "bug", "crash", "broken", "not working", "500", "down", "outage")
        ):
            category = "bug"
        elif _has(text, ("password", "login", "log in", "2fa", "account")):
            category = "account"
        elif _has(text, ("love", "suggest", "feature request", "would be great")):
            category = "feedback"
        else:
            category = "other"

        angry = _has(text, ("unacceptable", "furious", "worst", "cancel", "!!!", "ridiculous"))
        down = _has(text, ("down", "outage", "all users", "production", "can't access"))
        if down or (angry and category in ("billing", "bug")):
            priority = "urgent"
        elif category in ("bug", "billing") or angry:
            priority = "high"
        elif category == "feedback":
            priority = "low"
        else:
            priority = "normal"

        sentiment = (
            "angry" if angry else "positive" if "thank" in text or "love" in text else ("neutral")
        )
        reply = {
            "billing": "Thanks for flagging this. I'm checking the charge on your account now "
            "and will confirm what happened and the fix today.",
            "bug": "Thanks for the report. I've passed the details to engineering and will "
            "update you as soon as we have a fix or a workaround.",
            "account": "I can help with access. Could you confirm the email on the account so I "
            "can reset it safely?",
            "how_to": "Good question. Here is where to find it, and reply if anything is unclear.",
            "feedback": "Thank you, this is useful. I've shared it with the product team.",
            "other": "Thanks for getting in touch. I'm looking into this and will reply shortly.",
        }[category]
        return TicketTriage(
            category=category,
            priority=priority,
            sentiment=sentiment,
            summary=subject.strip()[:160] or body.strip()[:160],
            suggested_reply=reply,
        )
