"""Placeholder replies for LLM_PROVIDER=mock (no API key configured).

They let the app run end to end without an AI model. They follow the project's honesty rules
anyway: they never state placement facts and never claim that an action happened.
"""

import re

_GREETINGS = {"hi", "hello", "hey", "namaste", "namaskar", "hii"}
_SUPPORT_WORDS = {"ticket", "issue", "problem", "complaint", "error", "help", "status"}
_PLACEMENT_WORDS = {
    "placement", "placements", "internship", "internships", "company", "companies",
    "cgpa", "job", "jobs", "batch", "hiring", "eligibility", "eligible", "deadline",
}


def mock_reply(message: str) -> str:
    words = set(re.findall(r"[a-z]+", message.lower()))

    if words & _SUPPORT_WORDS:
        return (
            "[Mock mode] It sounds like you need support, but no AI model is configured, so I can't "
            "raise or look up tickets from chat, and no ticket has been created. You can still use the "
            "ticket API, or configure an AI model in .env."
        )
    if words & _PLACEMENT_WORDS:
        return (
            "[Mock mode] No AI model is configured, so I can't understand placement questions or "
            "search the placement records from chat, and I won't guess. Configure an AI model in "
            ".env to enable placement answers."
        )
    if words & _GREETINGS:
        return "[Mock mode] Hello! The connection to the CampusConnect server is working."
    return (
        "[Mock mode] Your message reached the CampusConnect server, but no AI model is configured "
        "(LLM_PROVIDER=mock), so this is a placeholder reply."
    )
