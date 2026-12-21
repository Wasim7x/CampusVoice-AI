"""Decide whether a student's reply to "Would you like me to create this support ticket?" is a yes.

This check is deterministic on purpose. The LLM decides when to *ask* for creation, but whether the
student actually agreed is checked here, in code, so a model that misreads "no" or skips the
question still cannot create a ticket.

Rules, kept strict because a false "yes" is worse than asking again:
- any refusal word (no, cancel, nahi, mat, नहीं...) means "no";
- "yes" needs at least one agreement word (yes, ok, haan, theek, create, bana...) and every other
  word must be harmless filler ("please", "the", "ticket", "hai", "do"...), so a reply such as
  "yes but change my email" is "unclear", not "yes";
- long messages are "unclear": a real confirmation is short.
"""

import re
from typing import Literal

Answer = Literal["yes", "no", "unclear"]

MAX_CONFIRMATION_WORDS = 12

# Latin words, or runs of Devanagari letters and signs (the danda "।" is excluded).
_TOKEN = re.compile(r"[a-z0-9']+|[\u0900-\u0963\u0966-\u097F]+")

_NO = {
    "no", "nope", "nah", "cancel", "cancelled", "stop", "don't", "dont", "not", "never", "nahi",
    "nahin", "nai", "nhi", "mat", "rehne", "rahne", "naa",
    "नहीं", "नही", "मत", "रद्द", "रहने", "ना",
}

_YES = {
    "yes", "yeah", "yea", "yep", "yup", "ya", "ok", "okay", "okk", "k", "sure", "confirm", "confirmed",
    "proceed", "correct", "alright", "absolutely", "definitely", "haan", "han", "haa", "ha", "haanji",
    "hanji", "ji", "jee", "theek", "thik", "sahi", "bilkul", "chalega", "create", "raise", "submit",
    "bana", "banao", "banado", "banaiye", "kardo", "krdo",
    "हाँ", "हां", "हा", "जी", "ठीक", "सही", "बिल्कुल", "बिलकुल", "चलेगा", "बना", "बनाओ", "बनादो", "बनाइए",
}

_FILLER = {
    "please", "pls", "plz", "go", "ahead", "it", "it's", "its", "the", "a", "my", "this", "that",
    "that's", "ticket", "do", "is", "are", "all", "details", "everything", "looks", "sounds", "good",
    "fine", "great", "perfect", "right", "now", "and", "thanks", "thank", "you", "sir", "ma'am",
    "kar", "karo", "kr", "de", "dijiye", "kijiye", "hai", "hain", "ho", "ye", "yeh", "sab", "toh",
    "to", "abhi", "mera", "meri", "wala", "wali", "mira", "i",  # "Yes Mira, I confirm" (voice)
    "है", "हैं", "कर", "करो", "दो", "दीजिए", "कीजिए", "टिकट", "सब", "ये", "यह", "अभी", "प्लीज़", "प्लीज",
    "धन्यवाद", "मेरा", "मेरी",
}


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall((text or "").lower().replace("\u2019", "'"))


# Words that turn "yes, ..." into a correction: "yes but it's spelled with two e's".
_CORRECTION = {
    "but", "actually", "wrong", "wait", "sorry", "spell", "spelled", "spelt", "spelling", "change",
    "instead", "galat", "lekin", "magar", "गलत", "ग़लत", "लेकिन", "मगर",
}


def classify_readback(text: str) -> Answer:
    """The answer to a read-back ("I heard Muhammad Wasim, is that right?").

    The same rules as a ticket confirmation, with one difference: a yes may go straight on to the
    next detail ("yes, and it's about my documents"), unless it brings a correction. A false yes
    costs little here: the full summary is still read back before anything is created.
    """
    answer = classify_confirmation(text)
    if answer != "unclear":
        return answer
    tokens = _tokens(text)
    if tokens and tokens[0] in _YES and not any(t in _CORRECTION for t in tokens):
        return "yes"
    return "unclear"


def classify_confirmation(text: str) -> Answer:
    tokens = _tokens(text)
    if not tokens:
        return "unclear"
    if any(t in _NO for t in tokens):
        return "no"
    if (len(tokens) <= MAX_CONFIRMATION_WORDS
            and any(t in _YES for t in tokens)
            and all(t in _YES or t in _FILLER for t in tokens)):
        return "yes"
    return "unclear"
