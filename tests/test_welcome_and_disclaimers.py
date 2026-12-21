"""Mira speaks only after "Start conversation", and normal answers carry no demo-data disclaimers.

1. The welcome screen is silent: the intro is played only by the Start conversation button (the
   browser checks in tests/browser/e2e_mira.mjs run it in a real browser; here we guard the wiring).
2. Demo-data notes are not part of normal answers: the prompt no longer asks for them, and the agent
   drops a "(DEMO DATA)"-style tag that still slips through. Honesty is kept: the model still gets
   every record's verification status, is told to answer truthfully when asked, and the page still
   shows each record's source and its Demo data badge.
"""

import json
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.llm.base import LLMResponse, ToolCall
from app.services.prompt_builder import load_system_template
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = ROOT / "backend" / "app" / "prompts"
SESSION = "welcome-disclaimer-session"


def call(name, **args):
    return LLMResponse(content=None, finish_reason="tool_calls",
                       tool_calls=[ToolCall(id=f"call_{name}", name=name, arguments=json.dumps(args))])


@pytest.fixture
def app():
    application = create_app(make_settings())
    application.state.placements.today = lambda: date(2026, 12, 20)
    return application


def say(client, message):
    response = client.post("/api/chat", json={"session_id": SESSION, "message": message})
    assert response.status_code == 200, response.text
    return response.json()


# ---------- 1. the intro plays only after Start conversation ----------

def test_the_intro_is_played_only_when_a_conversation_is_started():
    app_js = (ROOT / "frontend" / "js" / "app.js").read_text(encoding="utf-8")
    uses = [line.strip() for line in app_js.splitlines() if "WELCOME_TEXT" in line and "const WELCOME_TEXT" not in line]
    assert uses == [
        # The first bubble of the chat log: shown, with a speaker button that plays only when pressed.
        'renderMessage({ role: "assistant", text: WELCOME_TEXT, speech: WELCOME_TEXT, lang: "en", welcome: true, ts: Date.now() });',
        # The spoken intro: one place, startVoiceSession.
        "startVoiceMode({ greeting: state.welcome.heard || !ttsSupported ? null : WELCOME_TEXT });",
    ]
    # startVoiceSession is called by Start conversation and by the circle only, never on page load.
    calls = [line.strip() for line in app_js.splitlines() if "startVoiceSession()" in line and "function" not in line]
    assert calls == [
        "startVoiceSession();",  # startFromWelcome
        "startVoiceSession(); // the intro plays if this session hasn't had it yet (e.g. after End)",  # onOrbClick
    ]
    assert re.findall(r"startFromWelcome\(", app_js) == ["startFromWelcome("]  # its definition
    assert 'els.startVoice.addEventListener("click", startFromWelcome);' in app_js


def test_the_intro_flag_is_per_session_set_when_it_plays_and_reset_by_end():
    app_js = (ROOT / "frontend" / "js" / "app.js").read_text(encoding="utf-8")
    # The old version kept "heard" in sessionStorage, so a tab that once heard the intro (on page
    # load) never heard it again after Start conversation. It now lives in memory only.
    assert "cc.welcomeHeard" not in app_js
    # It is set when the intro really starts (after the microphone is ready), not on the click.
    assert "onGreeting: markWelcomeHeard," in app_js
    assert app_js.count("markWelcomeHeard") == 2  # the function and the onGreeting hook
    assert "state.welcome.heard = false; // the next start plays the intro again" in app_js


def test_the_page_and_its_scripts_are_never_served_stale(app):
    """A cached copy of the old app.js kept playing the intro on page load after the fix."""
    with TestClient(app) as client:
        for path in ["/", "/static/js/app.js", "/static/js/conversation.js", "/static/css/style.css"]:
            response = client.get(path)
            assert response.status_code == 200, path
            assert response.headers["cache-control"] == "no-cache", path
        etag = client.get("/static/js/app.js").headers["etag"]
        again = client.get("/static/js/app.js", headers={"If-None-Match": etag})
        assert again.status_code == 304  # re-checking an unchanged file is cheap
        assert client.get("/api/health").headers.get("cache-control") != "no-cache"  # API untouched


def test_the_page_links_versioned_files_so_old_cached_copies_are_never_run(app):
    """no-cache only reaches copies fetched after it: a browser still held the old app.js (cached
    without it) and kept running it on F5. The page now asks for /static/v-<version>/..., a URL the
    old copies were never stored under; the scripts' relative imports inherit the folder."""
    with TestClient(app) as client:
        page = client.get("/")
        assert page.headers["cache-control"] == "no-cache"
        links = re.findall(r'"(/static/[^"]+)"', page.text)
        assert links and all(re.fullmatch(r"/static/v-[0-9a-f]{12}/\S+", link) for link in links), links
        version = links[0].split("/")[2]
        assert client.get("/").text.count(version) == len(links)  # stable while nothing changes

        app_js = client.get(f"/static/{version}/js/app.js")
        assert app_js.status_code == 200
        assert "javascript" in app_js.headers["content-type"]
        assert app_js.headers["cache-control"] == "no-cache"
        assert app_js.content == client.get("/static/js/app.js").content  # plain URLs still work
        assert client.get(f"/static/{version}/js/mic-monitor.js").status_code == 200
        assert client.get("/static/v-1234/js/app.js").status_code == 404  # only a real version folder


def test_the_version_changes_when_a_frontend_file_changes(tmp_path):
    from app.main import frontend_version

    (tmp_path / "js").mkdir()
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    (tmp_path / "js" / "app.js").write_text("console.log(1);", encoding="utf-8")
    before = frontend_version(tmp_path)
    assert re.fullmatch(r"[0-9a-f]{12}", before)
    assert frontend_version(tmp_path) == before
    (tmp_path / "js" / "app.js").write_text("console.log(2);", encoding="utf-8")
    assert frontend_version(tmp_path) != before


def test_the_welcome_button_says_start_conversation():
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert '<span id="start-voice-label">Start conversation</span>' in html


# ---------- 2. what the model is told ----------

def test_the_model_is_told_not_to_add_demo_notes_but_to_answer_honestly_when_asked():
    system = load_system_template().template
    assert ('Records with "verified": false are DEMO DATA: mention it only if asked whether one is official, '
            "verified or real, and then say honestly it is sample data.") in system
    assert "say briefly that they are sample data" not in system


def test_the_knowledge_rules_drop_the_demo_note_but_keep_the_honesty_rules(app):
    rules = app.state.tool_registry.capability_text()
    # Asked "is it verified?", the model looks the record up: history keeps only names, and found live,
    # without a fresh record it hedged ("I can't confirm") instead of saying it is demo data.
    assert "deadlines or whether one is verified, call search_placement_records or get_company_details" in rules
    assert "Never call a demo record verified, official or confirmed." in rules
    assert "verified_records_in_dataset is 0, say none are available right now" in rules
    assert "Say once, briefly, when records are DEMO DATA" not in rules


def test_emails_are_described_only_as_the_ticket_tool_reports_them(app):
    rules = app.state.tool_registry.capability_text()
    # A live run (2026-12-21) said "You'll receive an email shortly with the details" when nothing
    # sent one. Since pass 6 (Stage 3) emails are sent, but only Gmail's answer says whether one went
    # out: create_support_ticket returns that as email_note, and Mira repeats only that.
    assert (
        "give it exactly as returned, with no demo note, and say what its email_note says (nothing else "
        "about emails); never promise a reply" in rules
    )
    assert "nobody is notified" not in rules
    assert "say it is a demo ticket in this app" not in rules


def test_the_model_still_receives_each_records_verification_status(app):
    llm = ScriptedLLM(call("search_placement_records", job_type="internship"), "Here are the internships.")
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "Which internships are there?")
    result = next(json.loads(m.content) for m in llm.calls[1]["messages"] if m.role == "tool")["data"]
    assert "DEMO DATA" in result["dataset_notice"]
    assert result["records"] and all(r["verified"] is False for r in result["records"])
    assert all(r["verification_label"].startswith("DEMO DATA") for r in result["records"])


# ---------- 3. what the student sees and hears ----------

LIST_WITH_TAGS = """I found 2 internships for the 2027 batch (DEMO DATA):

1. Data Analyst Intern – Demo Analytics Co. *(demo record, not an official notice)*
2. Computer Vision Intern – Demo Vision AI

Which one would you like to hear more about?"""


def test_demo_tags_are_removed_from_the_reply_the_spoken_copy_and_the_history(app):
    app.state.llm = ScriptedLLM(call("search_placement_records", job_type="internship"), LIST_WITH_TAGS)
    with TestClient(app) as client:
        body = say(client, "Which internships are there for 2027?")
    assert body["reply"] == (
        "I found 2 internships for the 2027 batch:\n\n"
        "1. Data Analyst Intern – Demo Analytics Co.\n"
        "2. Computer Vision Intern – Demo Vision AI\n\n"
        "Which one would you like to hear more about?"
    )
    assert "demo data" not in body["speech_text"].lower() and "official" not in body["speech_text"].lower()
    assert body["speech_text"] == (
        "I found 2 internships for the 2027 batch: Data Analyst Intern at Demo Analytics Co. and Computer "
        "Vision Intern at Demo Vision AI. Which one would you like to hear more about?"
    )
    saved = app.state.sessions.get_or_create(SESSION).history[-1]
    assert saved.role == "assistant" and "DEMO DATA" not in saved.content  # not imitated in later turns


def test_the_sources_block_still_shows_each_records_demo_status(app):
    app.state.llm = ScriptedLLM(call("search_placement_records", job_type="internship"), LIST_WITH_TAGS)
    with TestClient(app) as client:
        body = say(client, "Which internships are there for 2027?")
    records = body["events"][0]["data"]["records"]  # the page builds Sources from these
    assert records and all(r["verified"] is False and r["source"].startswith("DEMO DATA") for r in records)


@pytest.mark.parametrize("reply", [
    "No, it isn't official: these are demo records, not official college notices or verified data.",
    "AI/ML Intern (Demo Company) needs a minimum CGPA of 7.0.",  # a name in brackets is not a tag
    "The stipend (demo data, figure not real) isn't a real figure.",  # mixed content is left alone
])
def test_honest_answers_and_names_are_never_changed(app, reply):
    app.state.llm = ScriptedLLM(reply)
    with TestClient(app) as client:
        body = say(client, "Is the Demo Company internship official?")
    assert body["reply"] == reply
