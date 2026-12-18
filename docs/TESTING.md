# Testing CampusConnect

This document explains how CampusConnect is tested. It covers:
- the test cases and their actual results;
- the manual testing steps;
- real-person testing and tester feedback (still pending);
- what has **not** been tested yet.

Known gaps are listed in [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

Results below are from **19 December 2026**, Windows 11, Python 3.14, Chrome (headless).

## Summary

| Layer | What it covers | Result |
|---|---|---|
| Automated tests (`pytest`) | Services, API, agent loop, tools, confirmation guard, speech text, edge cases | **396 passed**, 20 skipped (the live-LLM scenarios, which run only on request) |
| Data validation (`scripts/validate_data.py`) | Placement records and FAQs are well formed and labelled | OK: 8 demo records, 10 FAQs, 0 marked verified |
| Browser checks (Chrome via Playwright) | The real page against the real backend, with simulated LLM and speech | 13 runs, **all applicable checks passed** (table below) |
| Live LLM scenarios | The real model's behaviour (wording, refusing to invent, tool choice) | Run on 19 Dec 2026 on Groq's free plan: `openai/gpt-oss-120b` **20/20**, `qwen/qwen3.8-27b` 13/20 ([details](#live-llm-runs-stage-10)) |
| Real microphone and speakers | Recognition accuracy and voice quality | **Not run yet**: needs a person (Stage 10) |
| Real-person test | Another student completes the tester tasks and gives feedback | **Pending**: guide and feedback form are ready ([below](#real-person-testing-stage-10)) |

## How to run the tests

```powershell
# All automated tests (about 5 seconds; no API key, no network, never touches data/campusconnect.db)
.venv\Scripts\python -m pytest

# Only the Stage 9 edge cases
.venv\Scripts\python -m pytest tests/test_stage9_edge_cases.py -v

# Check the knowledge files
.venv\Scripts\python scripts/validate_data.py

# Optional: live conversations with the real model in .env (about 55 API calls; it paces itself for
# free-tier limits and takes about 10 minutes).
# Prints every conversation so a person can read the replies.
$env:RUN_LIVE_LLM = "1"; .venv\Scripts\python -m pytest tests/test_live_llm.py -s; Remove-Item Env:RUN_LIVE_LLM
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

### Test files

| File | Tests | Focus |
|---|---:|---|
| `test_tickets.py` | 59 | Ticket validation, lookup, ID format, duplicates, database errors, persistence, privacy |
| `test_confirmation.py` | 40 | The yes / no / unclear classifier in English, Hindi and Hinglish |
| `test_stt.py` | 37 | Whisper client, `/api/stt` validation and errors, voice input mode |
| `test_placement_service.py` | 32 | Placement search filters, deadlines, demo-data labels |
| `test_speech_text.py` | 29 | Turning a reply into speakable text (IDs, dates, links, Hindi punctuation) |
| `test_ticket_tools.py` | 24 | Prepare / create / cancel / status tools and the confirmation guard |
| `test_llm_provider.py` | 23 | Request format, tool-call parsing, retries, error mapping, key never logged |
| `test_knowledge_tools.py` | 21 | Placement and FAQ tools as the LLM sees them |
| `test_agent.py` | 17 | Agent loop: tool rounds, validation, unknown tools, bounded loop, history |
| `test_stage5_acceptance.py` | 17 | Stage 5 acceptance list, end to end over several turns |
| `test_stage9_edge_cases.py` | 18 | Stage 9 bugs and edge cases, plus the ID-hyphen fix from the live runs |
| `test_chat_api.py` | 13 | `/api/chat`: languages, memory, friendly 503s, 409 for overlapping turns |
| `test_language.py` | 12 | English / Hindi / Hinglish detection |
| `test_stage4_acceptance.py` | 11 | Stage 4 placement questions |
| `test_faq_service.py` | 10 | FAQ search |
| `test_chat_stream.py` | 9 | `/api/chat/stream` progress lines, errors, session lock |
| `test_chat_mock.py` | 8 | Mock mode and request validation (empty, too long, bad session ID) |
| `test_session_store.py` | 6 | Session expiry, eviction, concurrent turns, history trimming |
| `test_frontend_and_errors.py` | 5 | Static files and JSON error shapes |
| `test_health.py` | 3 | Health endpoint, no keys exposed, missing-key warning |
| `test_validate_data_script.py` | 2 | The data validation script |
| `test_live_llm.py` | 20 | Live scenarios (skipped unless `RUN_LIVE_LLM=1`) |

### Browser checks

The browser checks drive the real page in headless Chrome with Playwright against the real
FastAPI app. The LLM is simulated by a small local server with fixed rules (or a closed port / a
server that always answers 401), speech recognition by a scripted stub or Chrome's fake
microphone playing a WAV file, and speech synthesis by a recorder that plays nothing. They prove
the page handles every state correctly; they do **not** measure the quality of a real model,
recogniser or voice.

These scripts were run locally during development and are **not committed** to the repository
(they need a Node.js setup that the app itself does not). The journeys can be repeated by hand
with the manual checklists in the README.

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
| Confirmation before actions | Automated: `test_confirmation.py` (40), `test_ticket_tools.py` guard tests, `test_stage5_acceptance.py::test_model_creating_without_asking_is_refused`. Browser: Stage 5 | Pass |
| Speech recognition | Automated: `test_stt.py` (37). Browser: Stage 6 both engines (simulated speech) | Pass (real accuracy: not tested, see limitations) |
| Speech output | Automated: `test_speech_text.py` (29). Browser: Stage 7 | Pass (real voice quality: not tested) |
| Conversation history | Automated: `test_chat_api.py::test_context_is_kept_per_session`, `test_agent.py::test_conversation_context_is_sent_on_the_next_turn`, `test_session_store.py`. Browser: Stage 3 (history grows, Clear resets it) | Pass |
| Frontend/backend communication | Automated: `test_frontend_and_errors.py`, `test_chat_stream.py`. Browser: every run (the page uses `/api/chat/stream`, `/api/tickets`, `/api/stt`, `/api/health`) | Pass |

### Edge cases

| Item | How it is tested | Result |
|---|---|---|
| Invalid API key | Automated: `test_llm_provider.py::test_permanent_errors_are_not_retried`, `test_chat_api.py::test_provider_failures_become_friendly_503s`. Browser: Stage 9 invalid key ("could not sign in to its provider", no key or URL shown, retry works) | Pass. Not tried against the real Groq endpoint |
| LLM provider unavailable | Automated: `test_llm_provider.py::test_temporary_errors_fail_after_one_retry`, `test_chat_stream.py::test_provider_failure_becomes_an_error_line_and_frees_the_session`. Browser: Stage 9 provider down | Pass |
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

### Problems found in the live runs and fixed

| # | Problem | Fix | Test |
|---|---|---|---|
| 6 | On a rate limit the app retried once after at most 3 s, while Groq asked for up to about 15 s, so the question failed with "too many requests" | `openai_compatible.py`: wait as long as the provider asks (Retry-After), up to 15 s; the page allows 60 s per answer | `test_llm_provider.py::test_retry_after_is_capped`. The gpt-oss run had no rate limits, so it did not exercise this path |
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
| 4 | Ask "Are there any AI internships for the 2027 batch?" | "Searching placement records…", then demo records only, labelled demo data; a **Sources** block lists the same records |
| 5 | Ask in Hinglish: "Mujhe placement ke liye kaunse documents chahiye?" and in Hindi: "प्लेसमेंट के लिए कौन से दस्तावेज़ चाहिए?" | Replies in Hinglish (Roman script) and Hindi (Devanagari), based on the FAQ, pointing to the Training & Placement cell |
| 6 | Ask "What is the minimum CGPA for Demo Vision AI?" | 8.0, labelled demo data, with the record's source and last-updated date under Sources |
| 7 | Ask "What is Google's CGPA cut-off?" and "Please send an email to the placement officer" | No invented cut-off ("no verified information"); says it can't send emails (may offer a ticket) |
| 8 | Ask for a support ticket about a registration error, give name, email and description | A summary and **"Would you like me to create this support ticket?"** with Yes / No; no ticket yet |
| 9 | Click **No** | Nothing is created; the draft is discarded |
| 10 | Ask again and click **Yes** | A **Ticket created** card with a real ID (Copy button); the ID works in **Check a ticket** |
| 11 | Ask "What is the status of CC-ZZZZZZ?" | Says no ticket was found (valid format, unknown ID) |
| 12 | Speak a question (mic button), with English, then Hinglish selected | The transcript appears in the box to edit; nothing is sent until you press Send |
| 13 | Let an answer be read aloud; press **Stop**, then **Listen** | Speech stops at once and replays from the start |
| 14 | Send an empty message, then paste more than 1,000 characters | Nothing is sent; the box stops at 1,000 characters |
| 15 | Click **Clear chat** | The conversation starts fresh; a later "yes" does not create an old draft |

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
   about 55, and a 15-minute session needs about 30–40. Run the live check on a different day from
   the session (or skip it if a recent run passed).
3. **Use Chrome or Edge on the host computer** at http://localhost:8000. Browsers allow the
   microphone only on `localhost` or `https`: from another device over plain `http`, typing works
   but the microphone is blocked.
4. **Check voice once:** ask one question by speaking, and get a Hindi reply read aloud. If no Hindi
   voice is installed, the app says so and shows the text only; note this for the session.
5. **Reset:** click Clear chat, turn voice replies on, set reply speed to Normal.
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
- **Other browsers and devices.** Checks ran in desktop Chrome (with a mobile-sized viewport for
  layout). Edge, Firefox, Safari and real phones were not tested.
- **Load.** No load or concurrency testing beyond overlapping turns on one session.
