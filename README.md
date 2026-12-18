# CampusConnect: AI Campus Helpdesk Voice Agent

CampusConnect is a multilingual (English, Hindi, Hinglish) voice assistant for college students.
It answers placement questions from a curated knowledge base, raises support tickets after the
student confirms them, and speaks its answers back.

> **Status: complete prototype.** All features are built and tested: 396 automated tests, browser
> checks, and 20 live scenarios on Groq's `openai/gpt-oss-120b` (20/20). **Testing by another real
> person is still pending.** All placement data is **demo data**: the companies are fictional.
> Without an API key, the app runs in **mock mode**.

**Documentation:**
[Architecture](docs/ARCHITECTURE.md) ·
[Testing](docs/TESTING.md) ·
[Known limitations](docs/KNOWN_LIMITATIONS.md) ·
[Demo script](docs/DEMO_SCRIPT.md) ·
[Interview preparation](docs/INTERVIEW_PREPARATION.md) ·
[Submission note](docs/ASSIGNMENT_SUBMISSION.md) ·
[Tester guide](docs/TESTER_GUIDE.md)

## Contents

- [Project overview](#project-overview)
- [Problem statement](#problem-statement)
- [Features](#features)
- [Technology stack](#technology-stack)
- [Architecture](#architecture)
- [Folder structure](#folder-structure)
- [Installation](#installation)
- [Environment setup](#environment-setup)
- [Running the backend](#running-the-backend)
- [Running the frontend](#running-the-frontend)
- [Configuring AI and speech providers](#configuring-ai-and-speech-providers)
- [Adding placement records](#adding-placement-records)
- [Testing ticket creation](#testing-ticket-creation)
- [API endpoints](#api-endpoints)
- [Running the tests](#running-the-tests)
- [Known limitations](#known-limitations)
- [Using the app](#using-the-app)
- [Voice input (speech-to-text)](#voice-input-speech-to-text)
- [Spoken replies (text-to-speech)](#spoken-replies-text-to-speech)
- [Data notice](#data-notice)

## Project overview

A student opens CampusConnect in the browser and asks a question by speaking or typing, for
example "2027 batch ke liye AI wali internship batao". An LLM agent then:

1. searches the placement records through a validated tool;
2. answers in the student's language, showing the records it used and saying they are demo data;
3. reads the answer aloud.

If the student has a problem, such as an error on the placement registration page, the agent
collects their details, reads them back and asks for confirmation. It creates a support ticket
only after a clear yes. That check is enforced in code. The student gets a ticket ID they can look
up later.

## Problem statement

Placement information at college is scattered across PDFs, notice boards and WhatsApp groups, so
students miss or misread eligibility rules and deadlines. Many students are more comfortable asking
in Hindi or Hinglish than in formal English. When something goes wrong, such as a registration
error, there is often no simple way to report it and follow it up.

CampusConnect gives students one place to ask, in their own language, by voice or text. It is
honest about what it does and does not know.

## Features

| Feature | How it works |
|---|---|
| Voice input | Browser speech recognition (default) or Groq Whisper (optional). The transcript goes into the box to check and edit before sending |
| Multilingual | English, Hindi (Devanagari) and Hinglish (Roman script). The reply language follows the student's message |
| AI conversation | Groq or Gemini through their OpenAI-compatible APIs, with conversation memory per browser session |
| Placement retrieval | Structured, filtered search over validated JSON records, using tools. No vector database |
| Safe information | The model must answer from tool results. Every record is labelled verified or **DEMO DATA**. Unknown facts get "no verified information" |
| Tool calling | 7 registered tools. Arguments are validated with Pydantic, unknown tools are refused, and the loop is limited to 4 rounds |
| Ticket creation | Stored in SQLite through the SQLAlchemy ORM. IDs look like `CC-7K4M2Q`. Repeats within 10 minutes are caught as duplicates |
| User confirmation | Enforced in code: a draft, an earlier turn and a clear yes (word lists for English, Hindi and Hinglish) |
| Ticket lookup | Through the agent, or directly with the **Check a ticket** form (no AI involved). The name is never shown and the email is masked |
| Spoken output | Browser speech synthesis, reading a speech-ready copy of each reply prepared by the server |
| Text fallback | Text is always shown first. Typing always works. Without speech support, the voice controls explain why they are off |
| Error handling | Friendly messages for provider, rate-limit, microphone, network and database failures. No keys or stack traces reach the page |
| Live progress | The page shows the real step ("Searching placement records…", "Creating your support ticket…") as the server reports it |
| Responsive UI | Works on desktop and phone-sized screens, with keyboard shortcuts (Enter, Shift + Enter, Esc) |

## Technology stack

| Layer | Choice |
|---|---|
| Backend | Python 3.14, FastAPI, Pydantic v2, pydantic-settings |
| Database | SQLite through SQLAlchemy 2 (ORM only) |
| LLM | Groq (`openai/gpt-oss-120b` recommended) or Gemini, through one httpx client for OpenAI-compatible APIs; mock mode without a key |
| Speech-to-text | Web Speech API in the browser, or Groq Whisper through `/api/stt` |
| Text-to-speech | The browser's `speechSynthesis` |
| Frontend | Plain HTML, CSS and JavaScript modules, served by FastAPI (no build step) |
| Tests | pytest with a scripted fake LLM and a mock HTTP transport; optional live-LLM scenarios |

## Architecture

```mermaid
flowchart LR
    B["Browser<br/>chat page, mic, speech"] -- "HTTP (JSON / NDJSON)" --> API["FastAPI routes"]
    API --> AG["Agent loop"]
    AG <--> LLM["LLM provider<br/>(Groq / Gemini)"]
    AG --> REG["Tool registry<br/>(validation)"]
    REG --> KN["Placement + FAQ tools"] --> J[("JSON files<br/>DEMO DATA")]
    REG --> TK["Ticket tools<br/>(confirmation guard)"] --> DB[("SQLite")]
    AG <--> S["Session store<br/>(memory)"]
```

- The page and the API come from the same FastAPI server.
- Each chat message goes to `POST /api/chat/stream`. The agent sends the conversation and the tool
  schemas to the LLM.
- When the LLM asks for a tool, the registry validates the call and runs it. The result goes back
  to the LLM, which writes the answer.
- The reply comes back with a speakable copy (`speech_text`) and the tool events. The page builds
  the sources list and ticket cards from those events.

See **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for the full design, with diagrams of a chat
turn, placement retrieval, ticket confirmation and the speech flow.

## Folder structure

```text
backend/
  requirements.txt       runtime dependencies
  requirements-dev.txt   runtime + test dependencies
  app/
    main.py      app factory: settings, database, tools, error handlers, routers, static frontend
    api/         HTTP routes: health, chat (+ stream), stt, tickets, placements, faqs
    core/        configuration (.env), error handling, logging, privacy helpers
    database/    SQLAlchemy engine, session, table creation
    models/      ORM model (Ticket)
    prompts/     system prompt, knowledge rules, ticket rules (markdown)
    schemas/     Pydantic request/response models
    services/    agent loop, LLM providers (llm/), session memory, language detection,
                 ticket service, confirmation check, placement and FAQ search, JSON data loader,
                 Whisper client (stt.py), speakable copy of replies (speech_text.py)
    tools/       tool registry, knowledge tools, ticket tools (the only actions the LLM can request)
frontend/
  index.html     the page (served at /)
  css/style.css
  js/            app.js page controller · api.js server calls (incl. the progress stream) ·
                 cards.js ticket cards and sources · format.js safe formatting of answers ·
                 stt.js microphone and speech recognition · tts.js spoken replies
data/            placement_records.json and faqs.json (DEMO DATA); campusconnect.db is created
                 here at runtime (git-ignored)
scripts/         validate_data.py: check the knowledge files
tests/           pytest suite (fakes.py holds the scripted fake LLM)
docs/            architecture, testing, limitations, demo script, interview prep, submission
                 note, tester guide and feedback form
.env.example     every setting, with comments (copy to .env)
```

## Installation

You need **Python 3.14**. The dependencies in `backend/requirements*.txt` are pinned to versions
verified on 3.14; other Python versions have not been tested. Git is optional (you can download the
ZIP instead), and Node.js is not needed.

Windows (PowerShell), from the project folder:

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
```

macOS or Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
```

`requirements-dev.txt` includes pytest. For running the app only, `backend/requirements.txt` is
enough.

## Environment setup

```powershell
Copy-Item .env.example .env      # macOS/Linux: cp .env.example .env
```

The defaults run in **mock mode**, which needs no API key: the page works and replies are
placeholders. To get real answers, see
[Configuring AI and speech providers](#configuring-ai-and-speech-providers).

`.env` is git-ignored (so are `.env.*` files other than `.env.example`), so **never commit API
keys**. Real environment variables override `.env`.

| Variable | Values | Default |
|----------|--------|---------|
| `LLM_PROVIDER` | `mock`, `groq`, `gemini` | `mock` |
| `LLM_MODEL` | a tool-calling model from your provider | *(empty)* |
| `GROQ_API_KEY` / `GEMINI_API_KEY` | your key | *(empty)* |
| `LLM_TEMPERATURE` / `LLM_MAX_TOKENS` / `LLM_TIMEOUT_SECONDS` | tuning | `0.2` / `1024` / `20` |
| `LLM_BASE_URL` | override the provider's API URL (normally blank) | *(empty)* |
| `STT_PROVIDER` | `browser`, `groq_whisper` | `browser` |
| `STT_MODEL` | `whisper-large-v3` or `whisper-large-v3-turbo` | `whisper-large-v3` |
| `STT_TIMEOUT_SECONDS` / `STT_BASE_URL` | Whisper tuning / endpoint override | `30` / Groq's endpoint |
| `DATABASE_URL` | SQLAlchemy URL | `data/campusconnect.db` |
| `ALLOWED_EMAIL_DOMAINS` | comma-separated domains for ticket emails | *(empty = any)* |
| `PLACEMENT_DATA_FILE` / `FAQ_DATA_FILE` | path to a JSON file | `data/placement_records.json` / `data/faqs.json` |
| `APP_ENV` / `LOG_LEVEL` | `development`, `test`, `production` / `DEBUG`…`ERROR` | `development` / `INFO` |

## Running the backend

```powershell
.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --reload
```

On macOS or Linux, use `.venv/bin/python` instead of `.venv\Scripts\python`.

- The server listens on http://localhost:8000. Add `--port 8001` to use another port.
- On startup it creates the SQLite database and loads the knowledge files. The log shows the
  provider, the model and whether it is ready (never the key).
- Health check: http://localhost:8000/api/health
- Interactive API docs (Swagger UI): http://localhost:8000/docs

## Running the frontend

There is nothing separate to start or build: **the backend serves the frontend.** With the server
running, open **http://localhost:8000** in Chrome or Edge.

Don't open `frontend/index.html` directly from disk. The page calls the API on the same server,
and browsers only allow the microphone on `localhost` or `https`.

## Configuring AI and speech providers

### AI model (LLM)

| Provider | Free tier | What you need |
|---|---|---|
| `mock` (default) | n/a, nothing is called | Nothing. Placeholder replies, no placement facts |
| `groq` | Yes, rate-limited (see below) | A key from https://console.groq.com/keys |
| `gemini` | Yes, rate-limited | A key from Google AI Studio |

1. Create a key. Groq's free plan needs no card.
2. In `.env`, set:
   ```
   LLM_PROVIDER=groq
   LLM_MODEL=openai/gpt-oss-120b
   GROQ_API_KEY=your-key-here
   ```
   Copy the model name exactly from your provider's current model list.
3. Restart the server. The status pill shows `Online · AI: groq`, and `/api/health` shows
   `"ready": true`.

**Which model.** On the same 20 live scenarios, `openai/gpt-oss-120b` passed 20/20 and the preview
model `qwen/qwen3.8-27b` passed 13/20, with broken tool calls and tickets never prepared. Groq
retired `llama-3.3-70b-versatile` in August 2026. Gemini support uses the same code path but has
not been tested against the real Gemini API.

**Free-tier limits.** Groq's free plan allows about 100 requests a day per model, plus a limit on
tokens per minute, shared by your whole Groq organization. Every model call sends the system
prompt and tool definitions (about **4,100 input tokens**), and a question that uses a tool needs
two calls. When a rate limit is hit, the app waits as long as the provider asks, up to 15 seconds,
and tries once more. If it is still limited, the student sees "too many requests, please wait a
few seconds".

**Optional live check.** This makes about 55 real API calls and prints each conversation, the tools
used and any ticket awaiting confirmation. It pauses between turns to stay within free-tier limits,
so it takes about 10 minutes; set `LIVE_LLM_PAUSE_SECONDS=0` on a paid plan:

```powershell
$env:RUN_LIVE_LLM = "1"; .venv\Scripts\python -m pytest tests/test_live_llm.py -s; Remove-Item Env:RUN_LIVE_LLM
```

### Speech providers

| | Speech-to-text | Text-to-speech |
|---|---|---|
| Default | `STT_PROVIDER=browser`: the browser's speech recognition (Chrome or Edge). No key | The browser's speech synthesis. No key, nothing to configure |
| Optional | `STT_PROVIDER=groq_whisper` plus `GROQ_API_KEY` (the same key as the LLM). Works in any browser that can record audio | n/a |

If Whisper is selected but has no key, the page falls back to the browser engine. Details are in
[Voice input](#voice-input-speech-to-text) and [Spoken replies](#spoken-replies-text-to-speech).

## Adding placement records

Placement records live in `data/placement_records.json` and FAQs in `data/faqs.json`. **All
shipped records are DEMO DATA** (fictional companies, `verified: false`).

1. Add a record to `data/placement_records.json`. These fields are required: `id`, `company`,
   `role`, `job_type`, `eligible_batches`, `source`, `last_updated` and `verified`. The others can
   be `null` or left out, and they are then reported as "not specified":

   ```json
   {
     "id": "acme-data-intern-2027",
     "company": "Acme Analytics",
     "role": "Data Analyst Intern",
     "job_type": "internship",
     "eligible_batches": ["2027"],
     "minimum_cgpa": 7.0,
     "required_skills": ["SQL", "Python"],
     "tags": ["data", "analytics"],
     "location": "Pune",
     "stipend_or_ctc": null,
     "deadline": "2027-02-15",
     "application_url": null,
     "source": "T&P cell notice no. 42, 15 Dec 2026",
     "last_updated": "2026-12-15",
     "verified": true,
     "notes": null
   }
   ```

   `job_type` is `internship` or `full_time`. Dates are `YYYY-MM-DD`. CGPA is on a 0–10 scale.

2. **Mark a record `verified: true` only if it comes from an official source**, and name that
   source. Validation rejects a verified record whose source mentions DEMO.
3. Check the file:
   ```powershell
   .venv\Scripts\python scripts\validate_data.py
   ```
4. No restart is needed. The server reloads the file on the next question. If an edit is invalid,
   the server logs the error and keeps serving the last valid version.

How a placement question is answered:

1. The LLM calls `search_placement_records` with English filters, for example
   `{"role_keywords": "AI", "job_type": "internship", "batch": "2027"}`.
2. The tool validates the filters and the placement service applies them exactly.
3. Matches come back with `source`, `last_updated`, `verified`, a `verification_label` and
   `deadline_status`. Missing values come back as "not specified".
4. The LLM answers only from those records. The page lists them under **Sources**.

The available filters are:
- company, role keywords, job type and batch;
- the student's CGPA, required skills and location;
- `verified_only`, `has_deadline` and `include_closed`.

Records whose deadline has passed are hidden unless `include_closed` is set. Role keywords match
whole words, so "AI" does not match "Chennai".

You can try a search without an API key:
http://localhost:8000/api/placements?role_keywords=AI&job_type=internship&batch=2027

## Testing ticket creation

Tickets are **application-level demo tickets**. They are stored in `data/campusconnect.db` and are
not sent to any college office. To reset them, stop the server and delete that file.

**1. Through the assistant** (needs a real LLM; mock mode does not call tools):

1. Say or type: "I have an issue with my placement registration. Can you raise a ticket?"
2. Give a name, an email and a short description of the problem. Use demo details such as
   `Test Student` / `test.student@example.com`.
3. The assistant reads back a summary and asks **"Would you like me to create this support
   ticket?"** A Yes / No card appears.
4. Click **Yes** (or say "yes" / "haan"). A **Ticket created** card shows the ID, such as
   `CC-7K4M2Q`. It is built from the database record.
5. Check the safety rules:
   - Answering **No** creates nothing.
   - "yes but change my email" is not taken as a yes.
   - Saying yes before any summary was shown creates nothing.
6. Look the ticket up with **Check a ticket** in the side panel, or ask "What is the status of
   CC-…?".

**2. Directly through the API** (works in mock mode). Use the Swagger UI at `/docs`, or PowerShell:

```powershell
$body = @{
  student_name = "Test Student"
  email        = "test.student@example.com"
  category     = "placement_registration"
  description  = "The placement registration page shows an error when I submit."
} | ConvertTo-Json
$ticket = Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/tickets -ContentType "application/json" -Body $body
$ticket.ticket_id                                                    # e.g. CC-7K4M2Q
Invoke-RestMethod "http://localhost:8000/api/tickets/$($ticket.ticket_id)"   # status, masked email, no name
```

Sending the same request again within 10 minutes returns the same ticket with `"duplicate": true`.
The categories are `placement_registration`, `eligibility`, `documents`, `technical` and `other`.

**3. Automated tests**, which include a scripted model that tries to skip the confirmation:

```powershell
.venv\Scripts\python -m pytest tests/test_tickets.py tests/test_ticket_tools.py tests/test_stage5_acceptance.py
```

## API endpoints

All endpoints are under `/api`. Errors always have the shape
`{"error": {"code": "...", "message": "..."}}`, and the message is safe to show a student. Full
schemas are at `/docs`.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/health` | Server, database, LLM and STT status (never key values) |
| POST | `/api/chat` | One agent turn: `{session_id, message, input_mode}` → `{reply, speech_text, language, source, events, pending_ticket}`. `input_mode` is `text` (default) or `voice` |
| POST | `/api/chat/stream` | The same turn as newline-delimited JSON. A `{"type": "tool", "tool": ...}` line is sent as each tool starts, then `{"type": "result", "data": ...}` (the same body as `/api/chat`) or `{"type": "error", ...}`. The page uses this one |
| DELETE | `/api/chat/sessions/{session_id}` | Forget a conversation and any ticket draft (used by "Clear chat") |
| POST | `/api/stt?language=en\|hi\|hinglish` | Transcribe a recording (raw audio body, max 5 MB) with Groq Whisper. Only when `STT_PROVIDER=groq_whisper` |
| POST | `/api/tickets` | Create a support ticket: `201` when new, `200` with `"duplicate": true` for a repeat |
| GET | `/api/tickets/{ticket_id}` | Ticket status: no name, masked email. The ID's case and dash are optional |
| GET | `/api/placements` | Read-only placement search with the same filters the agent uses |
| GET | `/api/placements/company/{company}` | All records for one company (or close-name suggestions) |
| GET | `/api/faqs?query=...` | General-guidance FAQ search |

Common status codes:
- `409`: a message was sent while the same conversation is still being answered.
- `422`: invalid input, such as an empty message, more than 1,000 characters or a bad email.
- `503`: the AI provider, speech provider or database is unavailable, with a friendly message.

### Agent tools

The LLM never touches the database, SQL, the shell or settings. It can only request these tools,
and every request is validated first (`backend/app/tools/registry.py`):

| Tool | What it does |
|------|--------------|
| `search_placement_records` | Filtered placement search (read-only) |
| `get_company_details` | All records for one company (read-only) |
| `search_faqs` | General-guidance FAQ search (read-only) |
| `prepare_support_ticket` | Validates name, email, category and description, and saves a **draft**. Creates nothing |
| `create_support_ticket` | Creates the drafted ticket. Takes no arguments, and only works after a clear yes in a later turn |
| `cancel_support_ticket` | Discards the draft |
| `get_ticket_status` | Looks up a ticket by ID (no name, masked email) |

The tools behave as follows:
- Unknown tool names and invalid arguments are refused.
- A failure goes back to the model as an error, which it must pass on honestly.
- A ticket ID in a reply that no tool returned is replaced with an honest message.

## Running the tests

```powershell
.venv\Scripts\python -m pytest                     # 396 tests, about 5 seconds, no key or network
.venv\Scripts\python scripts\validate_data.py      # check the knowledge files
```

Tests use an in-memory or temporary database and never touch `data/campusconnect.db`. Agent tests
use a scripted fake LLM, including one that misbehaves on purpose, to show that the code (not just
the prompt) stops unsafe actions.

[docs/TESTING.md](docs/TESTING.md) has the full test matrix, the browser checks, the live-LLM
results, the bugs fixed, and the status of real-person testing.

## Known limitations

The most important ones:

- **Demo data only.** The 8 placement records and 10 FAQs are fictional, and none is verified.
- **Not inventing placement facts is a prompt rule.** The code checks ticket IDs, but not every
  sentence about placements. The Sources list is the safety net.
- **Hinglish is best effort** in language detection, speech recognition and spoken replies. Hindi
  speech needs a Hindi voice installed in the browser.
- **Provider dependency.** Real answers need an LLM key. Groq's free plan allows about 100 requests
  a day per model, and model choice matters (20/20 against 13/20 in the live runs).
- **Not production-ready.**
  - There is no login and no rate limiting.
  - Sessions are kept in server memory, so they are lost on restart and limited to one process.
  - Tickets are stored in SQLite, with no staff dashboard and no notifications.
- **Testing by another real person is still pending.** So is checking speech quality with a real
  microphone and on other browsers.

The full list is in **[docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md)**.

## Using the app

| On screen | What it does |
|---|---|
| Microphone button | Speak a question. The words appear in the box to check before sending |
| Message box and send button | Type instead (Enter sends, Shift + Enter adds a line) |
| Activity bar above the box | Shows what is happening now: "Processing your question…", "Searching placement records…", "Creating your support ticket…", "Speaking the answer…" (with Stop). The tool steps are reported live by the server, not guessed |
| **Sources** under an answer | The exact records or FAQs the answer was based on, with a Demo data / Verified badge, the source and the last-updated date |
| Confirmation card | Shown before any ticket is created: Yes or No |
| Ticket created / Ticket status cards | Built from the database record (with a Copy button for the ID), not from the AI's wording |
| **Check a ticket** (side panel, or the "Check ticket status" example on a phone) | Looks a ticket up directly, without the AI |
| Voice replies on/off, Reply speed, Listen / Stop | Spoken answers (see below) |
| Clear chat | Starts a new conversation |

While an answer is being prepared, Send, Clear chat, the microphone and the examples are disabled,
so a question can't be sent twice. **Esc** cancels listening or stops speaking.

## Voice input (speech-to-text)

1. Click the microphone and speak.
2. Click it again, or press **Done**, when you finish. You can also just stop talking.
3. The words appear in the message box. **Check and correct them before sending.** Nothing is sent
   automatically.

- Use the language selector under the box to choose English, हिन्दी (Hindi) or Hinglish.
- **Esc** or **Cancel** throws the recording away.

A spoken question goes through **the same agent, tools and safety rules as a typed one.** The only
difference is `input_mode: "voice"`, which adds one line to the system prompt: the text may contain
recognition mistakes, so the model should ask the student to repeat or type if it is unclear, and
should read spoken emails such as "name dot surname at gmail dot com" carefully.

| | Browser (default) | Groq Whisper (optional) |
|---|---|---|
| Setting | `STT_PROVIDER=browser` | `STT_PROVIDER=groq_whisper` plus `GROQ_API_KEY` |
| Cost or key | None | Groq free tier (rate-limited), the same key as the LLM |
| Browsers | Chrome and Edge (Safari partly, Firefox not at all) | Any browser that can record audio (`MediaRecorder`) |
| Where the audio goes | The browser maker's speech service (Google for Chrome, Microsoft for Edge) | Recorded in the browser, sent to this server, then to Groq. Not stored |
| Languages | `en-IN` and `hi-IN`; Hinglish uses `en-IN` | `en` and `hi`; for Hinglish, Whisper detects the language, with a hint to write Hindi in Roman script |
| Quality signal | The browser's confidence score, when it gives one | Whisper's `no_speech_prob`, `avg_logprob` and `compression_ratio` |

What it handles:

- **Microphone blocked or missing.** A clear message says how to allow it, or to type instead.
- **Silence.** After about 8–10 seconds with nothing heard, it stops and says so. The Whisper
  engine never uploads a silent recording.
- **Poor quality.** A low-confidence result, or a known Whisper "phantom" phrase such as "Thank
  you for watching", is still put in the box, with a warning to check it, repeat it or type.
- **Long input.** Recordings stop at 60 seconds. Transcripts are cut to the 1,000-character message
  limit, with a note.
- **Recognition or network failure.** A plain message appears, and the microphone is ready to try
  again.

Limitations:

- **Hinglish recognition is best effort.** Neither engine has a Hinglish mode, so expect mixed
  scripts.
- The browser engine needs an internet connection.
- Company names and email addresses are the most common mistakes, so always check them before
  sending.

### Manual voice checklist

The automated tests use simulated speech. Recognition quality can only be judged with a real
microphone. Try these in Chrome at http://localhost:8000:

| Try | Expected |
|---|---|
| English: "Show AI internships for the 2027 batch" | Transcript in the box; sending gives the same answer as typing it |
| Hindi (selector on हिन्दी): "प्लेसमेंट के लिए कौन से दस्तावेज़ चाहिए?" | Devanagari transcript; reply in Hindi |
| Hinglish: "2027 batch ke liye AI internship batao" | Usable transcript (the script may vary); edit it if needed |
| Speak with a fan or music in the background | A transcript, possibly with a "please check" warning |
| Click the mic and stay silent | "I didn't hear anything…" after about 10 seconds |
| Block the microphone in the address bar, then click the mic | "Microphone permission is required…" |
| Talk for over a minute | Stops at 60 seconds and keeps what was heard |
| Turn off Wi-Fi and use the browser engine | "Speech recognition couldn't reach its service…" |

## Spoken replies (text-to-speech)

Answers are read aloud as they arrive. It works like this:
- Every answer has a **Listen / Stop** button, and **Esc** stops playback.
- **Voice replies** in the header turns automatic reading on or off.
- **Reply speed** under the message box offers Slow, Normal or Fast.
- Both settings are remembered in the browser.
- **The text always comes first.** If speech fails, the text stays and a short note explains why.
- Only answers are spoken, never error notices.

The server sends `speech_text` with every reply. This copy for listening is made by
`backend/app/services/speech_text.py`; the text on screen is not changed.

| In the reply | Read aloud as |
|---|---|
| `**bold**`, `# headings`, `- bullets`, tables | Plain words, with a pause after each line |
| `https://...` | "the link shown on screen" (in the reply's language) |
| Code blocks, JSON, tool names like `search_placement_records` | Dropped, or read as plain words |
| Emoji and symbols (✅ 🎓 →) | Dropped |
| `CC-7K4M2Q` | "C C 7 K 4 M 2 Q", so it can be written down |
| `2026-12-31` | "31 December 2026" or "31 दिसंबर 2026" |
| `DEMO DATA` | "demo data" |
| Very long answers | About the first minute, then "The rest of the answer is on screen." |

Voices are chosen by reply language:
- **English:** Indian English, then British or US English.
- **Hindi:** a `hi-IN` voice. If no Hindi voice is installed, the page shows a note instead of
  reading Hindi with an English voice.
- **Hinglish:** Indian English, then Hindi.

Available voices depend on the browser and the operating system:
- Edge has natural online voices, including Hindi.
- Desktop Chrome usually adds online Google voices.
- Windows on its own may only have US English voices unless a language pack is installed.

### Manual speech checklist

Try these in Chrome or Edge at http://localhost:8000, with sound on:

| Try | Expected |
|---|---|
| Ask anything in English | The answer appears, then is read aloud. The button shows **Stop** while speaking |
| Ask in Hindi (Devanagari) | Read by a Hindi voice, or a "No Hindi voice" note if none is installed |
| Ask in Hinglish | Read by an Indian English voice (pronunciation is best effort) |
| A long answer | About a minute is read, then "the rest is on screen", with no cut-off mid-sentence |
| Press **Stop**, then **Listen** | Stops at once; Listen plays it again from the start |
| Press the microphone while it speaks | Speech stops before listening starts |
| Set Reply speed to Slow | The next answer is read more slowly |
| Turn **Voice replies** off | New answers are silent; Listen still works |

## Data notice

The placement records and FAQs shipped with this project are **demo data**. The companies are
fictional, and nothing in them is a real college notice, eligibility rule or deadline. The
assistant labels them as demo data in its answers. FAQ answers are general guidance, and students
should confirm details with their Training & Placement cell.
