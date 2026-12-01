"""Lead scoring in plain code.

The model only extracts signals. The score is rules, so sales can read why a lead is hot and
change a threshold in a pull request instead of re-prompting a model.
"""

from typing import Any

FREE_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "yahoo.com",
        "hotmail.com",
        "outlook.com",
        "icloud.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "live.com",
        "msn.com",
        "gmx.com",
        "yandex.com",
    }
)

HOT = 70
WARM = 40


def score_lead(
    signals: dict[str, Any], free_email: bool, has_company: bool
) -> tuple[int, str, list[str]]:
    score = 0
    reasons: list[str] = []

    intent = signals["intent"]
    if intent == "buying":
        score += 40
        reasons.append("wants to buy (+40)")
    elif intent == "partnership":
        score += 20
        reasons.append("partnership enquiry (+20)")
    else:
        score += 5
        reasons.append(f"intent {intent} (+5)")

    budget = signals.get("budget_usd") or 0
    if budget >= 10_000:
        score += 25
        reasons.append(f"budget ${budget:,} (+25)")
    elif budget >= 3_000:
        score += 15
        reasons.append(f"budget ${budget:,} (+15)")
    elif budget > 0:
        score += 5
        reasons.append(f"budget ${budget:,} (+5)")

    timeline = signals.get("timeline")
    if timeline == "now":
        score += 20
        reasons.append("starting now (+20)")
    elif timeline == "this_quarter":
        score += 10
        reasons.append("this quarter (+10)")

    if not free_email:
        score += 10
        reasons.append("business email (+10)")
    if has_company:
        score += 5
        reasons.append("company named (+5)")

    score = min(score, 100)
    tier = "hot" if score >= HOT else "warm" if score >= WARM else "cold"
    return score, tier, reasons
