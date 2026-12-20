"""Stage 7: the spoken copy of a reply (services/speech_text.py) and its place in /api/chat."""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.speech_text import (
    ANSWER_ON_SCREEN,
    LINK_PHRASE,
    MAX_SPOKEN_CHARS,
    REST_ON_SCREEN,
    to_speech_text,
)
from fakes import ScriptedLLM
from test_chat_api import SESSION, make_settings


@pytest.mark.parametrize("reply", ["", "   ", "\n\n"])
def test_empty_reply_has_nothing_to_say(reply):
    assert to_speech_text(reply) == ""


def test_plain_sentence_is_unchanged():
    assert to_speech_text("I can help with placement questions.") == "I can help with placement questions."


def test_markdown_markers_are_not_read_and_list_items_get_a_pause():
    reply = "## Results\n**Demo Tech** offers:\n- AI Intern\n* Data Intern\n1. Apply early"
    assert to_speech_text(reply) == "Results. Demo Tech offers: AI Intern. Data Intern. Apply early."


def test_urls_are_replaced_and_sentence_punctuation_is_kept():
    reply = "Apply at https://demo.example.com/apply?id=17&ref=bot. Or see www.example.org/notice"
    assert to_speech_text(reply) == (
        "Apply at the link shown on screen. Or see the link shown on screen."
    )


def test_markdown_link_keeps_its_words_only():
    assert to_speech_text("See [the placement portal](https://x.example.com/a/b).") == "See the placement portal."


@pytest.mark.parametrize("language", ["en", "hi", "hinglish"])
def test_link_phrase_follows_the_reply_language(language):
    end = "।" if language == "hi" else "."  # the Hindi phrase makes the line mostly Devanagari
    assert to_speech_text("Link: https://example.com/x", language) == f"Link: {LINK_PHRASE[language]}{end}"


def test_code_and_json_are_never_spoken():
    reply = (
        'Here is what I found: {"company": "Demo Tech", "batch": 2027}\n'
        "```json\n{\"tool\": \"search_placement_records\", \"args\": {}}\n```\n"
        '{"raw": true}\n'
        "Demo Tech has one internship."
    )
    spoken = to_speech_text(reply)
    assert spoken == "Here is what I found: Demo Tech has one internship."
    assert "{" not in spoken and "tool" not in spoken


def test_reply_that_is_only_code_points_to_the_screen():
    assert to_speech_text("```\nprint('hi')\n```") == ANSWER_ON_SCREEN["en"]
    assert to_speech_text("```\nx\n```", "hi") == ANSWER_ON_SCREEN["hi"]


def test_tool_style_identifiers_and_inline_code_are_softened():
    spoken = to_speech_text("I used `search_placement_records` and get_ticket_status.")
    assert spoken == "I used search placement records and get ticket status."


@pytest.mark.parametrize("ticket_id", ["CC-7K4M2Q", "cc-7k4m2q"])
def test_ticket_ids_are_spelled_out(ticket_id):
    assert to_speech_text(f"Your ticket is {ticket_id}.") == "Your ticket is C C 7 K 4 M 2 Q."


def test_text_that_only_looks_like_a_ticket_id_is_left_alone():
    assert to_speech_text("Code CC-ABCDEFG and CCABCDEF.") == "Code CC-ABCDEFG and CCABCDEF."


def test_iso_dates_are_read_as_dates():
    assert to_speech_text("Deadline: 2026-12-31") == "Deadline: 31 December 2026."
    assert to_speech_text("अंतिम तिथि: 2027-01-05", "hi") == "अंतिम तिथि: 5 जनवरी 2027।"
    assert to_speech_text("Not a date: 2026-13-45.") == "Not a date: 2026-13-45."


def test_emoji_are_dropped_but_hindi_text_is_intact():
    reply = "आपका टिकट बन गया है ✅ 🎓"
    assert to_speech_text(reply, "hi") == "आपका टिकट बन गया है।"


def test_demo_label_is_read_as_words():
    assert to_speech_text("Demo Tech (DEMO DATA)") == "Demo Tech (demo data)."


def test_masked_email_is_read_sensibly():
    assert to_speech_text("Email on file: d***@example.com") == "Email on file: d… @example.com."


def test_table_becomes_readable_rows():
    reply = "| Company | Role |\n|---|---|\n| Demo Tech | AI Intern |"
    assert to_speech_text(reply) == "Company, Role. Demo Tech, AI Intern."


def test_hindi_and_hinglish_ticket_replies():
    hindi = "आपका टिकट CC-7K4M2Q बन गया है ✅\n- स्थिति: open\n- अंतिम तिथि: 2027-01-05"
    assert to_speech_text(hindi, "hi") == "आपका टिकट C C 7 K 4 M 2 Q बन गया है। स्थिति: open। अंतिम तिथि: 5 जनवरी 2027।"
    hinglish = "Aapka ticket **CC-7K4M2Q** ban gaya hai 🎉"
    assert to_speech_text(hinglish, "hinglish") == "Aapka ticket C C 7 K 4 M 2 Q ban gaya hai."


@pytest.mark.parametrize("language,sentence", [
    ("en", "Sentence number {} is about placements."),
    ("hi", "यह वाक्य संख्या {} है।"),
    ("hinglish", "Yeh sentence number {} hai."),
])
def test_long_reply_is_cut_at_a_sentence_and_points_to_the_screen(language, sentence):
    reply = " ".join(sentence.format(i) for i in range(80))
    spoken = to_speech_text(reply, language)
    assert spoken.endswith(REST_ON_SCREEN[language])
    head = spoken[: -len(REST_ON_SCREEN[language])].rstrip()
    assert len(head) <= MAX_SPOKEN_CHARS
    assert reply.startswith(head)  # cut cleanly, nothing invented or reordered
    assert head.endswith(("।", "."))


def test_long_reply_without_sentence_breaks_is_cut_at_a_word():
    reply = "word " * 400
    spoken = to_speech_text(reply.strip())
    assert spoken.endswith("word. " + REST_ON_SCREEN["en"])


# ---------- /api/chat ----------


def test_chat_response_carries_the_spoken_copy():
    app = create_app(make_settings())
    app.state.llm = ScriptedLLM("**Demo Tech** (DEMO DATA): apply at https://demo.example.com/apply by 2026-12-31.")
    with TestClient(app) as client:
        body = client.post("/api/chat", json={"session_id": SESSION, "message": "AI internships?"}).json()
    assert body["reply"].startswith("**Demo Tech**")  # what is shown keeps its formatting
    # The "(DEMO DATA)" tag is dropped by the agent (test_welcome_and_disclaimers.py), so it isn't read out.
    assert body["speech_text"] == (
        "Demo Tech: apply at the link shown on screen by 31 December 2026."
    )


def test_hindi_chat_reply_gets_a_hindi_spoken_copy():
    app = create_app(make_settings())
    app.state.llm = ScriptedLLM("जानकारी के लिए यह लिंक देखें: https://example.com/notice")
    with TestClient(app) as client:
        body = client.post("/api/chat", json={"session_id": SESSION, "message": "मुझे प्लेसमेंट की जानकारी चाहिए"}).json()
    assert body["language"] == "hi"
    assert body["speech_text"] == f"जानकारी के लिए यह लिंक देखें: {LINK_PHRASE['hi']}।"


def test_mock_mode_reply_is_speakable():
    app = create_app(make_settings(llm_provider="mock"))
    with TestClient(app) as client:
        body = client.post("/api/chat", json={"session_id": SESSION, "message": "Hello"}).json()
    assert body["source"] == "mock"
    assert body["speech_text"]
    assert "*" not in body["speech_text"] and "http" not in body["speech_text"]
