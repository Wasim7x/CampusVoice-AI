"""Checking support-ticket details one at a time, as a student gives them in a conversation.

A ticket needs four details: name, email, category and description. Spoken, they arrive one by
one, in everyday words, sometimes in a spoken form. This module turns each into the value the
ticket API expects, with the same rules (schemas/ticket.py), or says exactly what is wrong with it,
so the student is asked again for that one detail only.

- Spoken emails: "priya dot sharma at gmail dot com" and "priya7x at the rate gmail.com" become
  priya.sharma@gmail.com and priya7x@gmail.com. Only the spoken *format* changes, never a word.
  When the recognizer left gaps between words ("priya sharma@gmail.com") the address could be
  priyasharma or priya.sharma, so it is saved joined but flagged: the student must confirm it.
- Categories: everyday words map to the five internal categories ("technical issue" -> technical,
  "certificates" -> documents). A word that fits more than one ("placement": registration or
  eligibility?) is never guessed: the caller is told which options to ask about.

Pure functions only: no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import EmailStr, TypeAdapter, ValidationError

from app.core.errors import AppError, clean_validation_message
from app.schemas.ticket import TicketCategory, clean_description, clean_name
from app.services.ticket_service import check_email_domain

TICKET_FIELDS = ("student_name", "email", "category", "description")
FIELD_LABELS = {"student_name": "name", "email": "email", "category": "category", "description": "description"}
CATEGORY_LABELS = {
    TicketCategory.PLACEMENT_REGISTRATION: "placement registration",
    TicketCategory.ELIGIBILITY: "eligibility",
    TicketCategory.DOCUMENTS: "documents",
    TicketCategory.TECHNICAL: "a technical problem (portal, login, website)",
    TicketCategory.OTHER: "something else",
}

_EMAIL = TypeAdapter(EmailStr)

# ---------- spoken emails ----------

# Applied in order. "at" only becomes "@" when the address has no "@" yet.
_SPOKEN_SYMBOLS = [
    (re.compile(r"\s*(?:\bat\s+the\s+rate(?:\s+of)?\b|\bat\s+sign\b|एट\s*द\s*रेट|@)\s*"), "@"),
    (re.compile(r"\s*\b(?:dot|period)\b\s*|\s*डॉट\s*|\s*डोट\s*"), "."),
    (re.compile(r"\s*\bunderscore\b\s*"), "_"),
    (re.compile(r"\s*\b(?:dash|hyphen)\b\s*"), "-"),
]
_SPOKEN_AT = re.compile(r"\s+(?:at|एट)\s+")


@dataclass(frozen=True)
class SpokenEmail:
    address: str
    joined_words: bool  # gaps between words were removed: the student should confirm it


def normalize_spoken_email(raw: str) -> SpokenEmail:
    """Turn a spoken or recognizer-written email into a plain address (not yet validated)."""
    text = " ".join(raw.strip().lower().split()).strip(" .,;:!?")
    for pattern, symbol in _SPOKEN_SYMBOLS:
        text = pattern.sub(symbol, text)
    if "@" not in text:
        text = _SPOKEN_AT.sub("@", text, count=1)
    local, _, domain = text.partition("@")
    # Gaps between single letters or digits are spelling ("p r i y a 7"): joining them is not a guess.
    # A gap between two real words could have been a dot or nothing, so that case is flagged.
    joined = bool(re.search(r"[a-z0-9]{2}\s+[a-z0-9]{2}", local))
    address = re.sub(r"\s+", "", text)
    return SpokenEmail(address=address, joined_words=joined and bool(domain))


# ---------- categories ----------

_CATEGORY_WORDS: dict[TicketCategory, tuple[str, ...]] = {
    TicketCategory.PLACEMENT_REGISTRATION: (
        "placement registration", "registration", "register", "registering", "sign up", "signup", "enrol",
        "enroll", "enrollment", "enrolment", "रजिस्ट्रेशन", "पंजीकरण",
    ),
    TicketCategory.ELIGIBILITY: (
        "eligibility", "eligible", "criteria", "cgpa", "cut off", "cutoff", "backlog", "backlogs",
        "एलिजिबिलिटी", "योग्यता", "पात्रता",
    ),
    TicketCategory.DOCUMENTS: (
        "documents", "document", "docs", "certificate", "certificates", "marksheet", "marksheets",
        "mark sheet", "transcript", "noc", "id card", "offer letter", "dastavez", "dastavej",
        "डॉक्यूमेंट", "डॉक्यूमेंट्स", "दस्तावेज़", "दस्तावेज", "प्रमाणपत्र",
    ),
    TicketCategory.TECHNICAL: (
        "technical", "tech", "portal", "login", "log in", "website", "site", "password", "otp", "app",
        "bug", "not loading", "crash", "crashing", "टेक्निकल", "तकनीकी", "लॉगिन", "पोर्टल", "वेबसाइट",
    ),
    TicketCategory.OTHER: (
        "other", "others", "something else", "anything else", "general", "kuch aur", "अन्य", "कुछ और",
    ),
}
# Words that point to placements without saying which part: ask, don't guess.
_PLACEMENT_WORDS = ("placement", "placements", "प्लेसमेंट", "job", "jobs", "internship", "internships")
_PLACEMENT_OPTIONS = [TicketCategory.PLACEMENT_REGISTRATION, TicketCategory.ELIGIBILITY]


def _has_phrase(text: str, phrase: str) -> bool:
    return re.search(rf"(?<![\w\u0900-\u097F]){re.escape(phrase)}(?![\w\u0900-\u097F])", text) is not None


@dataclass(frozen=True)
class CategoryMatch:
    category: TicketCategory | None
    options: list[TicketCategory] = field(default_factory=list)  # set when it must be asked


def match_category(raw: str) -> CategoryMatch:
    text = " ".join(re.sub(r"[^\w\u0900-\u097F\s]", " ", raw.lower().replace("_", " ")).split())
    for category in TicketCategory:
        if text == category.value.replace("_", " "):
            return CategoryMatch(category)
    found = [c for c, words in _CATEGORY_WORDS.items() if any(_has_phrase(text, w) for w in words)]
    if len(found) == 1:
        return CategoryMatch(found[0])
    if len(found) > 1:
        return CategoryMatch(None, found)
    if any(_has_phrase(text, w) for w in _PLACEMENT_WORDS):
        return CategoryMatch(None, list(_PLACEMENT_OPTIONS))
    return CategoryMatch(None)


# ---------- how the student wants to give the details ----------

_FORM_WORDS = re.compile(r"\b(?:forms?|fill(?:ing)?\s+(?:it\s+)?(?:out|in|up))\b|फ़ॉर्म|फॉर्म|फार्म", re.IGNORECASE)
_TALK_WORDS = re.compile(
    r"\b(?:speak(?:ing)?|talk(?:ing)?|tell(?:ing)?|say(?:ing)?|voice|chat(?:ting)?|typ(?:e|ing)|conversation|"
    r"bol(?:kar|ke|ungi|unga)?|bata(?:kar|ke|na|ungi|unga|ti|ta)?)\b|बोल|बता|चैट",
    re.IGNORECASE,
)


def mentions_form(text: str) -> bool:
    """The message mentions a form ("give me a form", "फ़ॉर्म"): the agent treats it as a ticket turn."""
    return bool(_FORM_WORDS.search(text or ""))


def match_method(text: str) -> str | None:
    """The answer to "form, or by speaking?": "form", "conversation", or None when unclear (both
    kinds of words, or neither), in which case the model reads the answer instead."""
    form, talk = bool(_FORM_WORDS.search(text or "")), bool(_TALK_WORDS.search(text or ""))
    if form == talk:
        return None
    return "form" if form else "conversation"


# ---------- one detail ----------

@dataclass(frozen=True)
class FieldCheck:
    value: str | None = None  # the cleaned value to save, when it is valid
    error: str | None = None  # why it can't be saved
    options: list[str] = field(default_factory=list)  # category only: what to ask between
    confirm: bool = False  # email only: spoken with gaps, so read it back and ask


def check_field(name: str, raw: str, allowed_email_domains: list[str]) -> FieldCheck:
    """Check one ticket detail with the same rules as the ticket API."""
    try:
        if name == "student_name":
            return FieldCheck(value=clean_name(raw))
        if name == "description":
            return FieldCheck(value=clean_description(raw))
        if name == "email":
            spoken = normalize_spoken_email(raw)
            address = str(_EMAIL.validate_python(spoken.address)).lower()
            check_email_domain(address, allowed_email_domains)
            return FieldCheck(value=address, confirm=spoken.joined_words)
        if name == "category":
            match = match_category(raw)
            if match.category is not None:
                return FieldCheck(value=match.category.value)
            if match.options:
                return FieldCheck(options=[c.value for c in match.options])
            return FieldCheck(error=(
                "That category isn't one of the options. Use placement_registration, eligibility, "
                "documents, technical or other (other if none fits)."
            ))
    except ValidationError as exc:
        return FieldCheck(error=clean_validation_message(exc.errors()[0]["msg"]))
    except (ValueError, AppError) as exc:
        return FieldCheck(error=getattr(exc, "message", None) or str(exc))
    raise ValueError(f"unknown ticket field {name!r}")
