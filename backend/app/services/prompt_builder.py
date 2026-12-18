"""Builds the system prompt for each turn from app/prompts/system_prompt.md.

The prompt lives in a markdown file so it can be read and edited without touching Python.
`string.Template` ($placeholders) is used instead of str.format, so braces in the prompt text
never break formatting.
"""

from datetime import date
from pathlib import Path
from string import Template

from app.services.language import Language

PROMPT_FILE = Path(__file__).resolve().parent.parent / "prompts" / "system_prompt.md"

LANGUAGE_HINTS: dict[Language, str] = {
    "en": "The student's latest message is in English, so reply in English.",
    "hi": "The student's latest message is in Hindi (Devanagari script), so reply in Hindi using Devanagari script.",
    "hinglish": (
        "The student's latest message is in Hinglish (Hindi written in Roman letters), so reply in "
        "Hinglish using Roman letters, not Devanagari."
    ),
}


def load_system_template(path: Path = PROMPT_FILE) -> Template:
    return Template(path.read_text(encoding="utf-8"))


def build_system_prompt(template: Template, *, today: date, language: Language, capabilities: str) -> str:
    # substitute() (not safe_substitute) fails loudly if the template and code drift apart.
    return template.substitute(
        today=today.strftime("%d %B %Y"),
        language_hint=LANGUAGE_HINTS[language],
        capabilities=capabilities,
    )
