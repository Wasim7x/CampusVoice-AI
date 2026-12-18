"""Detect whether a message is English, Hindi (Devanagari) or Hinglish (Hindi in Roman script).

Plain rules, no LLM call, so it is free, instant and unit-testable. The result is used to:
- give the LLM an explicit reply-language hint each turn (smaller models drift into English otherwise)
- choose the text-to-speech voice (Stage 7)

It is a heuristic: a short Hinglish message with no common Hindi words ("ok thanks") reads as
English, which is a harmless outcome.
"""

import re
from typing import Literal

Language = Literal["en", "hi", "hinglish"]

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_LATIN_WORD = re.compile(r"[a-z]+")

# Common Hindi words written in Roman script. Words that are also common English words
# ("main", "do", "to", "me", "hi", "the", "so") are deliberately left out to avoid false positives.
_HINGLISH_WORDS = frozenset(
    """
    hai hain hoon hu tha thi kya kyu kyun kaise kaisa kaisi kaun kaunsa kaunse kaunsi kab kahan
    kidhar mujhe mera meri mere mujhko humko hamara hamari tumhara tera teri aap aapka aapki apna apni
    ke ki ka ko se par pe liye mein nahi nahin na haan ha ji aur bhi toh hoga hogi hoge raha rahi rahe
    kar karo karna karke kardo kar do karwana chahiye chahta chahti batao bataiye bata sakta sakti sakte
    kitna kitni kitne kuch koi sab sabhi yeh ye woh wo yahan wahan abhi jaldi thik theek accha acha achha
    dena dedo dijiye lena milega milegi wala wali wale kaam pata samajh madad zaroor zarur shukriya
    dhanyavad namaste matlab lekin agar phir fir bhai yaar kripya
    """.split()
)


def detect_language(text: str) -> Language:
    if not text:
        return "en"

    devanagari = len(_DEVANAGARI.findall(text))
    latin_letters = sum(1 for ch in text if "a" <= ch.lower() <= "z")
    if devanagari and devanagari >= 0.3 * (devanagari + latin_letters):
        return "hi"

    words = _LATIN_WORD.findall(text.lower())
    if not words:
        return "en"
    hits = sum(1 for w in words if w in _HINGLISH_WORDS)
    if hits >= 2 or (hits == 1 and len(words) <= 4):
        return "hinglish"
    return "en"
