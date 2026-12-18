"""Small, predictable text-matching helpers shared by placement and FAQ search.

Matching is on whole words (tokens), not substrings: the keyword "ai" matches "AI/ML Intern" but
not "Chennai" or "maintain". A crude plural rule ("internships" -> "internship",
"opportunities" -> "opportunity") is applied to both sides, so the two stay consistent.
"""

import re

_TOKEN = re.compile(r"[a-z0-9+#]+")


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def token_set(text: str | None) -> set[str]:
    """'AI/ML Interns' -> {'ai', 'ml', 'intern'}"""
    return {_stem(t) for t in _TOKEN.findall((text or "").lower())}


def compact(text: str | None) -> str:
    """For names and skills where spacing and punctuation vary: 'Node.js' -> 'nodejs',
    'Machine Learning' -> 'machinelearning', 'Demo Analytics Co.' -> 'demoanalyticsco'."""
    return re.sub(r"[^a-z0-9+#]", "", (text or "").lower())
