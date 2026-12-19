"""Detect the language of a student's message: English, Hindi (Devanagari) or Hinglish.

"Hinglish" here means Hindi written in Roman letters, usually mixed with English words
("Mujhe placement registration ka process samjhao"). It is what most students type.

How a message is judged (no LLM call, so it is free, instant and unit-testable), in this order:

1. An explicit request wins: "Hindi mein samjhao", "reply in English", "हिंदी में बताइए".
   The student is telling us the reply language directly, even if they wrote in another one.
2. Script: if a real share of the letters are Devanagari, the message is Hindi, unless its words
   are English grammar words spelled in Devanagari ("टेल मी मोर अबाउट द फर्स्ट"). That is what the
   browser's Hindi speech recognizer writes when the student switches to English mid-conversation,
   so without this check a spoken English question after a Hindi answer would stay in Hindi.
3. Roman-script evidence, scored from several independent signals rather than one word list:
     - Hindi function words (hai, ka, ke liye, mujhe, kya, nahi...): the grammar words every
       Hindi sentence needs, weighted more than content words;
     - Hindi word shapes: verb endings such as -iye / -enge / -ega / -ao (bataiye, karenge,
       milega, samjhao) and letter pairs that are rare in English (bh, jh, chh, aa);
     - sentence structure: Hindi puts the verb at the END (subject-object-verb), so a clause that
       ends in hai / chahiye / karo / batao is strong evidence; so are postposition pairs such
       as "ke liye" and "ke baare";
     - English evidence: English function words (the, is, what, can, you, for...).
   Words that are common in BOTH languages ("main", "do", "to", "me", "hi", "par") count for neither.
   Names, numbers, emails and ticket IDs are ignored.
4. Too little evidence (e.g. "ok", "2027", "Demo Company", "thanks"): keep the language the
   conversation was already in, because a short reply says nothing about a language change.
   With no conversation yet, English.

Every message is judged again, so a student who switches language is followed immediately: the
previous language is only a fallback for messages that give no evidence, never an override.

Limits (documented in docs/KNOWN_LIMITATIONS.md): this is a heuristic. Very short code-mixed
messages can go either way; the reply is still useful in either language, and the student can
always say "reply in Hindi" or "English please".
"""

import re
from dataclasses import dataclass
from typing import Literal

Language = Literal["en", "hi", "hinglish"]
# Why the language was chosen; shown to the model so it knows how firmly to switch.
LanguageReason = Literal["request", "script", "words", "context", "default"]


@dataclass(frozen=True)
class LanguageDecision:
    language: Language
    reason: LanguageReason
    hindi_score: int = 0
    english_score: int = 0


_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_WORD = re.compile(r"[a-z]+(?:'[a-z]+)?|[\u0900-\u097F]+")
# Language-neutral tokens removed before scoring: links, emails, ticket IDs, numbers.
_NEUTRAL = re.compile(
    r"https?://\S+|www\.\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\b[Cc]{2}[-\s]?[A-Za-z0-9]{6}\b|\d+(?:[.,:/-]\d+)*"
)
_CLAUSE_SPLIT = re.compile(r"[.!?।,;:\n]+")

# Hindi grammar words in Roman script (weight 2). Words that are also everyday English words are
# deliberately left out ("main", "do", "to", "me", "hi", "the", "so", "par", "us", "is" as Hindi).
_HINDI_FUNCTION = frozenset(
    """
    hai hain hoon hun hu tha thi hoga hogi hoge hota hoti hote raha rahi rahe
    kya kyu kyun kyon kaise kaisa kaisi kaun kaunsa kaunse kaunsi kab kahan kidhar kitna kitni kitne
    mujhe mujhko mera meri mere hum humko humein hamein hamara hamari aap aapka aapki aapko apna apni apne
    tum tumhe tumhara tera teri tujhe unka unki unko inka inki isko usko
    ke ki ka ko se mein mai liye nahi nahin nhi na haan ji aur bhi toh lekin agar phir fir
    yeh ye woh wo yahan wahan abhi jab tab
    chahiye chahta chahti sakta sakti sakte karna karo karke kijiye karein kariye karwana
    batao bataiye bataye bata samjhao samjhaiye samjha dijiye dena dedo lena milega milegi milenge
    wala wali wale kuch koi sab sabhi bahut zyada kam thoda
    accha acha achha theek thik matlab zaroor zarur zaroori shukriya dhanyavad namaste kripya
    bhai yaar baare baat jaankari jankari pata madad kaam tak pehle baad saath
    """.split()
)
# Weaker Hindi words (weight 1): Hindi, but short or occasionally seen in English text.
_HINDI_WEAK = frozenset("pe kar kal aaj ab bas sirf naya nayi purana ek dono".split())

# English grammar words (weight 1).
_ENGLISH_FUNCTION = frozenset(
    """
    the is are was were am be been being what which who whom whose how when where why
    can could would should will shall may might must does did done have has had having
    i you your yours my mine our we they them their it its this that these those there here
    for of on at with about from by into than then and or but if not an
    any some all more most other another each every tell know need want get show find give
    """.split()
)
# No evidence either way, so never scored:
#  - words that are ordinary words in BOTH languages: "main" (I / main), "do" (give / do),
#    "to" (so / to), "me" (in / me), "in" (these / in), "par", "us", "so", "hi";
#  - replies used by everyone whatever language they speak: yes, no, ok, please, thanks, sorry...
#    (so "yes please" in a Hindi conversation keeps the conversation in Hindi);
#  - campus words students use in every language: placement, eligibility, criteria, process...
_NO_EVIDENCE = frozenset(
    """
    main do to me in par us so hi a
    yes no ok okay okk please pls plz thanks thank thankyou sorry sure hello hey hii bye welcome
    placement placements eligibility eligible criteria process registration register ticket status
    company companies internship internships job jobs batch cgpa deadline documents resume apply
    required requirements available interview offer package stipend salary role skills
    """.split()
)

# Hindi verbs and copulas that end a clause (Hindi is subject-object-verb).
_HINDI_CLAUSE_END = frozenset(
    """
    hai hain hoon hun hu tha thi hoga hogi hota hoti hote chahiye karo karna batao bataiye
    samjhao samjhaiye dijiye kijiye karein kariye raha rahi rahe sakta sakti sakte milega milegi
    milenge hoga dedo dena kya
    """.split()
)
# ---------- Devanagari: Hindi, or English written by a Hindi speech recognizer ----------
# Hindi grammar words in Devanagari (weight 2).
_HINDI_DEVANAGARI = frozenset(
    """
    है हैं हूँ हूं था थी थे हो होगा होगी के की का को में मे से पर ने मुझे मुझको मेरा मेरी मेरे हम हमें
    हमारा आप आपका आपकी आपको आपके तुम क्या क्यों कैसे कैसा कौन कौनसा कौनसी कब कहाँ कहां कितना कितनी
    नहीं ना हाँ हां और भी तो लेकिन अगर फिर यह ये वह वो लिए बारे चाहिए चाहता चाहती सकता सकती सकते
    करना करो कीजिए करें बताओ बताइए बताइये बताएं समझाओ समझाइए दीजिए वाला वाली वाले कुछ कोई सब बहुत
    अभी जब इसकी इसका इसके उसकी उसका उसके इस उस अपना अपनी अपने
    """.split()
)
# English grammar words as a Hindi recognizer spells them (weight 1). Words that are also everyday
# Hindi are left out: आई (came), दे (give), हू (हूँ written without its dot).
_ENGLISH_DEVANAGARI = frozenset(
    """
    द इज इज़ आर वॉज़ वाज़ व्हाट वॉट व्हिच हाउ व्हेन वेन व्हेयर वेयर व्हाई कैन कुड वुड शुड विल डू डज़ डज
    डिड हैव हैज़ हैज यू योर माय वी इट दिस दैट देयर फॉर ऑफ ऑन एट विद अबाउट फ्रॉम बाय एंड ऑर बट इफ नॉट
    एनी सम टेल मी शो गिव नीड वांट फाइंड मोर ओनली ऑल दीज़ दोज़
    """.split()
)


def _english_in_devanagari(text: str) -> tuple[int, int] | None:
    """(hindi_score, english_score) when a Devanagari message reads as English, else None."""
    words = _WORD.findall(re.sub(r"[।॥]", " ", text.lower()))  # the danda is inside the Devanagari block
    hindi = 2 * sum(1 for w in words if w in _HINDI_DEVANAGARI)
    english = sum(1 for w in words if w in _ENGLISH_DEVANAGARI)
    if (english >= 2 and hindi == 0) or (english >= 3 and english >= 2 * hindi):
        return hindi, english
    return None


_POSTPOSITION_PAIRS = (
    ("ke", "liye"), ("ke", "baare"), ("ke", "saath"), ("ke", "baad"), ("se", "pehle"), ("ki", "tarah"),
)
# Verb endings typical of Roman Hindi; checked on words that are not known English words.
_HINDI_SUFFIX = re.compile(r"(?:iye|iyega|ayega|ayegi|aunga|aungi|enge|unga|ungi|oge|ogi|ega|egi|ao|wala|wali|wale)$")
_ENGLISH_SUFFIX_EXCEPTIONS = frozenset("challenge revenge avenge scavenge omega vega ciao tao lao".split())
_RARE_IN_ENGLISH = re.compile(r"bh|jh|chh|aa|kh(?!aki)|dh(?!ere)")

# ---------- explicit language requests ----------
_REQUEST_VERBS = (
    r"(?:reply|respond|answer|speak|talk|explain|tell|say|continue|switch|chat|converse|write\s+back|"
    r"baat|bolo|boliye|bolna|batao|bataiye|bataye|bata|samjhao|samjhaiye|samjha|jawab|likho|"
    r"बताओ|बताइए|बताइये|बताएं|समझाओ|समझाइए|बोलो|बोलिए|बात|जवाब)"
)
_LANG_NAMES: dict[Language, str] = {
    "hi": r"(?:hindi|हिंदी|हिन्दी)",
    "en": r"(?:english|angrezi|angreji|इंग्लिश|अंग्रेज़ी|अंग्रेजी)",
    "hinglish": r"(?:hinglish|हिंग्लिश)",
}
_GAP = r"(?:\s+\S+){0,4}?\s+"


def _request_patterns(name: str) -> list[re.Pattern[str]]:
    return [
        # "reply in Hindi", "can you explain this in English", "switch to Hindi"
        re.compile(rf"{_REQUEST_VERBS}{_GAP}(?:in|into|to)\s+{name}\b", re.IGNORECASE),
        # "Hindi mein samjhao", "English me batao", "हिंदी में बताइए"
        re.compile(rf"{name}\s+(?:mein|me|mai|mei|main|में){_GAP}{_REQUEST_VERBS}", re.IGNORECASE),
        # "in English please", "Hindi please", "only Hindi", "Hindi only"
        re.compile(rf"(?:^|\b)(?:in\s+)?{name}\s+(?:please|pls|plz|only)\b", re.IGNORECASE),
        re.compile(rf"\bonly\s+(?:in\s+)?{name}\b", re.IGNORECASE),
        # a message that is just the language name: "Hindi" / "हिंदी में"
        re.compile(rf"^\W*(?:in\s+)?{name}(?:\s+(?:mein|me|में))?\W*$", re.IGNORECASE),
    ]


_REQUESTS: dict[Language, list[re.Pattern[str]]] = {lang: _request_patterns(name) for lang, name in _LANG_NAMES.items()}


def requested_language(text: str) -> Language | None:
    """The reply language the student explicitly asked for, if any ("Hindi mein samjhao" -> "hi")."""
    found = [lang for lang, patterns in _REQUESTS.items() if any(p.search(text) for p in patterns)]
    if len(found) <= 1:
        return found[0] if found else None
    # Two languages named ("Hindi mein nahi, English mein batao"): the one named last is the request.
    last = {lang: max(m.start() for m in re.finditer(_LANG_NAMES[lang], text, re.IGNORECASE)) for lang in found}
    return max(found, key=last.__getitem__)


# ---------- scoring ----------

def _score(text: str) -> tuple[int, int, int]:
    """Return (hindi_score, english_score, word_count) for Roman-script text."""
    cleaned = _NEUTRAL.sub(" ", text.lower())
    clauses = [c for c in _CLAUSE_SPLIT.split(cleaned) if c.strip()]
    hindi = english = word_count = 0
    for clause in clauses:
        words = _WORD.findall(clause)
        word_count += len(words)
        for word in words:
            if word in _NO_EVIDENCE:
                continue
            if word in _HINDI_FUNCTION:
                hindi += 2
            elif word in _HINDI_WEAK:
                hindi += 1
            elif word in _ENGLISH_FUNCTION:
                english += 1
            elif len(word) >= 4 and word not in _ENGLISH_SUFFIX_EXCEPTIONS and (
                _HINDI_SUFFIX.search(word) or _RARE_IN_ENGLISH.search(word)
            ):
                hindi += 1
        if words and words[-1] in _HINDI_CLAUSE_END:
            hindi += 2  # the verb comes last in a Hindi clause
        for first, second in zip(words, words[1:]):
            if (first, second) in _POSTPOSITION_PAIRS:
                hindi += 2
    return hindi, english, word_count


def analyze_language(text: str, previous: Language | None = None) -> LanguageDecision:
    """Decide the reply language for `text`; `previous` is the conversation's language so far."""
    fallback: LanguageDecision = (
        LanguageDecision(previous, "context") if previous else LanguageDecision("en", "default")
    )
    if not text or not text.strip():
        return fallback

    requested = requested_language(text)
    if requested:
        return LanguageDecision(requested, "request")

    neutral_free = _NEUTRAL.sub(" ", text)
    devanagari = len(_DEVANAGARI.findall(neutral_free))
    latin = sum(1 for ch in neutral_free if "a" <= ch.lower() <= "z")
    if devanagari and devanagari >= 0.3 * (devanagari + latin):
        english_spoken = _english_in_devanagari(neutral_free)
        if english_spoken is not None:
            return LanguageDecision("en", "words", *english_spoken)
        return LanguageDecision("hi", "script")

    hindi, english, word_count = _score(text)
    decision: LanguageDecision | None = None
    if hindi >= 3 and hindi >= 0.75 * english:
        decision = LanguageDecision("hinglish", "words", hindi, english)
    elif english >= 1 and english >= hindi:
        decision = LanguageDecision("en", "words", hindi, english)
    elif hindi >= 2:
        decision = LanguageDecision("hinglish", "words", hindi, english)

    # A very short message with little evidence ("ok", "nahi", "2027", "yes please", "Demo Company"),
    # or a single grammar word ("Yes, create the ticket"), says nothing about a language change, so
    # the conversation's language is kept.
    weak = (word_count <= 2 and max(hindi, english) < 4) or max(hindi, english) <= 1
    if decision is None or (weak and previous):
        return LanguageDecision(fallback.language, fallback.reason, hindi, english)
    return decision


def detect_language(text: str, previous: Language | None = None) -> Language:
    """The reply language for `text` (see analyze_language for the reasoning)."""
    return analyze_language(text, previous).language
