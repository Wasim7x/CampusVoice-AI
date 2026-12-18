"""Placeholder replies used until the real AI agent is connected in Stage 3.

These replies exist only to prove the frontend-to-backend round trip. They follow the project's
honesty rules anyway: they never state placement facts and never claim that an action happened.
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
            "[Mock mode] It sounds like you need support. Ticket creation is not connected yet, "
            "so no ticket has been created."
        )
    if words & _PLACEMENT_WORDS:
        return (
            "[Mock mode] Placement search is not connected yet, so I can't share any placement "
            "details. Once it is, I will answer only from the placement records database."
        )
    if words & _GREETINGS:
        return "[Mock mode] Hello! The connection to the CampusConnect server is working."
    return (
        "[Mock mode] Your message reached the CampusConnect server. The AI agent is not connected "
        "yet, so this is a placeholder reply."
    )
