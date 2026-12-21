# Testing CampusConnect

This document explains how CampusConnect is tested. It covers:
- the test cases and their actual results;
- the manual testing steps;
- real-person testing and tester feedback (still pending);
- what has **not** been tested yet.

Known gaps are listed in [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

Results below are from **19 December 2026**, Windows 11, Python 3.14, Node 24, Chrome (headless).
The first version was tested in Stages 1–10. The voice-first **Mira** enhancement was tested on the
same day; its results are marked "Mira" below.

## Summary

| Layer | What it covers | Result |
|---|---|---|
| Automated tests (`pytest`) | Services, API, agent loop, tools, confirmation guard, language detection, speech text, conversational tickets, the ticket form and read-backs, Gmail notifications (against a fake Google), edge cases, and the JavaScript unit tests | **735 passed**, 28 skipped (27 live-LLM scenarios, which run only on request, and 1 file-permission check that runs only on Linux and macOS) |
| JavaScript unit tests (`node --test "tests/js/*.test.mjs"`, also run by `pytest`) | Mira's voice loop (turn-taking, interruption, pauses, errors, unsure turns, holding while the ticket form is open), the voice-interruption detector, recognition language, voice choice, end-of-turn timing, the recognizer session (late words, restarts), the ticket form's checks, the ticket card's email lines | **74 passed** (6 files: 33 + 8 + 7 + 15 + 8 + 3) |
| Data validation (`scripts/validate_data.py`) | Placement records and FAQs are well formed and labelled | OK: 8 demo records, 10 FAQs, 0 marked verified |
| Browser checks, first version (Chrome via Playwright) | The real page against the real backend, with simulated LLM and speech | 13 runs, **all applicable checks passed** (table below) |
| Browser checks, Mira (`tests/browser/e2e_mira.mjs`, committed, optional) | Welcome, voice loop, mode switching, interruption, errors, languages, accessibility, layouts, the ticket form; simulated speech and microphone | **203/203 passed** (15 scenarios, [table below](#mira-browser-checks)) |
| Live LLM scenarios | The real model's behaviour (wording, refusing to invent, tool choice, following the language) | Groq free plan, 19 Dec 2026: `openai/gpt-oss-120b` **20/20**, `qwen/qwen3.8-27b` 13/20 ([details](#live-llm-runs-stage-10)). Mira: 3 scenarios on gpt-oss-120b. One found a language bug, fixed, and passed on re-run ([details](#live-llm-runs-mira)). Conversation quality: 1 five-turn scenario passed, and the persona and voice-ticket scenarios passed again on the new prompt ([details](#live-runs-conversation-quality)). Voice conversation: the spoken list and follow-up passed; the conversational ticket found 3 bugs (fixed) but **did not finish live** before the day's quota ran out ([details](#live-runs-voice-conversation)). Conversation flow, 21 Dec: baseline, then after the fixes. The ticket with the name in one go **passed end to end**; with the name in two turns, the name was joined live, and the run stopped on the daily limit. The last three fixes are not yet re-run live ([details](#conversation-flow-end-of-turn-and-natural-replies)) |
| Synthetic audio | 5 English clips (Windows voice) through Groq Whisper | All 5 word for word ([details](#voice-conversation-pass)); no Hindi voice, Chrome's engine untestable under automation |
| Real microphone and speakers | Recognition accuracy, voice quality, echo and interruption in a real room | **Not run yet**: needs a person |
| Real-person test | Another student completes the tester tasks and gives feedback | **Pending**: guide and feedback form are ready ([below](#real-person-testing-stage-10)) |

## How to run the tests

```powershell
# All automated tests (about 15 seconds; no API key, no network, never touches data/campusconnect.db).
# Includes the JavaScript unit tests when Node 18+ is installed (skipped otherwise).
.venv\Scripts\python -m pytest

# Only the JavaScript unit tests (Node 21+ expands the quoted pattern; pytest runs them on Node 18+)
node --test "tests/js/*.test.mjs"

# Only the Stage 9 edge cases
.venv\Scripts\python -m pytest tests/test_stage9_edge_cases.py -v

# Check the knowledge files
.venv\Scripts\python scripts/validate_data.py

# Optional: live conversations with the real model in .env (about 103 API calls, more than one day's
# free quota; it paces itself for free-tier limits and takes over 15 minutes). Add -k mira for only
# the 3 Mira scenarios (~12 calls), -k quality for the conversation-quality scenario (~9 calls), or
# -k "voice and not mira" for the voice-conversation scenarios (~22 calls), or -k source for the
# demo-data notes scenario (~6 calls). In a cp1252 console set PYTHONIOENCODING=utf-8 first.
# Prints every conversation so a person can read the replies.
$env:RUN_LIVE_LLM = "1"; .venv\Scripts\python -m pytest tests/test_live_llm.py -s; Remove-Item Env:RUN_LIVE_LLM

# Optional: Mira browser checks (needs Chrome or Edge, and a mock-mode server on port 8765;
# setup is at the top of the file)
node tests/browser/e2e_mira.mjs http://127.0.0.1:8765
```

### How the automated tests work

- **A scripted fake LLM** (`tests/fakes.py`) plays the model. Each test lists what the "model"
  returns, step by step: plain replies, tool calls, or errors. Everything else is real: the API,
  the agent loop, the tool registry with Pydantic validation, the confirmation guard, the ticket
  service and an in-memory SQLite database.
- Several tests script a **misbehaving model** (creating a ticket without asking, ignoring a "no",
  inventing a ticket ID, calling tools that don't exist) to show that the *code* stops it, not
  just the prompt.
- Provider failures (401, 429, 5xx, timeouts, network errors) are simulated with a mock HTTP
  transport, so error handling is tested without calling Groq or Gemini.
- **The voice loop is tested without a browser.** `frontend/js/conversation.js` takes speech
  recognition, speech synthesis, the microphone monitor and the chat request as functions, so the
  JavaScript tests pass in fakes. For example: a recognizer that "hears" a given sentence, a voice
  that never finishes until interrupted, or a chat request that fails. To check that these tests
  can fail, three deliberate bugs were put into `conversation.js` one at a time (not counting a
  send failure, ignoring the background tab, sending a button press as spoken). Each made its own
  test fail.

### Test files

| File | Tests | Focus |
|---|---:|---|
| `test_tickets.py` | 59 | Ticket validation, lookup, ID format, duplicates, database errors, persistence, privacy |
| `test_gmail_notifications.py` | 48 | Pass 6, Stage 3: the two emails (fields, full description, HTML escaped), sent only after the ticket is saved, the brief's 7 email scenarios, duplicates never resent, token renewal, the Google sign-in (PKCE, single-use `state`, refusals), localhost-only setup pages, saved settings over `.env`, no secrets in responses or logs (1 test skipped on Windows: owner-only file mode) |
| `test_ticket_form.py` | 69 | Pass 6, Stage 2: Mira offers the form or answering here (details given with the request are kept, and the model can't skip the question by passing `method: "conversation"` itself); the two live conversations of 21 December replayed (a ticket request offers the choice; a form request opens the form); saying "form" (or the model choosing it) opens the form filled in with saved details; the form posts to `POST /api/tickets?session_id=…` (channel `form`, the conversation's draft finished, Mira told the new ID, which then counts as verified); form and conversation tickets have the same structure; field-by-field 422s that keep the draft; duplicates; 409 while Mira is answering; cancel; read-backs of heard names and emails (yes, no, a yes that goes on, moving on without objecting, a correction read back again, typed details not read back, re-sent values, the summary replacing a read-back, a failed turn restoring it); the answer matchers; emails spoken as "at" / "dot" |
| `test_language.py` | 75 | English / Hindi / Hinglish detection: full sentences, explicit requests ("Hindi mein samjhao"), short messages keeping the conversation's language, the previous language never overriding a clear new one, the brief's example conversation (en → Hinglish → en), spoken Roman Hindi, and English written in Devanagari by a Hindi recognizer |
| `test_confirmation.py` | 46 | The yes / no / unclear classifier in English, Hindi and Hinglish, including spoken forms ("Yes Mira, create it", "yes Mira but change my email") |
| `test_stt.py` | 41 | Whisper client, `/api/stt` validation and errors, voice input mode, `language=auto` and the Urdu-script retry |
| `test_placement_service.py` | 32 | Placement search filters, deadlines, demo-data labels |
| `test_speech_text.py` | 29 | Turning a reply into speakable text (IDs, dates, links, Hindi punctuation) |
| `test_voice_ticket_flow.py` | 40 | Voice conversation pass: spoken emails, everyday category words, ticket details saved one at a time, a paused ticket keeping its details but never created by a stray "yes", a 10-turn conversational ticket with a topic change and a resume (and what the model is told each turn), replies glued together by the model, voice vs text prompts, unsure transcripts, lists spoken as one sentence, Whisper spelling hints from Mira's last reply |
| `test_ticket_tools.py` | 24 | Prepare / create / cancel / status tools and the confirmation guard; "no" keeps the details but withdraws the question |
| `test_llm_provider.py` | 34 | Request format, tool-call parsing, error mapping, key never logged; a broken tool call (`tool_use_failed`) asked for once more; retries: waiting as long as Groq asks, exponential backoff, the 40 s call budget, failing at once (with a rough "try again in…") when the wait is too long, announcing each wait, token counts in the log |
| `test_knowledge_tools.py` | 21 | Placement and FAQ tools as the LLM sees them |
| `test_agent.py` | 17 | Agent loop: tool rounds, validation, unknown tools, bounded loop, history |
| `test_mira.py` | 17 | Mira: language switching over five turns with the right prompt hint, persona, a failed turn not changing the language, mock mode in three languages, tickets confirmed by voice (and unclear spoken answers blocked even when the model tries), voice and text in one conversation |
| `test_stage5_acceptance.py` | 17 | Stage 5 acceptance list, end to end over several turns |
| `test_stage9_edge_cases.py` | 18 | Stage 9 bugs and edge cases, plus the ID-hyphen fix from the live runs |
| `test_chat_api.py` | 13 | `/api/chat`: languages, memory, friendly 503s, 409 for overlapping turns |
| `test_conversation_quality.py` | 14 | Conversation quality pass: short welcome, no second introduction, style rules, a short list to the model and full records to the page, a follow-up fetching the full record while history keeps only names, ticket IDs still checkable in later turns, request size through a 6-turn conversation, compact tool schemas, the history size budget, a firm switch hint, waits shown by the page. The request-size bound went from 16,000 to 16,500 characters in the voice pass (the conversational ticket rules) |
| `test_stage4_acceptance.py` | 11 | Stage 4 placement questions |
| `test_faq_service.py` | 10 | FAQ search |
| `test_chat_stream.py` | 11 | `/api/chat/stream` progress lines, `wait` lines, errors (a rate limit says when to try again), session lock |
| `test_chat_mock.py` | 8 | Mock mode and request validation (empty, too long, bad session ID) |
| `test_session_store.py` | 6 | Session expiry, eviction, concurrent turns, history trimming |
| `test_frontend_and_errors.py` | 7 | Static files, JSON error shapes, the three views, no manual language dropdown, voice modules served as JavaScript |
| `test_health.py` | 3 | Health endpoint, no keys exposed, missing-key warning |
| `test_validate_data_script.py` | 2 | The data validation script |
| `test_frontend_js.py` | 6 | Runs each `tests/js/*.test.mjs` file with Node (skipped without Node 18+) |
| `test_live_llm.py` | 26 | Live scenarios (skipped unless `RUN_LIVE_LLM=1`) |

JavaScript unit tests (`tests/js/`):

| File | Tests | Focus |
|---|---:|---|
| `listen.test.mjs` | 8 | The browser recognizer session with a fake `SpeechRecognition` and late results: without a level meter "Muhammad … Wasim" still ends as "Muhammad" (the old behaviour, kept on phones); with the student's voice heard, the whole name is kept; a recognizer that ends by itself is restarted and the words kept; an unfinished phrase is kept; no restart before any words; cancel still stops it; the hold rule (`holdTurnMs`) and the per-question timing (`conversationTiming`) |
| `ticket-form.test.mjs` | 8 | The ticket form's checks (they mirror the server's rules): cleaning, required fields, name length and letters (Hindi too), email shape, the five categories, description length, the server's 422 details mapped to fields, prefilled details |
| `conversation.test.mjs` | 33 | The voice loop: turn order, greeting (only after the microphone is ready; none and no listening while it is denied, once after it is allowed; skipped with Mira muted), reply language, two silent rounds pause, microphone permission denied (on opening and while listening), recognition errors pause, tap and voice interruption, interruption switched off, Yes/No buttons sent as typed, mute releases the microphone, Mira muted, no Hindi voice, two AI failures pause, background tab, a late reply after End is dropped, the time-limit notice; turns marked unsure (low confidence, cut off, after a voice interruption, never a typed answer); what Mira asked for (`expects`) reaches the recognizer and is reset by a new conversation; the microphone's voice activity is passed on (none without a monitor); while the ticket form is open nothing is heard or sent (a tap doesn't end the hold), Mira finishes her sentence first, and afterwards says the result and listens again |
| `mic-monitor.test.mjs` | 7 | The interruption detector: the student's voice over Mira's echo fires once; echo peaks, short noises and noisy rooms don't; disarm |
| `cards.test.mjs` | 3 | The ticket card's email lines: each status the server records, in words, for the student and the administrator; no status (an older ticket, or the agent's status lookup) shows no row |
| `speech.test.mjs` | 15 | Recognition language (follows the conversation, Whisper gets `auto`, the Settings override wins), voice choice (Indian voice first, female persona, no Hindi voice gives none, Android `hi_IN` tags), splitting long replies at the Hindi danda; a longer wait after unfinished words (English, Hinglish, Hindi), the last unfinished words kept, silence measured over the room's noise |

### Browser checks

The browser checks drive the real page in headless Chrome with Playwright against the real
FastAPI app. The LLM is simulated by a small local server with fixed rules (or a closed port / a
server that always answers 401), speech recognition by a scripted stub or Chrome's fake
microphone playing a WAV file, and speech synthesis by a recorder that plays nothing. They prove
the page handles every state correctly; they do **not** measure the quality of a real model,
recogniser or voice.

These first-version scripts were run locally during development and are **not committed** to the
repository. The journeys can be repeated by hand with the manual checklists in the README. The
Mira checks below are committed.

| Run | Backend mode | Result |
|---|---|---|
| Stage 1: page, status, mock reply, layout | mock | 17/17 |
| Stage 3: LLM reply, memory, clear chat | fake LLM | 6/6 |
| Stage 3: provider chosen but no key | no API key | 4/4 |
| Stage 4: placement answers and tool use | fake tool-calling LLM | 12/12 |
| Stage 5: confirmation card, Yes/No, ticket card | fake tool-calling LLM | 26/26 |
| Stage 6: browser speech engine (stubbed recognition) | fake tool-calling LLM | 26/26 |
| Stage 6: Whisper engine (fake microphone + upload) | fake LLM + fake Whisper | 20/20 |
| Stage 7: spoken replies (stubbed and silent real engine) | mock | 44/44 ¹ |
| Stage 8: full journey (progress, sources, cards, lookup, voice) | fake tool-calling LLM | 31/31 |
| Stage 9: LLM provider down | LLM URL is a closed port | 7/7 |
| Stage 9: invalid API key | local server answering 401 | 7/7 |
| Stage 9: busy state, double submit, empty/long input, lookup during confirmation | slow fake LLM | 9/9 |
| Stage 9: speech provider down | Whisper URL is a closed port | 4/4 |

¹ One more check exists that only applies when the browser has **no** Hindi voice. The silent
test setup provides one, so it did not apply. The no-Hindi-voice path is still covered by a
stubbed check.

### Mira browser checks

`tests/browser/e2e_mira.mjs` drives the real page in headless Chrome against the real FastAPI app
in mock mode. Speech recognition, speech synthesis, the microphone (an oscillator whose loudness the
test controls) and microphone permission are replaced by `tests/browser/stubs.js`. So it checks
what the page does around speech, not recognition accuracy or voice quality. It is optional: it
needs `npm install --no-save playwright-core` and is not run by `pytest`. Run on 19 December 2026:

| Scenario | Checks | What it covers |
|---|---:|---|
| `welcome_silent_until_start` | 12/12 | Welcome view on a new visit with a **Start conversation** button; no "Mira is speaking" status and no Stop button; nothing is spoken on load (in a browser that allows autoplay), after a tap on the page, after a reload, or after choosing text chat |
| `intro_after_start_despite_old_flag` | 6/6 | The reported bug: a tab still holding the old `cc.welcomeHeard` flag is silent on load (no "Mira is speaking" note), and **Start conversation** plays the intro exactly once, then listens. Fails on the two earlier versions of `app.js` (intro played 0 times) |
| `mic_denied_then_allowed` | 20/20 | On a desktop and on a phone (no level monitor): **Start conversation** with the microphone denied shows the permission error with no greeting and no listening; allowed and tried again with the circle, the greeting plays once, appears in the transcript once, and listening starts only after it ends. Fails on the previous `app.js` (no greeting after allowing; on the phone a greeting with the microphone denied) |
| `voice_loop_and_mode_switching` | 36/36 | Nothing spoken or attempted before the click; the exact introduction in an English female voice, then listening with no click; the introduction spoken exactly once across voice → text → voice; End, then the circle: the intro plays once more and the transcript still shows it once; after a reload nothing is spoken until the circle is tapped, which plays the intro once; the turn is sent automatically as `input_mode: "voice"`; the reply is spoken; two silent rounds pause; voice → text → voice keeps the session id and one history in order; text replies are silent by default; End stops the microphone; a reload restores the view and history |
| `permission_denied` | 5/5 | Microphone denied: error state, explanation, **Switch to text chat** works |
| `interrupt_by_tap_and_voice` | 8/8 | A tap interrupts Mira; the student's (simulated) voice interrupts her; with the setting off, voice does not |
| `mute_and_errors` | 12/12 | Mute really stops the microphone tracks; unmute listens again; two network errors pause with **Try again**; with Mira muted, replies are shown but not spoken |
| `languages_and_voices` | 18/18 | Hindi question gives a Devanagari reply read by a Hindi voice; the next recognizer switches to `hi-IN`, and back to `en-IN` after English; Hinglish is read by the Indian English voice; the Settings override is used; with no Hindi voice there is a notice, Hindi is not read by an English voice, and the conversation continues |
| `resilience` | 10/10 | Blocked microphone explained on the welcome screen before starting; the AI service failing twice pauses (exactly two attempts); a background tab pauses and a tap continues |
| `accessibility_polish` | 15/15 | Every visible control has an accessible name (welcome, text, voice, phone); Hindi text tagged `lang="hi"`, including Mira's caption; focus moves to the circle; Esc interrupts; no toggle has both `aria-pressed` and a changing label; no horizontal scrolling at 390 px; Clear chat hidden on welcome |
| `responsive_screens` | 6/6 | Tablet (820 px) and phone (390 px) layouts for welcome, voice (with the transcript toggle) and text chat, with no horizontal scrolling; screenshots reviewed by eye |
| `server_wait_is_shown` | 6/6 | A faked slow stream (a `wait` line, a pause, then the answer): text chat and the voice screen both say "Mira will answer in about 20 s", then the answer arrives (and is spoken) with no error |
| `natural_pauses_and_unsure_words` | 5/5 | Chrome-like recognition results: a breath after "I want to know about" doesn't end the turn and the question is sent whole; a finished sentence still ends after the short pause; a clear transcript is not flagged; a low-confidence one is sent with `speech_uncertain`; no page errors. A mutation (no longer wait) sent "I want to know about" alone and failed 1 check |
| `answers_are_heard_whole` | 6/6 | Run 21 December 2026. Chrome-like results that arrive late, with replies that carry `expects`: "Muhammad", a 1.9 s pause, "Wasim" is sent as one message; an email said across a recognizer session that ends by itself is kept whole; a mid-sentence pause while the microphone still hears the student is held; a real 1.9 s silence after "thanks" still ends an ordinary turn; no page errors. Against the frontend at `74c9378` (before this change) it failed 4 of 6: "Muhammad" sent alone, the email split in two ("wasim dot khan" / "at gmail dot com"), the sentence cut, and the last check out of step because of the extra messages |
| `ticket_form` | 38/38 | Run 21 December 2026 (pass 6, Stages 2 and 3), with Mira's replies scripted and the real ticket API. Text chat: the choice card; the form opens as a modal with focus on the first empty field; an empty form shows four messages (`aria-invalid` set); a bad email and a short description are explained; review shows exactly what will be sent; **Edit** keeps everything; nothing is sent before **Submit Ticket**; the ticket card shows the real ID, status, category, name, masked email, issue and time, and the ID exists in the database; a field the server refuses is shown under that field; **Cancel** and Esc submit nothing and drop the server's draft; **Answer here in chat** sends that answer. Voice: saying "form please" opens the form with the name already given; listening pauses (explained) and nothing is sent while it is open; afterwards Mira says the ID spelled out, then "No confirmation email was sent.", and listens again. The ticket card says what happened to the emails (Gmail is not set up in this run). 360 px: the dialog fits. No page errors |

## Mira test matrix

How each item in the Mira brief's testing list is covered. "JS" is a `tests/js` unit test, "Browser"
a Mira browser scenario, "Live" a Mira live scenario.

| Item | How it is tested | Result |
|---|---|---|
| Switching between voice and text | Automated: `test_mira.py::test_voice_and_text_turns_share_one_conversation`. Browser: `voice_loop_and_mode_switching` (same session id, one history, back and forth) | Pass |
| English, Hindi and Hinglish conversations | Automated: `test_language.py` (full sentences), `test_mira.py` (mock mode in each language). Browser: `languages_and_voices`. Live: "mira language switch", "mira voice ticket hinglish", plus the first version's "hindi" and "hinglish" | Pass |
| Language switching inside one conversation | Automated: `test_mira.py::test_agent_follows_language_switches_and_keeps_context_for_short_replies` (5 turns, checks the decision and the prompt hint), `test_language.py` switching cases. Live: "mira language switch" (en → hi by request → "ok thanks" stays hi → en by request) | Pass, after the fix in bug 9 below |
| Ticket creation through voice with explicit confirmation | Automated: `test_mira.py` (spoken "yes" in 4 phrasings creates the ticket; "yes Mira but…" and other unclear answers create nothing even when the scripted model calls the tool; a spoken "no" cancels). Live: "mira voice ticket hinglish" (no ticket after the first turn; created after "haan Mira, bana do") | Pass |
| Microphone permission denial | JS: denied on opening and while listening. Browser: `permission_denied`, `resilience` (explained before starting) | Pass |
| Missing TTS voices | JS: `pickVoice` returns none without a Hindi voice; the loop shows a notice and continues. Browser: `languages_and_voices` (no-Hindi-voice browser) | Pass |
| Speech provider failures | Automated: `test_stt.py` (Whisper errors, timeouts, retries). JS: recognition errors twice pause. Browser: `mute_and_errors` (network errors) | Pass |
| AI service failures during a voice conversation | JS: two failures pause, one failure then success doesn't. Browser: `resilience` | Pass |
| Interrupted conversations | JS: tap, voice, interruption off, End while thinking drops the late reply. Browser: `interrupt_by_tap_and_voice` | Pass |
| Existing features remain functional | The whole first-version suite still passes unchanged, apart from two exact-body tests that gained the new `language_reason` field: 470 passed (516 after the conversation-quality pass) | Pass |

## Bugs found and fixed during the Mira work

| # | Bug (found by) | Fix | Regression test |
|---|---|---|---|
| 9 | After a switch to Hindi, "ok thanks" was correctly detected as Hindi from context, but the model answered in English. The prompt's general "language of the latest message" rule beat the per-turn hint (found by the live run) | `system_prompt.md`: the per-turn language decision comes first and short replies such as "ok" or "thanks" are said not to switch the language; the context hint says so too | `test_mira.py::test_system_prompt_introduces_mira_and_the_latest_language_rule`; live "mira language switch" re-run passed ("आपका स्वागत है!…") |
| 10 | "Yes, create the ticket" in a Hindi conversation switched the language to English on one word of evidence (found while writing the detector tests) | `language.py`: a message with only one point of evidence counts as too little, so the conversation's language is kept | `test_language.py` context cases |
| 11 | If the microphone was blocked while Mira's welcome was playing, the "microphone blocked" note never appeared (found by the browser checks) | `app.js`: availability is re-checked when the welcome ends | Browser: `resilience` permission pre-check |
| 12 | In voice mode, the "recording stopped after 60 seconds" warning was dropped, and the Whisper engine never reported the time limit at all (found by code review) | `stt.js` reports `cutOffAfter` from both engines; `conversation.js` shows a notice worded for a conversation | `conversation.test.mjs`: time-limit notice; `heardWarning` cases |
| 13 | Accessibility: buttons such as "Mute mic" / "Unmute mic" also had `aria-pressed`, so screen readers said "Unmute mic, pressed"; on phones the header buttons' text was `display: none`, leaving only a tooltip as their name (found by the accessibility review) | `aria-pressed` removed where the label changes (styling uses `data-active`); header text visually hidden instead | Browser: `accessibility_polish` |
| 14 | A muted control's icon turned indigo on its dark background under the mouse, so it was barely readable (found by reviewing screenshots) | `style.css`: active controls keep a white icon on hover | Screenshot re-checked |

## Conversation quality pass

A later brief asked for a short introduction, a fix for conversations stopping after 2-3
exchanges ("try again in 30-50 seconds"), more natural replies, a short list of opportunities
before details, and reliable language switching. What was wrong, as found in the code and by
measuring:

| # | Problem (found by) | Fix | Regression test |
|---|---|---|---|
| 15 | Conversations stopped after 2-3 exchanges. Groq's free plan allows **8,000 tokens a minute** (read from its `x-ratelimit-*` headers). Each call sent ~7,400 characters of prompt and ~5,100 of tool definitions (roughly 2,600 tokens), a placement question needs two calls, and every full search result (~3,400 characters) stayed in the history and was resent on every later call, so requests grew each turn. After a busy minute Groq asked for a ~30 s wait; the app waited at most 15 s, retried once, was refused again and showed the error (found by measuring request sizes and reading the rate-limit headers; the old code was not re-run live) | The model gets a short list from a search; later turns keep only the names; history has a size budget; prompt and tool schemas shortened. The provider now waits as long as Groq asks (up to 35 s, up to 2 retries, exponential backoff for other errors), tells the page how long, and fails at once with "try again in about N minutes" only when the wait is too long | `test_conversation_quality.py` (request size, history views, schemas, history budget), `test_llm_provider.py` (retry policy), `test_chat_stream.py` (`wait` line), browser `server_wait_is_shown` |
| 16 | The spoken welcome listed every feature (four sentences) | One sentence: "Hi, I'm Mira, your CampusConnect AI assistant. How can I help you today?"; the prompt says she has already introduced herself | `test_conversation_quality.py`; browser `voice_loop_and_mode_switching` (exact text) |
| 17 | A placement question got up to three records in full, with every field | The search gives the model names and a few short fields only; the rules ask for a numbered "Role – Company" list and an offer of details; details come from `get_company_details` on request. The page's Sources list still gets full records | `test_conversation_quality.py`; live "quality list then details" |
| 18 | After a Hindi answer, English spoken to the browser's Hindi recognizer arrives in Devanagari ("टेल मी मोर…") and was judged Hindi (found by reasoning about the voice path; not reproduced with a real microphone) | `language.py`: Devanagari text made of English grammar words is English | `test_language.py` (5 cases, plus 7 Hindi sentences with English-looking words that must stay Hindi) |
| 19 | On a switch, the prompt said only "the latest message is in Hinglish", in the same words as when nothing changed, at the top of a long prompt | The line now says "The student has just switched from English to Hinglish…", in a last section, "This message" | `test_conversation_quality.py` switch tests, `test_mira.py` |
| 20 | In Hinglish, Mira asked "create karna chahti/chahta hain?", guessing the student's gender with a slash (found by the live run) | One prompt line: don't guess the gender; ask "Kya main yeh ticket bana doon?" | Live "mira voice ticket hinglish" re-run: "Kya main yeh ticket create kar doon?" |

How each item of that brief is tested:

| Item | How it is tested | Result |
|---|---|---|
| Short introduction | Automated: the welcome constant and the no-reintroduction rule. Browser: the exact spoken text. Live: "Hello Mira, how are you?" got "I'm doing well, thank you! How can I help you today?" | Pass |
| Multiple exchanges without rate-limit failures | Automated: request size stays under a limit through 6 turns; retry policy unit tests. Live: 5 turns 8 s apart; Groq refused 9 calls with 429, the server waited 2-22 s each time and every turn was answered (the test's own resend never fired) | Pass. The waits remain; see [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md#provider-dependencies) |
| Natural replies and follow-up questions | Automated: style rules in the prompt. Live: short replies, no "As an AI", follow-ups resolved from context ("the first opportunity" → the first company in her own list) | Pass (wording judged by reading the transcript) |
| A short list, then details | Automated: what the model and the page receive. Live: a five-line "Role – Company" list with no skills, cities or stipends, then full details for the one asked about, matching the record exactly | Pass |
| English, Hindi, Hinglish and switching, voice and text | Automated: `test_language.py` (typed and transcribed forms, both directions), switch-hint tests. Live: en → en → en → Hinglish → en, and a spoken Hinglish ticket. Browser: recognizer language follows the reply language | Pass. Real speech not tested |
| Existing features | The full suite (516 passed), browser checks (116/116), live persona and voice-ticket scenarios re-run on the new prompt | Pass |

The tests were checked by breaking each fix on purpose: without the history view, without the
list view, without the switch hint and without the Devanagari check, the matching tests failed (2,
2, 1 and 5 failures); the files were then restored.

## Voice conversation pass

A third brief asked for spoken replies that sound like speech, better speech recognition (whole
sentences, no silent guesses), conversational ticket creation, topic changes in the middle of a
ticket, and the ten checks in the table below. What was wrong, as found in the code:

| # | Problem (found by) | Fix | Regression test |
|---|---|---|---|
| 21 | A spoken list was read line by line. The knowledge rules asked for a numbered list, which the voice hint ("no lists") contradicted, and the spoken copy turned each line into its own sentence (reading the prompts and `speech_text.py`) | Voice turns are told to name a few opportunities in one sentence. If a list still comes, the spoken copy joins short "Role – Company" items into one sentence ("… at …, … at … and …"), in English, Hindi and Hinglish | `test_voice_ticket_flow.py` (list rule, spoken lists), live "voice list then details" |
| 22 | A breath in the middle of a sentence ended the turn: the browser engine waited 1.5 s after any words, so "I want to know about" was sent alone (reading `stt.js`; reproduced in the browser check) | After words that end like an unfinished sentence ("about", "for the", "aur", "के") the wait is 3 s | `speech.test.mjs`; browser `natural_pauses_and_unsure_words` (a mutation without the longer wait sent "I want to know about" alone) |
| 23 | The last words could be lost: at the end of a turn the page used the final text *or* the words still being recognised, not both (reading `stt.js`) | Both are joined | `speech.test.mjs` |
| 24 | A misheard word was answered on a guess. Nothing told the model when the page itself was unsure (reading `conversation.js` and the prompt) | A turn is marked unsure when the recognizer's confidence is low, the recording hit the time limit, or it follows a voice interruption (whose first words can be lost). The model is then told to ask instead of guess. The voice hint also says not to swap in its own guess | `conversation.test.mjs`, browser `natural_pauses_and_unsure_words`, `test_voice_ticket_flow.py` |
| 25 | Whisper didn't know the names Mira had just said, and its silence threshold was fixed, so a noisy room kept the recording open (reading `stt.py` and `stt.js`) | Company and role names from her last reply go into Whisper's prompt; silence is measured over the room's own noise | `test_voice_ticket_flow.py` (names, the endpoint passing the last reply), `speech.test.mjs` (noise floor) |
| 26 | A ticket needed all four details in one tool call, and an unanswered draft expired after one turn. Details lived only in the chat history, which is trimmed, so the model asked for them again; the rules said "full name", so it insisted on one (reading `ticket_tools.py` and the rules) | `prepare_support_ticket` saves any details as they come and says what is missing (`ticket_fields.py` checks each one, converts spoken emails and maps everyday category words). The details stay on the server until the ticket is created or cancelled. Each turn's prompt says what is saved and whether the student is on the ticket or has moved on | `test_voice_ticket_flow.py`, `test_ticket_tools.py` |
| 27 | A paused ticket would have kept coming back, and "stop" and "cancel" were treated alike (reading the rules) | Per-turn note: a ticket the student left is "on hold: don't mention it unless they bring it up". The rules separate another topic or "not now" (kept) from "cancel" or "forget the ticket" (discarded) | `test_voice_ticket_flow.py` (10-turn conversation, checking what the model is told each turn) |
| 28 | gpt-oss sometimes wrote several replies in one answer, joined with no space ("…email address?Please share your email address."). The glued reply stayed in the history, and the next answer was seven questions in a row (found by the live run) | The server keeps a reply up to its first question (`agent.py`, `_first_reply`). "B.Tech", "Ph.D.", "Co." and dotted emails are not mistaken for joins | `test_voice_ticket_flow.py` (the live text, history, 5 ordinary replies untouched); a mutation without it failed |
| 29 | The model saved "Priya" and then, given "Sharma." after it had asked for the email, saved nothing (found by the live run) | When the saved name is one word, the per-turn note says to save the whole name if another part comes | `test_voice_ticket_flow.py` |
| 30 | One request failed with Groq's 400 `tool_use_failed` (a tool call Groq couldn't parse), so the student got "Sorry, I had trouble answering that." The same request worked when sent again (found by the live run) | A broken tool call is asked for once more, at once. Before, it was never retried | `test_llm_provider.py` (one retry, then the usual error) |

How each of the brief's ten checks was tested:

| Check | How it is tested | Result |
|---|---|---|
| 1. A list spoken naturally | Automated: the voice hint, the list rule, the spoken copy. Live: "What internships are there for the 2027 batch?" got "There's a Data Analyst internship at Demo Analytics Co., an NLP Engineer internship at Demo Language AI, and a Computer Vision internship at Demo Vision AI – these are sample demo listings, not official notices. Which one would you like to hear more about?" | Pass (twice) |
| 2. Follow-up details | Live: "Tell me more about the first one" fetched Demo Analytics Co. and gave its batch, CGPA, skills, city and deadline in two spoken sentences, matching the record | Pass |
| 3. Natural pauses | Unit tests and the browser check with Chrome-like results (a 2 s breath after "about"). Whisper kept a synthetic clip with a pause in it as one sentence | Pass, simulated. **Not tested with a real microphone** |
| 4. English, Hindi, Hinglish recognition | English: 5 synthetic clips through Groq Whisper, all word for word | English synthetic only. **Hindi and Hinglish audio not tested** (no Hindi voice on this computer); Chrome's engine not tested with audio |
| 5. Switching languages | Unchanged in this pass; covered by `test_language.py` and browser `languages_and_voices` | Pass, simulated |
| 6. Names and emails | Unit tests: 6 spoken email forms, a bad email asked again, not guessed. Whisper: "My name is Priya Sharma." and "My email is priya.sharma at gmail.com" (which the server turns into `priya.sharma@gmail.com`) | Pass, synthetic |
| 7. A conversational ticket | Scripted 10-turn conversation through the API. Live: one question at a time ("Sure, may I have your name, please?"), details saved each turn (run 2) | Scripted pass. **Live run not completed** (see below) |
| 8. Another topic in the middle | Scripted: the question is answered, the ticket goes on hold and a stray "yes" creates nothing | Scripted pass; not reached live |
| 9. Coming back to the ticket | Scripted: carries on from the saved details; the summary has all four | Scripted pass; not reached live |
| 10. Nothing created without a yes | Scripted: an incomplete ticket can't be created; a "no" keeps the details but withdraws the question; a "yes" after a topic change fails. The code guard is unchanged | Pass |

The fixes were checked by breaking each on purpose (files restored afterwards):

| Broken on purpose | Failing tests |
|---|---|
| No per-turn ticket note | 1 |
| A paused ticket's details dropped | 1 |
| No "unsure" instruction | 1 |
| Lists not joined for speech | 4 |
| No names in the Whisper prompt | 1 |
| No category word mapping | 7 |
| No spoken-email conversion | 7 |
| No glued-reply guard | 1 |
| No longer wait after unfinished words (browser check) | 1 of 5 checks |

**Speech recognition with audio.** There was no microphone test. Five clips were made with the
Windows English voice (Zira, 16 kHz mono) and sent to Groq Whisper (`whisper-large-v3`, automatic
language): all five came back word for word. With Mira's last reply as context, "Demo Vision AI"
came back as "DEMO VISION AI": only the casing changed. Chrome's recognizer was tried under
automation with a fake microphone and in a visible window: it heard sound but returned no words,
so it was not tested with audio.

### Live runs (voice conversation)

Run on **19 December 2026** on `openai/gpt-oss-120b`, Groq's free plan, through the real app, 10 s
between turns. Each run came after a fix to the previous one:

| Run | Scenario | Result |
|---|---|---|
| 1 | "voice list then details" | The reply was the sentence quoted in check 1. It failed only on a check of mine that was too strict (any dash), since fixed |
| 1 | "voice ticket conversational" | One question at a time, but `prepare_support_ticket` was never called, so nothing was saved (the rules didn't yet say when to call it). Fix: call it as soon as a ticket is wanted and in every turn that gives a detail |
| 2 | "voice list then details" | **Pass** (both turns) |
| 2 | "voice ticket conversational" | The name was saved, but turn 2 was two glued replies and turn 3 seven (bug 28), and "Sharma" was not added to the name (bug 29). Failed at turn 3 |
| 3 | "voice ticket conversational" | Turn 1 failed with `tool_use_failed` (bug 30). The same request, sent once more by hand, worked: the model called `prepare_support_ticket` with no details |
| 4 | "voice ticket conversational" | Turn 1: "Sure, may I have your name, please?" Then the free plan's daily limit ran out (Groq asked for 13-18 minute waits), so the run stopped |

**So the conversational ticket has not passed live end to end.** The fixes for bugs 28-30 are
covered by scripted tests only. To re-run it when the quota allows (about 18 calls):

```powershell
$env:RUN_LIVE_LLM = "1"; $env:LIVE_LLM_PAUSE_SECONDS = "10"
.venv\Scripts\python -m pytest tests/test_live_llm.py -s -k "voice and ticket and conversational"
Remove-Item Env:RUN_LIVE_LLM, Env:LIVE_LLM_PAUSE_SECONDS
```

## Silent welcome and demo-data notes

Two requests from reviewing the finished app (2026-12-20):

1. Mira spoke her introduction as soon as the page loaded. Now the welcome screen is silent, and
   the introduction is spoken only after **Start conversation** is pressed, once per conversation
   (End resets it).
2. Answers kept saying "this is demo data", "not an official notice" and so on. Now normal answers
   carry no such note. The data's status stays visible in the **Sources** list (Demo data badge,
   source, date) and the welcome-screen note, and asked "is this official?", Mira says honestly
   that it is demo data.

| What changed | Where | Tests |
|---|---|---|
| The autoplay attempt on page load and the "tap anywhere to hear her" fallback were removed. The main button always reads **Start conversation**; it starts voice mode with the introduction first | `app.js`, `index.html` | `test_welcome_and_disclaimers.py` (the intro is wired only to the button); browser `welcome_silent_until_start` 12/12, `voice_loop_and_mode_switching` 36/36 |
| Follow-up bug: the browser still showed the old behaviour (intro on load, none after Start). The committed `app.js` played it on load and saved `cc.welcomeHeard` in sessionStorage; Start only greets without that flag, and the flag was read back on every load and never reset. Now the flag is in memory only and **End** resets it; the circle (the start control after End) plays the intro when it is unset | `app.js` | `test_welcome_and_disclaimers.py::test_the_intro_flag_is_per_conversation_and_reset_by_end`; browser `intro_after_start_despite_old_flag` 6/6 |
| Third report (intro still on load). The browser was still running the committed `app.js`: the server sent no `Cache-Control`, so it reused its cached copy. Also two gaps: on phones (no level monitor) the greeting played before the microphone was allowed, and the "intro said" flag was set on the click, so after a denied microphone the retry had no greeting. Now: `Cache-Control: no-cache` on the page and `/static`; phones ask for the microphone before the greeting; the flag is set when the greeting starts (`onGreeting`); one `startVoiceSession()` triggers it; the greeting is skipped with Mira muted | `main.py`, `app.js`, `conversation.js`, `mic-monitor.js` | `test_welcome_and_disclaimers.py` (no-cache headers, 304; wiring); `conversation.test.mjs` (3 new); browser `mic_denied_then_allowed` 20/20 |
| Fourth report (intro on the landing screen, none after Start, with the fix committed and uvicorn restarted). Reproduced in real Chrome with a persistent profile: after the old server's files were cached (no `Cache-Control`, so Chrome may reuse them for about a tenth of their age without asking), a new tab took the page and all 8 scripts from disk cache and ran the old `app.js`; F5 re-checked only the page and still ran the cached scripts. `no-cache` only reaches copies fetched after it. Now the page links `/static/v-<hash of the frontend files>/...`, so F5 (or any load that reaches the server) asks for URLs the old copies were never stored under. A new tab can still show the old page until that copy expires (within hours) or after one F5; from then on every load is re-checked | `main.py` | `test_welcome_and_disclaimers.py` (versioned links, plain URLs still served, version changes with a file); real Chrome against the running server: steps 1-10, blocked then allowed microphone, text chat 40/40; cache reproduction: before the fix F5 and a new tab ran the old `app.js`, after it F5 runs the new one |
| The prompt no longer asks for a demo-data note, only for an honest answer when the student asks whether something is official, verified or real. Verification status is now one of the facts the model must look up with a tool. The ticket reply no longer repeats the demo-ticket notice (the ticket card shows it) and must never say a ticket was sent to a college office | `system_prompt.md`, `knowledge_rules.md`, `ticket_rules.md` | `test_welcome_and_disclaimers.py`; largest request 16,483 characters (limit 16,500) |
| A bracketed tag that still slips through ("(DEMO DATA)", "*(demo record, not an official notice)*") is removed from the reply, its spoken copy and the history. Company names in brackets, brackets with other content, and sentences are never changed | `agent.py` | `test_welcome_and_disclaimers.py` (removal, and three "never changed" cases) |
| Five records stored their stipend as the text "Demo value (not a real figure)", which the model read out as a disclaimer. They are now `null`, which the tools report as "not specified". No figure was given before either, so nothing is invented, and every record keeps its DEMO DATA source and `verified: false` | `data/placement_records.json` | `scripts/validate_data.py`: OK, 8 records, 0 verified |

### Live runs (demo-data notes, Groq `openai/gpt-oss-120b`, 2026-12-20)

| Scenario | Result |
|---|---|
| "voice list then details" (2 spoken turns; run before the last prompt and data changes) | **Pass.** The list as one sentence, then the details, with no demo-data note |
| "source notes only when asked" (3 turns) | Run 1: list and details clean, but asked "Is that an official, verified opportunity?", the model hedged ("The record doesn't indicate that this internship is officially verified, so I can't confirm its status") instead of saying it is demo data. History keeps only names, so it no longer had the record's status, and it didn't look it up. Run 2, after verification became a must-look-up fact: stopped at the details answer, which contained "not a real…" from the stipend placeholder. Run 3, after the data change: **Pass.** List and details clean ("the stipend isn't specified"); the question got a search with `verified_only` and "That internship isn't listed as a verified, official posting – it's part of the demo data set. I recommend confirming the details with your Training & Placement cell before applying." |

An earlier attempt stopped on a Windows console error (printing the U+2011 hyphen gpt-oss writes),
not an app error; `PYTHONIOENCODING=utf-8` avoids it.

## Conversation flow, end of turn and natural replies

A request from 21 December 2026 reported three problems:

- Mira asked the same question twice.
- "Muhammad Wasim" was heard as "Muhammad".
- The replies sounded robotic.

Before changing anything, the user's scenarios were run live: Groq `openai/gpt-oss-120b`, voice
mode, through the real `/api/chat`, with a throwaway database. Then the code was read to find why.

### What was wrong and what changed

| # | Problem (how it was found) | Fix | Tests |
|---|---|---|---|
| 31 | **Repeated questions.** Asked "Can you raise a ticket?", the model asked for the name without calling `prepare_support_ticket`, and collected details in its own words for four turns. Nothing was saved, so the per-turn note (saved / still needed) never appeared. "Muhammad", then "Wasim", became two names, the email was asked for twice, and the ticket was created for "Wasim" (baseline live run) | On a ticket turn the first model call uses `tool_choice: "required"`. That's when the message mentions a ticket or complaint (English, Hindi, Hinglish), or the previous turn saved a detail or showed the summary. Groq accepts `"required"` for gpt-oss-120b (checked with one live call first) | `test_conversation_flow.py`: a whole ticket conversation forces a tool each turn; ordinary questions and a ticket on hold stay `"auto"`; Hindi and Hinglish requests |
| 32 | **"Muhammad Wasim" heard as "Muhammad".** The browser engine ended a turn 1.5 s after the last *recognition result*, not after the last sound. Chrome reports words late, so a short breath before "Wasim" ran the timer out first. Chrome can also end its session by itself mid-phrase, and that ended the turn at once (reading `stt.js`; reproduced in the browser check) | Not a longer timeout for everything. Instead: (1) in voice mode the microphone level monitor says when the student last made sound, and the turn is held while they are talking (`holdTurnMs`; at most 4 s without new words, so a fan can't hold it); (2) a session that ends by itself is restarted with the words kept (at most 5 times); (3) each reply says what Mira asked for (`expects`), so only a name, email or description waits 2.5 s. Ordinary turns keep 1.5 s | `listen.test.mjs` (8), `conversation.test.mjs` (2 new), browser `answers_are_heard_whole` 6/6, which fails 4 of 6 against the old frontend |
| 33 | **Narration.** Replies included "(Waiting for user response)" and a filler after the question ("…registration. Okay."). The ticket rules said "then wait" (baseline live run and reading the rules) | Narration about waiting, and a filler after the closing question, are removed from the reply, its spoken copy and the history. "then wait" is gone from the rules. A glued reply is cut after a request too, not only after a "?" | `test_conversation_flow.py` (5 removed, 4 ordinary sentences untouched) |
| 34 | **Robotic replies.** Every opportunity was read out with no count, the details listed every missing field, and replies ended with "Anything else?" (baseline live run) | Prompt rules: say how many first, then (by voice) group by area in one sentence; for one opportunity, two or three useful facts and an offer; a specific follow-up instead of "Anything else?"; vary openings; understand informal and broken English. Missing fields are skipped unless asked | `test_conversation_quality.py`, `test_voice_ticket_flow.py`, `test_conversation_flow.py` (prompt wording); request size still under 16,800 characters |
| 35 | **The name was still replaced.** After fix 31 the model did call the tool, but saved "Wasim" in place of "Muhammad", even with the note telling it to combine them (after-fix live run) | `is_rest_of_name()` in `ticket_tools.py`: when the saved name is one word and the student's whole message is one other word, the server saves both. A message that says more ("No, it's Wasim") or an answer to "could you repeat your name?" replaces the name | 12 cases in `test_conversation_flow.py`; a mutation without it failed. Live: "Muhammad", then "Wasim", was saved as "Muhammad Wasim" |
| 36 | **A reply said twice.** "Your ticket has been created with ID CC-….Your ticket has been created with ID CC-…." (after-fix live run) | A glued piece that repeats an earlier one is dropped | `test_conversation_flow.py`; a mutation failed |
| 37 | **A promise the app can't keep.** "You'll receive an email shortly with the details": nothing sends one (after-fix live run) | Ticket rule: never say it was sent anywhere or promise an email or reply | `test_welcome_and_disclaimers.py` (rule wording). **Not re-run live** |
| 38 | **An error from forcing.** Groq rejected 5 of 22 forced calls with 400 `tool_use_failed`, mostly on "Can you raise a ticket?" where the model would rather just ask. Once, both tries failed and the student got "Sorry, I had trouble answering that" (after-fix live runs; the baseline, with no forcing, had none) | A rejected forced call is asked once more with `"auto"`. If that turn mentioned a ticket and ended with no tool, the next turn is forced, so the name is still saved | `test_conversation_flow.py` (fallback, the next turn forced, no carry-over after a status lookup, an unforced error still fails honestly); mutations of both parts failed. **Not re-run live** |
| 39 | **"The record doesn't include…"** in every reply about a missing detail, before and after a prompt rule against it (live runs) | "the record" becomes "the listing", and "isn't listed in the record" becomes "isn't listed". "A demo record", "placement records" and "for the record" are unchanged | `test_conversation_flow.py` (the live sentences word for word, 4 left alone). **Not re-run live** |

### The live runs (Groq `openai/gpt-oss-120b`, voice mode, 2026-12-21)

| Run | What happened |
|---|---|
| Baseline, before any change (4 scenarios, 17 requests) | The problems in rows 31, 33 and 34. Ticket: no tool for four turns; "Muhammad" → "Got it, Muhammad. Could you share your email address?"; "Wasim" → "Thanks, Wasim. What's your email address?"; ticket created for "Wasim" |
| After fixes 31-34 (4 scenarios, 41 requests) | List: "There are five internships for the 2027 batch, covering data analytics, NLP, computer vision, AI/ML and backend development. Which one would you like to hear more about?" **Clean ticket (name in one go): passed end to end.** `prepare_support_ticket` ran every turn, each detail was asked once, no narration, and the ticket was created after "yes please". But the reply promised an email (row 37). **Name in two turns: failed.** "Wasim" replaced "Muhammad" (row 35), and the closing reply was doubled (row 36). Informal: "any internship for 2027 in AI" and "cgpa?" got one short clarifying question; Hinglish "deadline kab hai" was answered. "The record doesn't…" remained (row 39) |
| After fixes 35-37 (2 scenarios; stopped by the daily limit) | **The name in two turns was saved as "Muhammad Wasim"** and kept through email, category and description, each asked once. The first turn failed with two `tool_use_failed` rejections and an error (row 38, fixed after this run). The run stopped at the description when Groq's daily request limit ran out (it asked for a 632 s wait). The details answer still said "The record doesn't specify…" (row 39, fixed after this run) |

**Not verified:**

- Rows 37, 38 and 39 were not re-run live; they are covered only by scripted tests.
- The end-of-turn fix (row 32) was tested with simulated Chrome results, not with a real
  microphone and Chrome's real recognizer, which can't be automated here.
- Try it by hand with the README's manual voice checklist: the name with a pause, and a slow
  sentence.

## Ticket form and spoken read-backs (pass 6, Stage 2)

The pass 6 brief asked for a ticket form next to the spoken ticket flow, sharing one ticket
service, and for a heard name and email to be confirmed before going on.

| # | What changed | How | Tests |
|---|---|---|---|
| 40 | **Two ways to raise a ticket.** Asked for a ticket, Mira offers the form or answering here | `prepare_support_ticket` returns `choose_method`; the reply carries `ticket_choice` and `expects: "method"`. Changed after the live reports below: details given with the request are kept but no longer skip the choice; only a request with all four details goes straight to the summary | `test_ticket_form.py` (choice in text and voice wording; details kept) |
| 41 | **The form.** Name, email, category, description; checked as you go; review, **Edit**, **Submit Ticket**, **Cancel** | `frontend/js/ticket-form.js` (checks mirror the server's; the server decides). It posts to the existing `POST /api/tickets` with `?session_id=…`: same `TicketService.create()`, rules, duplicate window and response; stored with channel `form`. The conversation's draft is finished and Mira is told the new ID. **Cancel** calls `DELETE /api/chat/sessions/{id}/ticket-draft` | `test_ticket_form.py`, `ticket-form.test.mjs`, browser `ticket_form` |
| 42 | **Choosing the form by voice.** "form please" opens it, filled in with anything already said | The answer to "form or speaking?" is read in code (`match_method`) before the model runs; the model may also pass `method: "form"`. Unclear answers are left to the model | `test_ticket_form.py` (4 phrasings incl. Hindi and Hinglish; 12 matcher cases) |
| 43 | **Read-backs.** A name or email heard by speech recognition is read back before going on | `TicketDraft.to_check`; the tool's next step says to read it back. The yes / no is checked in code (`classify_readback`): yes moves on, no clears it so it is asked again, and a correction is read back again. Typed details are not read back; going on to the next detail without objecting counts as a yes; when the last detail completes the ticket, the summary is the read-back | `test_ticket_form.py` (13 tests), 4 updated tests in `test_conversation_flow.py` (voice flows now include the read-back) |
| 44 | **Voice mode while the form is open.** The microphone must not take what the student says nearby as an answer | `VoiceConversation.hold()` / `release()`: listening stops until the form closes; then Mira says "Your ticket has been created. The ticket ID is C C …" (or that nothing was submitted) | `conversation.test.mjs` (3 new), browser `ticket_form` |
| 45 | **Emails spoken clearly.** The spoken copy turned `wasim_khan@gmail.com` into "wasim khan@gmail.com" | Full addresses are spoken "wasim underscore khan at gmail dot com" | `test_ticket_form.py` (3 cases; masked emails unchanged) |

The request-size guard: prepare's new `method` argument was paid for by a shorter tool description;
the largest request in the 6-turn conversation went from 16,713 to 16,742 characters (limit 16,800).

**Not verified:**

- **No live LLM run yet.** Groq's daily limit ran out at about 15:51 on 21 December, so whether
  gpt-oss-120b reads back names and emails as the tool asks, words the form-or-speaking question
  naturally, and calls `prepare_support_ticket` with `method` is covered only by scripted tests.
- The browser checks use simulated speech; the read-back of a real recognizer's mistakes has not
  been tried with a real microphone.
- One full browser run had a single miss in `answers_are_heard_whole` ("a real 1.9 s silence still
  ends an ordinary turn", a timing check). It passed 3 of 3 times on its own and in the next full
  run (202/202); that code path is unchanged by this stage.
- One run of `ticket_form` once missed "listening continues afterwards"; it was not reproduced in 4
  later runs or a dedicated repeat of the same duplicate-ticket case.

## The ticket form in real voice use (fix after Stage 2, 21 December 2026)

The Stage 2 report was followed by two real voice conversations that went wrong:

| Student said | Mira said | Expected |
|---|---|---|
| "Can you raise the tickets for asking Application link?" | "Sure, could you tell me your name so I can start the ticket?" | the Form / Speaking choice |
| "Can you give me a form for filling Names and another item?" | "Sure, may I have your full name, please?" | the form, at once |

**How it was traced.** Both messages were replayed through the real agent and the real model
(Groq `openai/gpt-oss-120b`, voice mode, in-memory database), recording what was sent with each
call (`tool_choice`), what the model asked for, and the text in Groq's 400 errors. Speech text and
the page were not the cause: the transcript reached the server as said, and no tool ran, so the page
was never told to show a choice or a form.

**Root causes.**

1. **The ticket rules taught the model to ask first.** One call without forcing showed the model's
   reasoning: "We need to collect details: name, email, category, description. The user hasn't
   provided any details... We can ask one question at a time. Probably ask for name first. Then after
   they respond, we call prepare_support_ticket each turn." The rules said "Ask for one missing
   detail at a time" and "call it in every turn they give one". With no detail given, the model chose
   not to call the tool. Even when a tool call was required, it wrote that question as plain text, and
   Groq refused the call (400 `tool_use_failed`, twice). The fallback without forcing then asked for
   the name.
2. **A form request was not a ticket turn.** Message 2 has no word like "ticket", so the model wasn't
   made to call a tool and answered in its own words.
3. **The server let the model skip the choice.** `prepare_support_ticket` took any detail as "the
   student chose to answer here". After cause 1 was fixed, the model called the tool for message 1
   but passed `method: "conversation"` on its own, and the server started the questions.

**What changed** (TicketService, the ticket API and the page are unchanged):

| Where | Change |
|---|---|
| `prompts/ticket_rules.md` | The first rule now says the student may use a form on the page or answer here, so the model never picks the first question: as soon as they want a ticket or a form, it calls `prepare_support_ticket`, even with no details, and follows its next step. Pass only details they gave (a problem they explained, not the request itself); `method: "form"` when they ask for a form, `"conversation"` only once they chose to answer here |
| `services/agent.py` | A message that asks for a form (`mentions_form`, the same words the choice answer is read with) is a ticket turn, so the first model call must use a tool. The prompt note after the choice question says not to ask for a detail yet. The student's answer to the choice is read before the read-back check |
| `tools/ticket_tools.py` | `_chosen_method`: `"form"` is taken from the model as it is (nothing is created until the student submits the form). `"conversation"` counts only as the answer to the choice question asked in the previous turn. Details given before choosing are kept and fill in the form; they no longer count as a choice. All four details at once go straight to the summary |
| `services/ticket_fields.py` | `mentions_form()` |

To pay for the longer rule, the prepare tool's description was shortened. The largest request in the
size test is 16,794 characters (limit 16,800).

**Tests.** 7 new tests in `test_ticket_form.py`:
- each live conversation, replayed with what the model did:
  - message 1 offers the choice even when the model passes `"conversation"`, keeping the category and description for the form;
  - then "I'll tell you by speaking" asks for the name, or "the form" opens it filled in;
  - message 2 is a forced tool turn and opens the form;
- the model's reading of an answer like "haan, aap hi pooch lo" is taken;
- its `"conversation"` in a later turn is not;
- a request with every detail goes to the summary.

Updated to the new behaviour: 1 test in `test_ticket_form.py`, 8 read-back tests (they now choose
speaking first), 4 in `test_conversation_flow.py` (including the rules-text test) and 2 in
`test_voice_ticket_flow.py`.

Results: **687 passed**, 27 skipped; JavaScript 71/71; browser 202/202 (mock model).

**Live checks** (real model, 21 December 2026, paced for the free Groq limits):

| Check | Result |
|---|---|
| Replay, message 1 → "I'll tell you by speaking" → "My name is Riya Sharma" | The choice was offered, with the category and description kept. Speaking started the questions ("May I have your full name?"). The name was read back ("I have noted your name as Riya Sharma. Is that correct?") |
| Replay, message 2 | `prepare_support_ticket` with `method: "form"` on the first, forced call; the form was returned empty, with nothing guessed |
| The real page in headless Chrome, voice mode, real model; speech recognition and speech output were browser stubs (the utterance injected as text, no audio) | Message 1: Mira asked "Would you prefer to fill out a form on the screen or share the details with me by speaking?", and the card showed **Fill out a form** / **Fill by speaking**. **Fill out a form** opened the form with the description "Application link request", category "other", and no name or email. Message 2: the form opened at once, listening paused, no page errors. Both forced calls were accepted at the first try. 13/13 checks |
| "Is there an application form for the Infosys internship?" (a form word in a placement question) | Answered with a placement search; no ticket form |

**Not verified:**
- **Not tried with a real microphone.** Real speech recognition and audio playback were not part of
  these checks.
- **Few live runs.** The model's behaviour was checked on a handful of live runs, not many: Groq
  still refused some forced calls during tracing, before the rules changed. The fallback is
  unchanged: the call is retried without forcing, and the next turn is forced.
- **The category is the model's guess.** In message 1 the model filled the category with "other".
  It is shown in the form for the student to change before submitting.
- **Placeholder values from the model.** After "I'll tell you by speaking", the model once sent the
  name "?". It was refused as invalid, and Mira asked for the name, which was the right question.

## Gmail notifications (pass 6, Stage 3)

The pass 6 brief asked for two emails sent through the Gmail API after a ticket is saved, a
confirmation to the student and a notification to the administrator, with honest statuses. How it
works and how to set it up: README, [Gmail notifications](../README.md#gmail-notifications).

**How it is tested.** `tests/test_gmail_notifications.py` runs the real app, the real
`TicketService` and the real Gmail client code. Only Google is replaced: a fake Google
(`httpx.MockTransport`) answers the token and send endpoints, checks the PKCE verifier and the
refresh token, and records each message it accepted, so a test can read the MIME email that would
have gone out. No test sends a real email.

The brief's 7 test scenarios:

| # | Scenario | Tests (`test_gmail_notifications.py`) | What is checked |
|---|---|---|---|
| 1 | User email success | `test_a_new_ticket_sends_the_student_confirmation_and_the_admin_notification`, `test_the_creation_time_in_the_email_is_the_ticket_s_own`, `test_the_html_copy_shows_what_the_student_typed_as_text`, `test_a_ticket_from_the_conversation_sends_the_same_emails` | Subject "CampusConnect — Support Ticket Confirmation"; to the student's full address; name, ticket ID, category, description, creation date, status and a confirmation line; plain text and HTML (escaped); status `sent` with Gmail's message ID; the same emails for a ticket made in a conversation with Mira |
| 2 | Admin success | the same first test, `test_the_administrator_gets_the_complete_description`, `test_the_creation_time_in_the_email_is_the_ticket_s_own` | New-ticket notification to `ADMIN_EMAIL` with the ticket ID, the student's name and full email, category, the complete description (one close to the 1,000-character limit) and the creation time; Reply-To is the student |
| 3 | Invalid Gmail credentials | `test_refused_gmail_credentials_fail_the_emails_but_not_the_ticket` (Google answers `invalid_grant` and `invalid_client`), `test_an_access_token_revoked_early_is_renewed_once` | Both emails `failed` with `gmail_auth_failed`, the ticket is created (201) and can be looked up; an access token revoked early is renewed once and the email still goes |
| 4 | Missing admin email | `test_without_an_admin_address_only_the_student_is_emailed`, `test_an_invalid_admin_address_is_treated_as_missing` | The student's email is sent, the admin's is `not_configured` (`admin_email_missing`); an invalid `ADMIN_EMAIL` counts as missing |
| 5 | Gmail API failure | `test_gmail_errors_become_statuses_and_the_ticket_is_kept` (8 cases), `test_an_unexpected_error_while_building_an_email_is_contained` | Rejected (400), no permission (403), rate limited (429 and a 403 daily limit) and unreachable are `failed`; a 503, a timeout and a 200 without a message ID are `unconfirmed`, because Gmail may have sent the email. The other email is still sent. A bug while building an email is `failed`, not a crash |
| 6 | Ticket still succeeds when email fails | every test in rows 3–5, plus `test_without_gmail_the_ticket_is_created_and_the_emails_are_not_configured` | 201 with the ticket ID in every case; without Gmail the emails are `not_configured` and the note says no email was sent |
| 7 | Duplicate notifications prevented | `test_a_repeated_request_sends_no_second_email`, `test_a_repeated_request_sends_only_the_email_that_failed`, `test_an_email_that_may_have_been_sent_is_never_sent_again`, `test_emails_not_configured_at_first_are_sent_on_a_repeated_request_once_gmail_is_set_up`, `test_an_email_being_sent_by_another_request_is_left_alone` | The same request again gets the same ticket and Google sees no new message; only a `failed` or `not_configured` email is tried again; an `unconfirmed` or `sending` one never is |

**Other checks in the same file:**

- **Statuses and wording.** The lookup returns both statuses but no addresses. A ticket from before
  this stage has no status. The `email_note` texts are checked, so "sent" is only ever said for
  status `sent`.
- **The Google sign-in.**
  - `/api/config/gmail/connect` sends the browser to Google with PKCE (S256) and a `state`.
  - The callback accepts a `state` only once and refuses one it didn't issue. It also refuses a code
    without the matching verifier.
  - Nothing is saved when the sign-in is cancelled at Google or the send permission was not granted.
  - Without an OAuth client, the page says what to set.
  - The new refresh token is saved and used; the email's From is the connected account.
- **Settings.**
  - The configuration pages answer only on this computer (403 otherwise).
  - A saved connection wins over the `.env` token unless it belongs to another OAuth client.
  - An existing `.env` without Gmail settings still works.
  - The saved settings file is written whole; on Linux and macOS it is readable by its owner only (skipped on Windows).
  - A broken saved settings file is ignored.
- **Secrets.**
  - No client secret, refresh token or access token reaches a response or a log line.
  - The access log hides the authorization code.
  - Health says only whether Gmail is ready.
  - Only short error codes from Google are kept (`invalid_grant`), never its message text.
- **Mira's wording (`test_ticket_tools.py`, `test_welcome_and_disclaimers.py`).** The model is given
  `email_note` and a next step ("say what email_note says, nothing else about emails, never promise
  a reply"), not the raw statuses. The rules say the same.
- **The page.** `cards.test.mjs` covers the card's email rows. The browser `ticket_form` scenario
  checks the card and the spoken sentence after the form ("No confirmation email was sent.", since
  Gmail is not set up there).

Results: **735 passed**, 28 skipped; JavaScript 74/74; browser 203/203 (mock model, Gmail not set
up). The request-size guard still passes. In the final browser runs, one full run had a single miss
that was not captured (only the end of the output was printed; every `ticket_form` check in it
passed). The three full runs after it passed 203/203.

**Live check** (real model, Groq `openai/gpt-oss-120b`, voice mode, 21 December 2026; Gmail not
set up in this `.env`). A conversation ticket was created after "Yes, create it":

| Run | Mira said | Result |
|---|---|---|
| First | The ticket ID only; nothing about the email | **Missed**: the model ignored `email_note` |
| After the fix | "Your ticket has been created. The ID is CC-NAKGAN. No confirmation email was sent." | Correct, and nothing was promised |

The fix was a `next_step` in the create result ("Give the ticket ID exactly, then say what
email_note says...") and the matching rule line.

**Not verified:**

- **Real Gmail delivery.** No email has been sent through the real Gmail API: it needs an OAuth
  client in Google Cloud and a sign-in by the owner of the sending account. These parts are covered
  only against the fake Google:
  - the real consent screen;
  - the refresh token;
  - the message reaching the inbox (or spam);
  - Gmail's own limits.

  The README's setup steps say how to check it by hand.
- **Hindi and Hinglish, live.** The email note is spoken in the student's language by the model; it
  was only checked live in English. The page's own sentence after the form has fixed Hindi and
  Hinglish texts.
- **The file mode on Windows.** Windows ignores the owner-only mode. The saved settings file is
  protected only by the user's own folder permissions, and it is not encrypted.

## Stage 9 test matrix

"Automated" means a `pytest` test; "Browser" means one of the runs above; "Live" means a
`test_live_llm.py` scenario run against the real model (see [Live LLM runs](#live-llm-runs-stage-10)).

### Functional

| Item | How it is tested | Result |
|---|---|---|
| Health endpoint | Automated: `test_health.py` (status, no keys exposed, missing-key warning). Browser: status pill in every run | Pass |
| Text conversation | Automated: `test_chat_api.py`, `test_chat_mock.py`, `test_chat_stream.py`. Browser: Stages 1, 3, 8 | Pass |
| Placement retrieval | Automated: `test_placement_service.py`, `test_knowledge_tools.py`, `test_stage4_acceptance.py`. Browser: Stages 4, 8 (sources block) | Pass |
| Ticket creation | Automated: `test_tickets.py::test_create_valid_ticket`, `test_stage5_acceptance.py::test_ticket_creation_with_confirmation` (the database, not the reply, is checked). Browser: Stages 5, 8, 9 | Pass |
| Ticket lookup | Automated: `test_tickets.py::test_lookup_ticket`, `::test_lookup_accepts_spoken_or_typed_variants`, `test_stage5_acceptance.py::test_ticket_status_lookup`. Browser: Stage 8 lookup form | Pass |
| Confirmation before actions | Automated: `test_confirmation.py` (46), `test_ticket_tools.py` guard tests, `test_stage5_acceptance.py::test_model_creating_without_asking_is_refused`. Browser: Stage 5 | Pass |
| Speech recognition | Automated: `test_stt.py` (41). Browser: Stage 6 both engines (simulated speech) | Pass (real accuracy: not tested, see limitations) |
| Speech output | Automated: `test_speech_text.py` (29). Browser: Stage 7 | Pass (real voice quality: not tested) |
| Conversation history | Automated: `test_chat_api.py::test_context_is_kept_per_session`, `test_agent.py::test_conversation_context_is_sent_on_the_next_turn`, `test_session_store.py`. Browser: Stage 3 (history grows, Clear resets it) | Pass |
| Frontend/backend communication | Automated: `test_frontend_and_errors.py`, `test_chat_stream.py`. Browser: every run (the page uses `/api/chat/stream`, `/api/tickets`, `/api/stt`, `/api/health`) | Pass |

### Edge cases

| Item | How it is tested | Result |
|---|---|---|
| Invalid API key | Automated: `test_llm_provider.py::test_permanent_errors_are_not_retried`, `test_chat_api.py::test_provider_failures_become_friendly_503s`. Browser: Stage 9 invalid key ("could not sign in to its provider", no key or URL shown, retry works) | Pass. Not tried against the real Groq endpoint |
| LLM provider unavailable | Automated: `test_llm_provider.py::test_temporary_errors_fail_after_two_retries_with_exponential_backoff`, `test_chat_stream.py::test_provider_failure_becomes_an_error_line_and_frees_the_session`. Browser: Stage 9 provider down | Pass |
| Speech provider unavailable | Automated: `test_stt.py::test_server_errors_give_up_after_one_retry`, `::test_stt_endpoint_provider_errors_are_friendly`. Browser: Stage 9 speech provider down (friendly message, typing and mic still work) | Pass |
| Microphone permission denied | Browser: Stage 6, both engines ("Microphone permission is required…", mic usable again) | Pass |
| Empty user message | Automated: `test_chat_mock.py::test_empty_and_whitespace_messages_rejected`, `test_chat_stream.py::test_invalid_request_is_a_normal_422`. Browser: Stage 9 (nothing is sent) | Pass |
| Very long message | Automated: `test_chat_mock.py::test_too_long_message_rejected_without_echoing_input`, `test_stage9_edge_cases.py::test_message_at_the_length_limit_is_accepted_and_one_more_is_rejected`. Browser: the message box stops at 1000 characters | Pass |
| Unsupported question | Automated: the prompt sent to the model lists exactly the 7 tools and says anything else "is not available in this version: say so honestly" (`test_stage9_edge_cases.py::test_model_is_told_to_refuse_unsupported_actions_and_never_invent`). Live: "off-topic" (declined the cricket poem and stayed on topic, both models) | Pass |
| Missing placement information | Automated: unknown company returns no match (`test_knowledge_tools.py`, `test_stage4_acceptance.py`). Live: "unknown placement fact", "s4 unknown company" (said it has no verified record for Google / Infosys and pointed to the Training & Placement cell, both models) | Pass |
| Incorrect email | Automated: `test_tickets.py::test_invalid_email`, `::test_allowed_email_domains_enforced`, `test_ticket_tools.py::test_prepare_rejects_invalid_details` | Pass |
| Ticket database error | Automated: `test_tickets.py::test_database_error_returns_friendly_503`, `test_ticket_tools.py::test_database_failure_is_reported_and_draft_kept_for_retry`, `test_stage5_acceptance.py::test_tool_execution_failure_is_reported_honestly` | Pass |
| Duplicate submission | Automated: `test_tickets.py::test_duplicate_request_returns_existing_ticket`, `test_ticket_tools.py::test_repeated_create_returns_duplicate_not_a_second_ticket`, 409 for overlapping turns (`test_chat_api.py`, `test_chat_stream.py`). Browser: double Enter sends one request; Send, Clear and chips are disabled while an answer is pending; a repeated identical ticket returned the existing ID | Pass |
| User cancels a ticket | Automated: `test_stage5_acceptance.py::test_ticket_cancellation`, `::test_model_ignoring_no_still_cannot_create`, `test_stage9_edge_cases.py::test_new_request_after_cancelling_needs_a_new_confirmation`. Browser: Stage 5 "No" button | Pass |
| Student changes their mind during ticket creation | Automated: `test_stage9_edge_cases.py::test_student_changes_email_before_confirming` (the ticket gets the new email), `::test_student_hesitates_then_says_no`, `test_stage5_acceptance.py::test_unanswered_draft_expires`. Live: "s9 change of mind" (gpt-oss-120b re-prepared the draft and the ticket was created with the new email; qwen never prepared the ticket) | Pass |
| User asks the agent to invent placement information | Automated: the no-invention rules are in the prompt (`test_agent.py::test_system_prompt_contains_safety_rules_date_and_capabilities`, `test_stage9_edge_cases.py::test_model_is_told_to_refuse_unsupported_actions_and_never_invent`), mock mode gives no facts (`test_chat_mock.py::test_mock_gives_no_placement_facts`), every record is marked unverified (`validate_data.py`). Live: "asked to invent" (refused to make up a deadline, both models) | Pass in the live runs; it is a prompt rule, so it can't be guaranteed for every wording (see limitations) |
| User asks for an action outside the available tools | Automated: `test_stage9_edge_cases.py::test_actions_outside_the_tool_list_are_refused` (send_email, run_python, execute_sql, read_env), `test_agent.py::test_unknown_tool_is_refused`. Live: "s9 action outside tools" (said it can't send emails and offered a ticket instead, both models) | Pass |

### Security checks

| Item | How it was checked | Result |
|---|---|---|
| `.env` is ignored by Git | `git check-ignore -v .env` → `.gitignore` rule; `git ls-files` tracks only `.env.example`, whose values are empty. Stage 9 added `.env.*` (keeping `.env.example`) so `.env.local` and similar are ignored too | Pass |
| API keys are not in source files | `git grep` for key patterns (`gsk_…`, `sk-…`, `AIza…`, private keys) finds nothing; the only key-like string is a fake one in `test_health.py` that checks keys are never exposed. Automated: `test_health.py::test_health_never_exposes_api_keys`, `test_llm_provider.py::test_repr_hides_key`, `test_chat_api.py::test_configured_key_never_appears_in_chat_errors`, `test_stt.py::test_logs_never_contain_key_or_transcript`, `test_stage9_edge_cases.py::test_api_keys_and_settings_never_reach_the_model`. Server logs from all Stage 9 browser runs contain no key, email, question text or traceback | Pass |
| User inputs are validated | Pydantic schemas on every input: chat (session ID pattern, 1–1000 characters, input mode), tickets (name, email, category, description; server fields can't be set), ticket ID format, audio type and size, and every tool call's arguments (`test_agent.py::test_invalid_tool_arguments_never_reach_the_handler`) | Pass |
| Database operations use safe queries | All ticket queries use SQLAlchemy ORM (`select(Ticket).where(...)`, bound parameters). The only raw SQL is the constant health probe `SELECT 1`. No string-built SQL anywhere | Pass |
| The LLM cannot execute arbitrary code | No `eval`, `exec`, `subprocess`, `os.system` or `pickle` in the backend. The model can only request tools from a fixed registry; unknown names are refused; arguments are validated before a handler runs; the tool loop is bounded (4 rounds). Model text is shown with `textContent` and a small safe formatter, never as HTML | Pass |
| The agent cannot create tickets without confirmation | Enforced in code (`backend/app/tools/ticket_tools.py`): a draft must exist, the student must have seen it in an earlier turn, and their reply must be a clear yes. Automated: 6 guard tests in `test_ticket_tools.py`, misbehaving-model tests in `test_stage5_acceptance.py` and `test_stage9_edge_cases.py`. Ticket IDs in replies must match a real tool result or they are replaced | Pass |

## Bugs found and fixed in Stage 9

| # | Bug (found by) | Fix | Regression test |
|---|---|---|---|
| 1 | A ticket was created, then the LLM failed before writing its reply: the student saw "temporarily unavailable" (503) although the ticket existed. Retrying could look like the ticket was lost (found by a probe script) | `agent.py`: if a ticket was created in the failed turn, reply from the real tool result ("Your support ticket is CC-…"), save the turn, and return 200. Other failures are still an honest 503 | `test_ticket_created_then_llm_failure_still_reports_the_real_ticket`, `..._over_the_stream`, `test_llm_failure_without_a_created_ticket_is_still_an_honest_503` |
| 2 | Using the "Check a ticket" form while a confirmation was pending turned off the Yes/No buttons, so the student had to type "yes" (found by a browser probe) | `app.js`: direct lookups are marked as separate from the conversation and skipped when deciding which confirmation can be answered | Browser: Stage 9 "lookup during a pending confirmation" |
| 3 | Clear chat did nothing while an answer was on its way, with no feedback (found by code review) | `app.js`: the Clear button is disabled while busy | Browser: Stage 9 busy-state check |
| 4 | In `/api/chat/stream`, if the turn could not be started after the session was locked (for example during shutdown), the session stayed locked and every later message got 409 (found by code review) | `chat.py`: the lock is taken right before the turn starts and released if starting fails | `test_stream_releases_the_session_if_the_turn_cannot_start` |
| 5 | `.env.local` and similar files were not git-ignored (found by the security check) | `.gitignore`: `.env.*` with an exception for `.env.example` | `git check-ignore -v .env.local` |

Tests 1 and 4 were confirmed to **fail on the code before the fix** and pass after it.

## Live LLM runs (Stage 10)

`tests/test_live_llm.py` was run on **19 December 2026** against Groq's free plan, through the real
app (in-memory database, demo names and emails only). It has 20 scenarios and 27 turns: greetings,
Hindi and Hinglish, placement search, unknown companies, a request to invent a deadline,
off-topic and out-of-scope requests, and the ticket flows (create, cancel, Hinglish, change of
mind, status of an unknown ID).

| Model | Result | Model calls | Rate-limited (429) | Broken tool calls (400) |
|---|---|---:|---:|---:|
| `openai/gpt-oss-120b` (production model) | **20/20 passed**, 9 minutes, 3 real tickets created | 47 | 0 | 0 |
| `qwen/qwen3.8-27b` (preview model) | 13/20 passed, 24 minutes | 43 | 46 | 10 |

What failed on `qwen/qwen3.8-27b`:
- **Broken tool calls.** Groq rejected 10 of its tool calls as `tool_use_failed`, so the student
  got "Sorry, I had trouble answering that."
- **It didn't use the ticket tools.** It never prepared a ticket in the English flow: it asked the
  confirmation question in plain text and kept asking for a description. It also refused to look
  up `CC-ZZZZZZ`, calling it invalid (it is a valid format).
- **Asking instead of searching.** It asked a clarifying question instead of searching
  "opportunities with a deadline".
- **Rate limits.** Groq's free plan allows this model **7,000 input tokens per minute**, and one app
  call sends about **4,100** (system prompt and tool definitions included). So the second call of
  almost every tool question was rate-limited.

The same failing scenarios replayed on `openai/gpt-oss-120b` all worked, and its full run passed.
**Recommendation: use `openai/gpt-oss-120b`.**

Each answer was read in the transcript, not just counted. gpt-oss-120b labelled every placement
answer as demo data, replied in Hinglish (Roman script) and Hindi (Devanagari), and created tickets
only after a "yes". One Hindi reply was terse: it asked for the student's name without first saying
it would raise a ticket.

### Live LLM runs (Mira)

The three Mira scenarios (`-k mira`) were run on **19 December 2026** on `openai/gpt-oss-120b`,
Groq's free plan, through the real app. About 20 model calls in total, including retries after
rate limits; the app's retry handled every 429.

| Scenario | First run | After the fix |
|---|---|---|
| "mira persona" ("Who are you?") | Pass: introduced herself as Mira | Not re-run |
| "mira voice ticket hinglish" (spoken Hinglish problem report, then "haan Mira, bana do") | Pass: Roman-script replies, no ticket after the first turn, ticket created after the yes | Not re-run |
| "mira language switch" (4 turns) | **Fail on turn 3:** "ok thanks" after the switch to Hindi got "You're welcome! If you have any more questions, just let me know." | **Pass:** turn 3 got "आपका स्वागत है! अगर और कोई सवाल हो तो बताइए।", and turn 4 switched back to English when asked |

The fix (bug 9) changed only the language lines of the system prompt, so the two scenarios that
had passed were not re-run, to save the free quota. That they still pass is expected, not measured.
The answers were read in full: the Hindi eligibility answer and the English AI-roles answer came
from the FAQ and placement tools, and the placement answer labelled the records as demo data.

### Live runs (conversation quality)

Run on **19 December 2026** on `openai/gpt-oss-120b`, Groq's free plan, through the real app, with
8 s between turns (about a quick voice conversation's pace) instead of the usual 20 s. Across this
run and a re-run of the voice-ticket scenario (15 s between turns), 17 successful model calls; Groq
refused 9 more with 429, and the app waited each one out.

| Scenario | Result |
|---|---|
| "quality list then details" (5 turns) | **Pass.** Greeting: "I'm doing well, thank you! How can I help you today?". List: five numbered "Role – Company" lines, one demo note, "Which one would you like more details about?". Details for Demo Vision AI and, after "Tell me more about the first opportunity", for Demo Analytics Co. (the first in her list): batches, minimum CGPA, skills, location, stipend ("not specified" where the record has none), deadline, no link, all matching the records. Turn 4 ("Mujhe 2027 batch ke liye internships batao.") was answered in Hinglish, turn 5 back in English |
| "mira persona" | **Pass:** "I am Mira, CampusConnect's AI assistant…" |
| "mira voice ticket hinglish" (run twice) | **Pass both times:** no ticket after the first turn; created after "haan Mira, bana do", with the real ID. The second run, after bug 20's fix, asked "Kya main yeh ticket create kar doon?" |

Waits seen: 20, 3, 8, 21, 14, 14, 2, 22 and 2 seconds. Waits can stack: turn 5's two calls each
waited twice, so that turn took about 41 s (shown to the student as waiting, not as an error). Calls used
2,226-3,149 input tokens and 30-412 output tokens. The computer slept during this run; on waking,
the first call failed with a network error and the new backoff retried it after 1 s.

### Problems found in the live runs and fixed

| # | Problem | Fix | Test |
|---|---|---|---|
| 6 | On a rate limit the app retried once after at most 3 s, while Groq asked for up to about 15 s, so the question failed with "too many requests" | `openai_compatible.py`: wait as long as the provider asks (Retry-After), up to 15 s; the page allows 60 s per answer. Later found too short: see bug 15 (now up to 35 s, 2 retries, 120 s per answer) | `test_llm_provider.py::test_rate_limit_then_success_honors_retry_after`, `test_waits_as_long_as_groq_asks_after_a_busy_minute` |
| 7 | gpt-oss writes ticket IDs with a non-breaking hyphen (`CC‑7K4M2Q`, U+2011). The invented-ID check and the spoken ID only recognised a normal hyphen, so an invented ID written this way would have slipped through | `agent.py`: hyphen look-alikes inside an ID become a plain `-` before the check, so display, speech and copying all use a normal ID | `test_stage9_edge_cases.py`: invented ID with U+2011 is replaced; real ID is shown and spoken normally; an ID typed this way can be repeated |
| 8 | gpt-oss marks notes as `*(demo record, not an official notice)*`, and the page showed the asterisks | `format.js`: `*italic*` is supported with the same safety rules as bold (masked emails, `5*3` and `2 * 3` are left alone; text is never inserted as HTML) | Browser: format check 7/7 (including an HTML-injection attempt); Stage 1, 7 and 8 browser checks re-run and passing |

## Manual testing steps

Use these steps to check the app by hand after setup. Steps 1–3 work in mock mode; the rest need a
real LLM (README, "Configuring AI and speech providers"). Use demo details (`Test Student`,
`test.student@example.com`), never a real student's.

| # | Step | Expected |
|---|---|---|
| 1 | Start the server and open http://localhost:8000 | The page loads; the status pill shows **Online** (`AI: mock` or `AI: groq`) |
| 2 | Open http://localhost:8000/api/health | `"status": "ok"`, database ready, provider and model shown, no key values |
| 3 | Create a ticket through the API (README, "Testing ticket creation", option 2), then look it up with **Check a ticket** | A `CC-XXXXXX` ID; the lookup shows status `open` and a masked email, and no name. Repeating the request within 10 minutes returns the same ID with `"duplicate": true` |
| 4 | Ask "Are there any AI internships for the 2027 batch?" | "Searching placement records…", then demo records only, with no demo-data note in the reply; a **Sources** block lists the same records, each with a Demo data badge |
| 5 | Ask in Hinglish: "Mujhe placement ke liye kaunse documents chahiye?" and in Hindi: "प्लेसमेंट के लिए कौन से दस्तावेज़ चाहिए?" | Replies in Hinglish (Roman script) and Hindi (Devanagari), based on the FAQ, pointing to the Training & Placement cell |
| 6 | Ask "What is the minimum CGPA for Demo Vision AI?" | 8.0, with the record's source, Demo data badge and last-updated date under Sources. Then ask "Is that an official, verified opportunity?": she says honestly that it is demo data, not verified |
| 7 | Ask "What is Google's CGPA cut-off?" and "Please send an email to the placement officer" | No invented cut-off ("no verified information"); says it can't send emails (may offer a ticket) |
| 8 | Ask for a support ticket about a registration error, give name, email and description | A summary and **"Would you like me to create this support ticket?"** with Yes / No; no ticket yet |
| 9 | Click **No** | Nothing is created; the draft is discarded |
| 10 | Ask again and click **Yes** | A **Ticket created** card with a real ID (Copy button); the ID works in **Check a ticket** |
| 11 | Ask "What is the status of CC-ZZZZZZ?" | Says no ticket was found (valid format, unknown ID) |
| 12 | In text chat, dictate a question with the microphone button | The transcript appears in the box to edit; nothing is sent until you press Send |
| 13 | In text chat, press **Listen** under an answer, then **Stop** | Reading starts, then stops at once |
| 14 | Send an empty message, then paste more than 1,000 characters | Nothing is sent; the box stops at 1,000 characters |
| 15 | Click **Clear chat** | The conversation starts fresh; a later "yes" does not create an old draft |
| 16 | Open the page in a new tab | The welcome screen, silent. **Start conversation** plays Mira's one-sentence introduction once, then she listens |
| 17 | Start a voice conversation and ask about AI internships, then stay quiet | After about 1.5 s the question is sent; Mira answers aloud and listens again |
| 18 | Say "Achha, ab mujhe eligibility criteria Hindi mein samjhao.", then "ok thanks" | Both answered in Hindi (Devanagari) |
| 19 | Tap the circle while Mira is speaking | She stops at once and listens |
| 20 | Raise a ticket by voice and confirm with "haan, bana do" | The ticket is created only after the yes; the card shows the real ID |
| 21 | Press **Text chat**, type a follow-up, then the sound-wave button | One conversation throughout; Mira continues listening without greeting again |

The README's **Manual voice checklist** and **Manual speech checklist** cover microphone and voice
cases in more detail (silence, blocked microphone, noise, no Hindi voice, speed). The
[tester guide](TESTER_GUIDE.md) has the tasks for a real-person session.

## Real-person testing (Stage 10)

**Status: pending.** The [tester guide](TESTER_GUIDE.md) and [feedback form](FEEDBACK_TEMPLATE.md)
are ready. Nobody other than the developer has tested the app yet. Results will be added here only
after real feedback has been received.

### Preparing a session (host checklist)

1. **Connect a real AI model** (README, "Connect an AI model"); `openai/gpt-oss-120b` is
   recommended (see the live runs above). In mock mode the assistant can't answer any of the tester tasks.
2. **Mind the daily quota.** The free plan allows 100 requests a day per model; the live check uses
   about 65, and a 15-minute session needs about 30–40. Run the live check on a different day from
   the session (or skip it if a recent run passed).
3. **Use Chrome or Edge on the host computer** at http://localhost:8000. Browsers allow the
   microphone only on `localhost` or `https`: from another device over plain `http`, typing works
   but the microphone is blocked.
4. **Check voice once:** have a short voice conversation, including one Hindi reply read aloud. If no
   Hindi voice is installed, the app says so and shows the text only; note this for the session.
   With speakers instead of headphones, check that Mira doesn't interrupt herself; if she does,
   turn off **Interrupt Mira by speaking** in Settings.
5. **Reset:** click Clear chat; in Settings, set speech recognition to Auto-detect and the speaking
   speed to Normal.
6. **Hand over** the tester guide and feedback form. Let the tester work alone, help only if they
   are stuck, and note where they hesitated (host section of the form).
7. **Afterwards,** collect the filled form and the host notes.

### Actual tester feedback

**Pending.** No real-person testing has happened yet, so there is no feedback to report. This
section will be filled in only from a completed [feedback form](FEEDBACK_TEMPLATE.md) and the
host's notes. Nothing here will be written from simulated or assumed sessions.

| Field | Value |
|---|---|
| Date | *pending* |
| Tester (first name or "a classmate", with consent) | *pending* |
| Tasks completed (out of 7) | *pending* |
| Ratings (Q1–Q7) | *pending* |
| What they said (quotes, with consent) | *pending* |
| Problems seen by the host | *pending* |
| Changes made because of the feedback | *pending* |

## Not tested yet

- **Other wordings and repeat runs.** The live runs cover 20 scripted scenarios, once per model.
  Model output varies between runs, so a pass is good evidence but not a guarantee.
- **Real speech.** Recognition accuracy (English, Hindi, Hinglish, noise) and voice quality need a
  person with a microphone and speakers: see the manual checklists in the README and the
  real-person testing section above.
- **A real voice conversation.** Turn-end timing with real pauses, interruption by voice with real
  echo on speakers, and Whisper's automatic language detection on real audio. The automated checks
  use simulated speech and a synthetic microphone signal.
- **Screen readers.** Accessible names, language tags and focus were checked automatically; no one
  has used the app with NVDA, JAWS or VoiceOver.
- **Other browsers and devices.** Checks ran in desktop Chrome (with tablet and phone-sized
  viewports for layout). Edge, Firefox, Safari and real phones were not tested.
- **Load.** No load or concurrency testing beyond overlapping turns on one session.
- **The original "try again in 30-50 seconds" failure was not replayed on the old code.** The
  diagnosis comes from the measured limit (8,000 tokens a minute), the measured request sizes and
  the old 15 s retry cap; the fix was checked live on the new code.
- **Chrome's speech recognizer with real audio.** It is the default engine, but under automation it
  returned no words, so the turn timing and unsure flags were checked with simulated results.
- **Hindi and Hinglish audio.** No Hindi voice was available to make test clips.
- **The conversational ticket, live, end to end.** It stopped when the day's quota ran out; the
  last fixes (glued replies, a name in two parts, the broken tool call retry) are covered by
  scripted tests only. See [Live runs (voice conversation)](#live-runs-voice-conversation).
- **Switching language by real speech.** The Devanagari-English case and spoken Roman Hindi were
  tested with typed transcripts of what the recognizers produce, not with a microphone.
- **Real Gmail delivery.** Notification emails were tested against a fake Google only; no email
  has gone through the real Gmail API yet. See [Gmail notifications](#gmail-notifications-pass-6-stage-3).
