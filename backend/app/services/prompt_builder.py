"""Builds the system prompt for each turn from app/prompts/system_prompt.md.

The prompt lives in a markdown file so it can be read and edited without touching Python.
`string.Template` ($placeholders) is used instead of str.format, so braces in the prompt text
never break formatting.

The language line is rebuilt every turn from the language decision (services/language.py): which
language to reply in, and why. Saying why matters: "the student just asked for Hindi" or "the
student has just switched to Hinglish" tells the model to switch firmly; "the message is too short
to tell" tells it to stay in the current one. The line sits in the prompt's last section, "This
message", because the instruction read last is the one a model follows most reliably.
"""

from datetime import date
from pathlib import Path
from string import Template

from app.services.language import Language, LanguageReason

PROMPT_FILE = Path(__file__).resolve().parent.parent / "prompts" / "system_prompt.md"

LANGUAGE_NAMES: dict[Language, str] = {
    "en": "English",
    "hi": "Hindi",
    "hinglish": "Hinglish",
}
# What "reply in X" means, in words a model follows reliably.
LANGUAGE_RULES: dict[Language, str] = {
    "en": "reply in English.",
    "hi": (
        "reply in Hindi using Devanagari script. Keep names, company names, ticket IDs, email addresses "
        "and common campus terms (CGPA, internship, batch, placement) in their usual English form."
    ),
    "hinglish": (
        "reply in Hinglish using Roman letters, not Devanagari: natural Hindi sentence structure mixed "
        "with the English words Indian students normally use (placement, eligibility, CGPA, "
        "registration, deadline), the way they type it."
    ),
}
# Kept for older callers and tests: the plain hint for each language.
LANGUAGE_HINTS: dict[Language, str] = {
    language: f"The student's latest message is in {LANGUAGE_NAMES[language]}, so {rule}"
    for language, rule in LANGUAGE_RULES.items()
}


def language_hint(language: Language, reason: LanguageReason = "words", previous: Language | None = None) -> str:
    name, rule = LANGUAGE_NAMES[language], LANGUAGE_RULES[language]
    if reason == "request":
        return f"The student just asked you to use {name}, so switch to it now, whatever language was used before: {rule}"
    if reason in ("words", "script") and previous is not None and previous != language:
        # Said explicitly because the whole history is in the old language, and models tend to
        # continue in the language of the conversation rather than of the latest message.
        return (
            f"The student has just switched from {LANGUAGE_NAMES[previous]} to {name}, so switch with "
            f"them now, even though earlier messages were in {LANGUAGE_NAMES[previous]}: {rule}"
        )
    if reason == "context":
        # Even when those few words are English ("ok thanks"): live testing showed the model would
        # otherwise switch to English after a Hindi conversation.
        return (
            f"The student's latest message is too short to show a language, so continue in {name}, the "
            f"language of this conversation, even if it is a few English words like \"ok\" or \"thanks\": {rule}"
        )
    if reason == "default":
        return f"The student's latest message does not show a language, so {rule}"
    return LANGUAGE_HINTS[language]


INPUT_HINTS = {
    "text": "The student typed their latest message.",
    "voice": (
        "The student's latest message came from speech recognition, so it may contain mistakes, "
        "especially in names, email addresses, ticket IDs and Hinglish words. If something important "
        "is unclear or looks wrong, ask them to repeat it or type it. Spoken emails may look like "
        "\"name dot surname at gmail dot com\": turn that into a normal address and read it back. "
        "This may be a live voice conversation, so answer in 1 to 3 short spoken sentences without "
        "lists or symbols, and ask at most one question at a time. To list opportunities, name them "
        "(role and company only) in one or two sentences."
    ),
}


def load_system_template(path: Path = PROMPT_FILE) -> Template:
    return Template(path.read_text(encoding="utf-8"))


def build_system_prompt(
    template: Template,
    *,
    today: date,
    language: Language,
    capabilities: str,
    input_mode: str = "text",
    language_reason: LanguageReason = "words",
    previous_language: Language | None = None,
) -> str:
    # substitute() (not safe_substitute) fails loudly if the template and code drift apart.
    return template.substitute(
        today=today.strftime("%d %B %Y"),
        language_hint=language_hint(language, language_reason, previous_language),
        input_hint=INPUT_HINTS[input_mode],
        capabilities=capabilities,
    )
