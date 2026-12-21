"""Speakable text: the copy of an assistant reply that is read aloud.

The page reads replies aloud with the browser's speech synthesis (Stage 7). Read as-is, a reply
would sound wrong in places: markdown stars and hashes, a long URL read character by character,
a ticket ID read as one word, "2026-12-31" read as a subtraction. This module prepares a spoken
copy; the text shown on screen is never changed.

- Code blocks, JSON and tool-style identifiers are dropped or softened: never read out.
- URLs become "the link shown on screen" (the link itself stays visible).
- Markdown markers, emoji and decorative symbols are removed.
- A short list is spoken as one sentence, the way a person would say it: "1. Data Analyst Intern –
  Demo Analytics Co." and the next items become "Data Analyst Intern at Demo Analytics Co., …
  and …". The screen keeps the list; the words are the same, only joined for listening.
- Headings and longer list items end with a pause, so they don't run together.
- Ticket IDs are spelled out ("C C 7 K 4 M 2 Q") so a student can write them down.
- Email addresses are said the way a person reads one out ("wasim underscore khan at gmail dot
  com"), so a read-back of a heard address can be checked by ear.
- ISO dates are read as dates ("31 December 2026", "31 दिसंबर 2026").
- Very long replies are cut at a sentence boundary, followed by "the rest is on screen".

Pure functions only: no I/O, easy to test.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from app.schemas.ticket import TICKET_ID_ALPHABET, TICKET_ID_LENGTH
from app.services.language import Language

MAX_SPOKEN_CHARS = 900  # roughly a minute of speech; the full reply is always on screen

LINK_PHRASE: dict[Language, str] = {
    "en": "the link shown on screen",
    "hi": "स्क्रीन पर दिया गया लिंक",
    "hinglish": "screen par diya gaya link",
}
REST_ON_SCREEN: dict[Language, str] = {
    "en": "The rest of the answer is on screen.",
    "hi": "बाकी जवाब स्क्रीन पर है।",
    "hinglish": "Baaki jawab screen par hai.",
}
ANSWER_ON_SCREEN: dict[Language, str] = {
    "en": "The answer is shown on screen.",
    "hi": "जवाब स्क्रीन पर दिखाया गया है।",
    "hinglish": "Jawab screen par dikhaya gaya hai.",
}
EN_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
             "September", "October", "November", "December"]
HI_MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त",
             "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]

_CODE_BLOCK = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
# A whole line that is a JSON object, or an array of objects/strings/arrays.
_JSON_LINE = re.compile(r"^\s*(?:\{.*\}|\[\s*[{\"\[].*\])\s*$", re.MULTILINE)
_JSON_OBJECT = re.compile(r"\{[^{}]*\"[^{}\"]*\"\s*:[^{}]*\}")  # {"key": value} inside a sentence
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)\s]+\)")
_URL = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]{}\"']+", re.IGNORECASE)
_INLINE_CODE = re.compile(r"`([^`]*)`")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}[-|:\s]*$", re.MULTILINE)
_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]*", re.MULTILINE)
_BULLET = re.compile(r"^[ \t]*(?:[-*•+▪◦]|\d{1,2}[.)])[ \t]+", re.MULTILINE)
_SNAKE_JOIN = re.compile(r"(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])")  # search_placement_records
_MASKED_EMAIL = re.compile(r"(\w)\*{2,}@")  # d***@example.com from the ticket-status lookup
_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_EMAIL_SYMBOLS = {".": " dot ", "_": " underscore ", "-": " dash ", "@": " at "}
_EMPHASIS = re.compile(r"\*+|_+")
_TICKET_ID = re.compile(rf"\bCC-([{TICKET_ID_ALPHABET}]{{{TICKET_ID_LENGTH}}})\b", re.IGNORECASE)
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_ARROWS = re.compile(r"\s*(?:->|=>|[→⇒➜➔])\s*")
_DEMO = re.compile(r"\bDEMO( DATA)?\b")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_ENDS_WITH_PAUSE = re.compile(r"[.!?।:;,…]$")
_SENTENCE_END = re.compile(r"[.!?।](?=\s)")
# "Role – Company" list items: spoken "Role at Company" when the left side names a role.
_ROLE_AND_COMPANY = re.compile(r"^(?P<role>.+?)\s+[–—-]\s+(?P<company>.+)$")
_ROLE_WORD = re.compile(
    r"\b(?:intern|internship|engineer|developer|analyst|scientist|designer|manager|trainee|associate|"
    r"consultant|executive|specialist|architect|researcher|programmer|officer|fresher|role|sde|apprentice)\b",
    re.IGNORECASE,
)
_ABBREVIATION_END = re.compile(r"\b(?:Co|Ltd|Inc|Pvt|Corp|LLP)\.$")
MAX_SPOKEN_ITEM_CHARS = 90  # longer items are read one by one, with a pause after each
AND_WORD: dict[Language, str] = {"en": ", and", "hi": " और", "hinglish": " aur"}


def to_speech_text(reply: str, language: Language = "en", max_chars: int = MAX_SPOKEN_CHARS) -> str:
    """Return the words to read aloud for `reply` ("" when there is nothing to say)."""
    if not reply or not reply.strip():
        return ""
    text = reply.replace("\r\n", "\n").replace("\r", "\n")

    # 1. Things that must never be spoken: code, JSON, raw identifiers.
    text = _CODE_BLOCK.sub("\n", text)
    text = _JSON_LINE.sub("", text)
    text = _JSON_OBJECT.sub("", text)
    text = _INLINE_CODE.sub(r"\1", text)
    text = _EMAIL.sub(_spoken_email, text)  # before underscores are dropped below
    text = _SNAKE_JOIN.sub(" ", text)

    # 2. Links: keep the link text, replace the address itself.
    text = _MD_LINK.sub(r"\1", text)
    text = _URL.sub(lambda m: _replace_url(m.group(0), language), text)

    # 3. Markdown structure and decoration.
    text = _TABLE_RULE.sub("", text)
    text = _HEADING.sub("", text)
    text = _speak_lists(text, language)
    text = _BULLET.sub("", text)
    text = _MASKED_EMAIL.sub(r"\1… @", text)
    text = _EMPHASIS.sub("", text)
    text = text.replace("|", ", ")
    text = _ARROWS.sub(", ", text)
    text = "".join(ch for ch in text if not _is_decoration(ch))

    # 4. Things that are easier to understand when read a particular way.
    text = _TICKET_ID.sub(lambda m: "C C " + " ".join(m.group(1).upper()), text)
    text = _ISO_DATE.sub(lambda m: _spoken_date(m, language), text)
    text = _DEMO.sub(lambda m: "demo data" if m.group(1) else "demo", text)

    # 5. One pause per line (list items, headings), then a single flowing paragraph.
    lines = [re.sub(r"\s+", " ", line).strip(" ,") for line in text.split("\n")]
    lines = [_with_pause(line) for line in lines if re.search(r"\w", line)]
    spoken = re.sub(r"\(\s*\)", "", " ".join(lines))
    spoken = re.sub(r"\s+([.,!?।:;])", r"\1", spoken)
    spoken = re.sub(r"\s{2,}", " ", spoken).strip()

    if not spoken:
        return ANSWER_ON_SCREEN[language]
    return _shorten(spoken, language, max_chars)


def _spoken_email(match: re.Match[str]) -> str:
    """priya_7.sharma@college.edu -> "priya underscore 7 dot sharma at college dot edu"."""
    spoken = re.sub(r"[._@-]", lambda m: _EMAIL_SYMBOLS[m.group(0)], match.group(0))
    return " ".join(spoken.split())


def _speak_lists(text: str, language: Language) -> str:
    """Join each run of two or more short list items into one spoken sentence."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        if not _BULLET.match(lines[i]):
            out.append(lines[i])
            i += 1
            continue
        # One list = consecutive items with the same kind of marker ("-", "*" or numbers), as in
        # Markdown; a blank line between items doesn't end it.
        kind = _marker_kind(lines[i])
        run: list[str] = []
        j = i
        while j < len(lines):
            if _BULLET.match(lines[j]) and _marker_kind(lines[j]) == kind:
                run.append(_BULLET.sub("", lines[j]).strip())
            elif not (not lines[j].strip() and j + 1 < len(lines) and _BULLET.match(lines[j + 1])
                      and _marker_kind(lines[j + 1]) == kind):
                break
            j += 1
        if len(run) >= 2 and all(_short_item(item) for item in run):
            out.append(_series([_spoken_item(item, language) for item in run], language))
        else:
            out.extend(lines[i:j])
        i = j
    return "\n".join(out)


def _marker_kind(line: str) -> str:
    marker = line.strip()[:1]
    return "number" if marker.isdigit() else marker


def _short_item(item: str) -> bool:
    """One short phrase: no second sentence inside it ("Resume. Bring two copies" is not short)."""
    core = item.rstrip(" .")
    return len(item) <= MAX_SPOKEN_ITEM_CHARS and not re.search(r"[!?।:;]|\.\s+[A-Z]", core)


def _spoken_item(item: str, language: Language) -> str:
    item = item.rstrip(" ,;")
    if not _ABBREVIATION_END.search(item):  # keep the dot of "Co." or "Ltd.": it is part of the name
        item = item.rstrip(" .")
    match = _ROLE_AND_COMPANY.match(item)
    if match and _ROLE_WORD.search(match["role"]):
        role, company = match["role"].strip(), match["company"].strip()
        if language == "hi":
            return f"{company} में {role}"
        if language == "hinglish":
            return f"{company} mein {role}"
        return f"{role} at {company}"
    return item


def _series(items: list[str], language: Language) -> str:
    and_word = AND_WORD[language].lstrip(",") if len(items) == 2 else AND_WORD[language]  # "A and B"
    joined = ", ".join(items[:-1]) + f"{and_word} {items[-1]}"
    return joined if joined.endswith(".") else joined + ("।" if language == "hi" else ".")


def _replace_url(url: str, language: Language) -> str:
    # The URL pattern can swallow the sentence's closing punctuation ("...apply." ): give it back.
    trailing = re.search(r"[.,;:!?]+$", url)
    return LINK_PHRASE[language] + (trailing.group(0) if trailing else "")


def _is_decoration(ch: str) -> bool:
    """Emoji, pictographs and other symbols that voices would read by name ("check mark")."""
    if ch == "\ufe0f":  # emoji presentation selector
        return True
    return unicodedata.category(ch) == "So"


def _spoken_date(match: re.Match[str], language: Language) -> str:
    try:
        value = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return match.group(0)  # not a real date: leave it alone
    months = HI_MONTHS if language == "hi" else EN_MONTHS
    return f"{value.day} {months[value.month - 1]} {value.year}"


def _with_pause(line: str) -> str:
    if _ENDS_WITH_PAUSE.search(line):
        return line
    return line + ("।" if _mostly_devanagari(line) else ".")


def _mostly_devanagari(text: str) -> bool:
    devanagari = len(_DEVANAGARI.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return devanagari > latin


def _shorten(text: str, language: Language, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    head = text[:max_chars]
    ends = [m.end() for m in _SENTENCE_END.finditer(head + " ")]
    cut = ends[-1] if ends and ends[-1] >= max_chars // 2 else head.rfind(" ")
    head = head[:cut].rstrip(" ,;:") if cut > 0 else head
    if not _ENDS_WITH_PAUSE.search(head):
        head += "।" if _mostly_devanagari(head) else "."
    return f"{head} {REST_ON_SCREEN[language]}"
