# Mira: CampusConnect's Voice-First AI Campus Assistant

Mira is the AI assistant of CampusConnect, a multilingual campus helpdesk for college students.
Students talk to her, or type, in English, Hindi or Hinglish. She answers placement questions from a
curated knowledge base, raises support tickets after the student confirms them, and speaks her
answers back. Voice and text chat are two ways into **one conversation**: switching between them
keeps the history, the language and any ticket in progress.

> **Status: complete prototype, extended with the voice-first Mira experience.**
> - 735 automated pytest tests. Six of them run 74 JavaScript unit tests (the voice loop, the
>   ticket form's checks and the ticket card's email statuses).
> - 203 headless browser checks, with simulated speech.
> - 20 live scenarios on Groq's `openai/gpt-oss-120b` (20/20), from the first version.
> - 3 live Mira scenarios, and a live conversation-quality scenario (short replies, a list then
>   details, switching English, Hinglish and back). See [Testing](docs/TESTING.md).
>
> **Testing by a real person, with a real microphone and speakers, is still pending.** All
> placement data is **demo data**: the companies are fictional. Without an API key, the app runs in
> **mock mode**.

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
- [Gmail notifications](#gmail-notifications)
- [Adding placement records](#adding-placement-records)
- [Testing ticket creation](#testing-ticket-creation)
- [API endpoints](#api-endpoints)
- [Running the tests](#running-the-tests)
- [Known limitations](#known-limitations)
- [Using the app](#using-the-app)
- [Talking to Mira (voice conversation)](#talking-to-mira-voice-conversation)
- [Languages](#languages)
- [Dictation and speech recognition engines](#dictation-and-speech-recognition-engines)
- [Spoken replies (text-to-speech)](#spoken-replies-text-to-speech)
- [Data notice](#data-notice)

## Project overview

A student opens CampusConnect in the browser and presses **Start conversation**: Mira introduces
herself out loud and starts listening (the page itself stays silent until then). They can talk to
her hands-free or continue in text chat. For example, they might say
"2027 batch ke liye AI wali internship batao". The LLM agent behind Mira then:

1. searches the placement records through a validated tool;
2. answers in the student's language, showing the records it used (each marked demo data under
   **Sources**);
3. speaks the answer, and in a voice conversation listens for the next question.

If the student has a problem, such as an error on the placement registration page, the agent
collects their details, reads them back and asks for confirmation. It creates a support ticket
only after a clear yes, spoken or typed. That check is enforced in code. The student gets a ticket
ID they can look up later.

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
| Voice conversation | Hands-free and turn-based. Mira listens, ends the student's turn after a short pause, answers, speaks and listens again. A tap, or optionally the student's voice, interrupts her. Built on the browser's speech recognition and speech synthesis: it is not a streaming speech-to-speech model |
| Welcome screen | Silent until the student chooses. **Start conversation** makes Mira introduce herself in one short sentence ("Hi, I'm Mira, your CampusConnect AI assistant. How can I help you today?") and then listen; she says it once per conversation (not again after switching modes; again after **End**). **Continue with text chat** plays nothing |
| One conversation, two modes | Voice and text share the session, history, agent, tools and confirmation rules. Switching modes at any time keeps the context |
| Multilingual | English, Hindi (Devanagari) and Hinglish (Roman script), detected automatically for every message. Requests such as "Hindi mein samjhao" are followed, and short replies such as "ok" keep the conversation's language. No language menu to set |
| Speech recognition | The browser's (default), or Groq Whisper (optional; detects the language from the audio). In text chat, dictation fills the box to check and edit before sending |
| AI conversation | Groq or Gemini through their OpenAI-compatible APIs, with conversation memory per browser session |
| Placement retrieval | Structured, filtered search over validated JSON records, using tools. No vector database. Mira first lists matches as "Role – Company" and gives one opportunity's full details when asked ("tell me more about the first one") |
| Safe information | The model must answer from tool results. Every record is labelled verified or **DEMO DATA**, shown under **Sources**; replies don't repeat it, but asked "is this official?", Mira says honestly that it is demo data. Unknown facts get "no verified information" |
| Tool calling | 7 registered tools. Arguments are validated with Pydantic, unknown tools are refused, and the loop is limited to 4 rounds |
| Ticket creation | Stored in SQLite through the SQLAlchemy ORM. IDs look like `CC-7K4M2Q`. Repeats within 10 minutes are caught as duplicates |
| User confirmation | Enforced in code: a complete summary, shown in an earlier turn, and a clear yes (word lists for English, Hindi and Hinglish) |
| Two ways to raise a ticket | Asked for a ticket, Mira offers **Fill out a form** or **Fill by speaking** (**Answer here in chat** in text chat); anything already said is kept and fills in the form. Asked for a form ("Can you give me a form..."), she opens it at once. Only choosing to speak starts the questions. Both end in the same ticket service, rules and IDs |
| Ticket form | A form with name, email, category and description, checked as you go; then a review step with **Edit**, **Submit Ticket** and **Cancel**. It posts to the same `POST /api/tickets`. In voice mode the microphone pauses while the form is open, and Mira says the new ticket ID afterwards |
| Notification emails | After a ticket is saved (form, voice or chat), a confirmation goes to the student and a notification to the administrator, through the **Gmail API** with OAuth 2.0. Each email's status is recorded apart from the ticket; "sent" only when Gmail confirms it, a repeated request never sends twice, and an email problem never stops a ticket. Optional: see [Gmail notifications](#gmail-notifications) |
| Conversational tickets | Mira asks for one detail at a time, and the server keeps each one as it is given. A name or email **heard by speech recognition is read back** ("I heard Muhammad Wasim, is that right?"); the yes or no is checked in code. The student can change the topic, pause ("not now") or cancel ("forget the ticket"), and come back without repeating anything. Spoken emails ("priya dot sharma at gmail dot com") and everyday words for the category ("placement", "login problem") are understood |
| Ticket lookup | Through the agent, or directly with the **Check a ticket** form (no AI involved). The name is never shown and the email is masked |
| Spoken output | Browser speech synthesis, reading a speech-ready copy of each reply prepared by the server, with a voice chosen for the reply's language (Mira prefers a female voice in each). A missing Hindi voice gives a notice, not a crash |
| Text fallback | Text is always shown first. Typing always works. Without speech support, the voice controls explain why they are off |
| Error handling | Friendly messages for provider, rate-limit, microphone, network and database failures. When the AI service's per-minute limit asks for a wait, the server waits and the page says how long, instead of failing. No keys or stack traces reach the page. A voice conversation pauses rather than loop when the microphone is blocked, nothing is heard, or the AI service keeps failing |
| Live progress | The page shows the real step ("Searching placement records…", "Creating your support ticket…") as the server reports it |
| Responsive, accessible UI | Desktop, tablet and phone layouts. Keyboard shortcuts (Enter, Shift + Enter, Esc). Every control has a screen-reader name, Hindi text is language-tagged, and reduced motion is respected |

## Technology stack

| Layer | Choice |
|---|---|
| Backend | Python 3.14, FastAPI, Pydantic v2, pydantic-settings |
| Database | SQLite through SQLAlchemy 2 (ORM only) |
| LLM | Groq (`openai/gpt-oss-120b` recommended) or Gemini, through one httpx client for OpenAI-compatible APIs; mock mode without a key |
| Speech-to-text | Web Speech API in the browser, or Groq Whisper through `/api/stt` |
| Text-to-speech | The browser's `speechSynthesis` |
| Voice loop | A small state machine (`conversation.js`) plus a Web Audio level monitor for voice interruption; no extra libraries |
| Frontend | Plain HTML, CSS and JavaScript modules, served by FastAPI (no build step) |
| Tests | pytest with a scripted fake LLM and a mock HTTP transport; JavaScript unit tests with Node's built-in runner; optional browser checks and live-LLM scenarios |

## Architecture

```mermaid
flowchart LR
    B["Browser<br/>welcome, voice loop, text chat"] -- "HTTP (JSON / NDJSON)" --> API["FastAPI routes"]
    API --> AG["Agent loop"]
    AG <--> LLM["LLM provider<br/>(Groq / Gemini)"]
    AG --> REG["Tool registry<br/>(validation)"]
    REG --> KN["Placement + FAQ tools"] --> J[("JSON files<br/>DEMO DATA")]
    REG --> TK["Ticket tools<br/>(confirmation guard)"] --> DB[("SQLite")]
    TK --> N["Notifications<br/>(after a ticket is saved)"] --> G["Gmail API<br/>(OAuth 2.0)"]
    AG <--> S["Session store<br/>(memory)"]
```

- The page and the API come from the same FastAPI server.
- Each chat message goes to `POST /api/chat/stream`. The agent sends the conversation and the tool
  schemas to the LLM.
- When the LLM asks for a tool, the registry validates the call and runs it. The result goes back
  to the LLM, which writes the answer.
- The reply comes back with a speakable copy (`speech_text`), the detected language and the tool
  events. The page builds the sources list and ticket cards from those events.
- Tickets are created by one `TicketService`, used by the ticket tools and by `POST /api/tickets`
  (the ticket form). Once a ticket is saved, it hands it to the notification service, which sends
  the two emails through Gmail and records what happened to each.
- Voice mode is a loop in the browser (`frontend/js/conversation.js`): listen, then send the words
  to the **same** `/api/chat/stream` with `input_mode: "voice"`, then speak the reply and listen
  again. There is no second agent for voice.

See **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for the full design, with diagrams of a chat
turn, placement retrieval, ticket confirmation and the speech flow.

## Folder structure

```text
backend/
  requirements.txt       runtime dependencies
  requirements-dev.txt   runtime + test dependencies
  app/
    main.py      app factory: settings, database, tools, error handlers, routers, static frontend
    api/         HTTP routes: health, chat (+ stream), stt, tickets, placements, faqs,
                 config (connecting Gmail; this computer only)
    core/        configuration (.env), settings saved by the app (saved_config.py), error
                 handling, logging, privacy helpers
    database/    SQLAlchemy engine, session, table creation
    models/      ORM models (Ticket, TicketNotification)
    prompts/     system prompt, knowledge rules, ticket rules (markdown)
    schemas/     Pydantic request/response models
    services/    agent loop, LLM providers (llm/), session memory, language detection,
                 ticket service, confirmation check, placement and FAQ search, JSON data loader,
                 Whisper client (stt.py), speakable copy of replies (speech_text.py),
                 Gmail client and sign-in (gmail.py), the two emails (email_templates.py),
                 sending and recording them (notifications.py)
    tools/       tool registry, knowledge tools, ticket tools (the only actions the LLM can request)
frontend/
  index.html     the page (served at /)
  css/style.css
  js/            app.js page controller (welcome, voice and text views) · api.js server calls
                 (incl. the progress stream) · conversation.js voice turn-taking loop ·
                 mic-monitor.js microphone level and voice interruption · cards.js ticket cards
                 and sources · format.js safe formatting of answers · stt.js speech recognition ·
                 tts.js spoken replies
data/            placement_records.json and faqs.json (DEMO DATA); campusconnect.db is created
                 here at runtime (git-ignored)
instance/        settings saved by the app, such as the Gmail connection (created when needed;
                 git-ignored; never commit it)
scripts/         validate_data.py: check the knowledge files
tests/           pytest suite (fakes.py holds the scripted fake LLM)
  js/            JavaScript unit tests (node --test), run by tests/test_frontend_js.py
  browser/       optional headless browser checks (Playwright, simulated speech)
docs/            architecture, testing, limitations, demo script, interview prep, submission
                 note, tester guide and feedback form
.env.example     every setting, with comments (copy to .env)
```

## Installation

You need **Python 3.14**. The dependencies in `backend/requirements*.txt` are pinned to versions
verified on 3.14; other Python versions have not been tested. Git is optional (you can download the
ZIP instead). Node.js is not needed to run the app. If Node 18+ is installed, the test suite also
runs the JavaScript unit tests; otherwise they are skipped.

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
| `GMAIL_CLIENT_ID` / `GMAIL_CLIENT_SECRET` | your Google OAuth client ([Gmail notifications](#gmail-notifications)) | *(empty = no emails)* |
| `ADMIN_EMAIL` | who is told about every new ticket | *(empty)* |
| `GMAIL_REFRESH_TOKEN` | only for a token from elsewhere; normally the app saves it when you connect Gmail | *(empty)* |
| `GMAIL_REDIRECT_URI` / `GMAIL_TIMEOUT_SECONDS` | must match the redirect URI registered at Google / Gmail wait | `http://localhost:8000/api/config/gmail/callback` / `10` |
| `SAVED_CONFIG_FILE` | settings saved by the app (they take priority over `.env`) | `instance/campusconnect.json` |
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

After you change the frontend, a normal reload (F5) is enough: the page links its files under a
version that changes with them, so the browser never runs an old cached script.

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

**Free-tier limits.** For `openai/gpt-oss-120b`, Groq's free plan allows 100 requests a day and
**8,000 tokens a minute**, shared by your whole Groq organization (read from Groq's rate-limit
headers on 2026-12-19). Every model call sends the system prompt and tool definitions (about
**2,200 input tokens**, measured) plus the conversation, and a question that uses a tool needs two
calls. So a fast conversation can use up a minute's budget after a few placement questions.
- **What happens then:** the server waits as long as Groq asks (up to 35 seconds; 2-22 s in the
  live run) and answers. The page says "The AI service is busy for a moment. Mira will answer in
  about 20 s…", in text chat and on the voice screen. It is a pause, not an error.
- **Only a longer wait** (for example the day's 100 requests used up) becomes an error, and the
  message says roughly when to try again.
- **Why it used to fail:** before this was fixed, every request resent all earlier placement
  records, and the app retried once after at most 15 s while Groq asked for 30-50 s. Requests are
  now smaller and stay small as the conversation grows (see
  [ARCHITECTURE.md](docs/ARCHITECTURE.md#llm-integration)). A paid plan removes the waits.

**Optional live check.** This makes about 75 real API calls and prints each conversation, the tools
used and any ticket awaiting confirmation. Add `-k mira` to run only the three Mira scenarios
(persona, language switching, a ticket confirmed by voice), which is about 12 calls, or `-k quality`
for the conversation-quality scenario (about 9 calls). It pauses
between turns to stay within free-tier limits, so the full run takes over 10 minutes; set
`LIVE_LLM_PAUSE_SECONDS=0` on a paid plan:

```powershell
$env:RUN_LIVE_LLM = "1"; .venv\Scripts\python -m pytest tests/test_live_llm.py -s; Remove-Item Env:RUN_LIVE_LLM
```

### Speech providers

| | Speech-to-text | Text-to-speech |
|---|---|---|
| Default | `STT_PROVIDER=browser`: the browser's speech recognition (Chrome or Edge). No key | The browser's speech synthesis. No key, nothing to configure |
| Optional | `STT_PROVIDER=groq_whisper` plus `GROQ_API_KEY` (the same key as the LLM). Works in any browser that can record audio | n/a |

If Whisper is selected but has no key, the page falls back to the browser engine. Details are in
[Talking to Mira](#talking-to-mira-voice-conversation),
[Dictation and speech recognition engines](#dictation-and-speech-recognition-engines) and
[Spoken replies](#spoken-replies-text-to-speech).

## Gmail notifications

After every new ticket (ticket form, voice or chat), CampusConnect sends two emails through the
**Gmail API**, as the Gmail account you connect:

| Email | To | Contains |
|---|---|---|
| **CampusConnect — Support Ticket Confirmation** | the address the student gave | name, ticket ID, category, description, creation date (UTC), status, a short confirmation. Replies go to the administrator |
| **CampusConnect — New Support Ticket CC-…** | `ADMIN_EMAIL` | ticket ID, the student's name and email, category, the complete description, creation time, how it was raised. Replies go to the student |

This is optional. Without it, tickets work as before: nothing is emailed, and the ticket card and
Mira say so.

### How it behaves

- **The ticket comes first.** Emails are sent only after the ticket is saved, and an email problem
  never makes ticket creation fail.
- **Honest status.** Each email's outcome is stored in its own table (`ticket_notifications`),
  apart from the ticket. It is shown on the ticket card and returned by the API:

  | Status | Meaning |
  |---|---|
  | `sent` | Gmail confirmed it (with a message ID). The only status that says "sent" |
  | `not_configured` | Gmail isn't connected, or no `ADMIN_EMAIL` is set |
  | `failed` | Gmail refused it or couldn't be reached; it certainly wasn't sent |
  | `unconfirmed` | No clear answer (a timeout): it may have been sent |

  Mira says only what the server reports ("A confirmation email was sent to pr\*\*\*@example.com"
  or "No confirmation email was sent").
- **No duplicates.** Each email is claimed in the database before it is sent (one per ticket and
  kind). If the same ticket is submitted again, it is matched as a duplicate. Only emails that
  certainly were not sent (`failed`, `not_configured`) are tried again. An `unconfirmed` email is
  never re-sent.

### Setting it up (about 10 minutes, once)

You need a Google account for sending (a Gmail address) and a Google Cloud project. Google renames
console menus from time to time; the names below were current in 2026.

1. **Create a project.** Open https://console.cloud.google.com/, then the project picker at the
   top, then **New project**. Name it, for example "CampusConnect".
2. **Enable the Gmail API:**
   1. Open **APIs & Services**, then **Library**.
   2. Search for **Gmail API**.
   3. Click **Enable**.
3. **Set up the consent screen.** Open **APIs & Services**, then **OAuth consent screen** (shown
   as **Google Auth Platform**):
   - **App name:** "CampusConnect". **Support email:** your address.
   - **Audience:** **External**. Leave the publishing status at **Testing**.
   - **Test users:** add the Gmail account that will send the emails.
   - Scopes don't need to be added here; the app asks for `gmail.send` when you connect.
4. **Create the OAuth client:**
   1. Open **Clients** (or **Credentials**), then **Create client**.
   2. Choose the application type **Web application**.
   3. Under **Authorized redirect URIs**, add exactly:
      `http://localhost:8000/api/config/gmail/callback`
      (if you run the app on another port, use that port here and in `GMAIL_REDIRECT_URI`).
   4. Click **Create**, and copy the **Client ID** and **Client secret**.
5. **Add them to `.env`** (never commit it):
   ```
   GMAIL_CLIENT_ID=1234567890-abc.apps.googleusercontent.com
   GMAIL_CLIENT_SECRET=GOCSPX-...
   ADMIN_EMAIL=placement.office@yourcollege.edu
   ```
   Restart the server. The log says
   `Gmail notifications: off (Gmail is not connected yet: open /api/config/gmail/connect ...)`.
6. **Connect the sending account.** On the computer running the app, open
   http://localhost:8000/api/config/gmail/connect:
   1. Choose the test-user account.
   2. On "Google hasn't verified this app" (expected in Testing mode), click **Continue**.
   3. Tick **Send email on your behalf**, then **Continue**.

   The page says **Gmail connected as …**. The app saves the access in
   `instance/campusconnect.json` (git-ignored, not `.env`) and starts using it at once, with no
   restart.
7. **Check:** http://localhost:8000/api/config/gmail/status shows `"ready": true`. Then raise a
   ticket with the form, using **your own address**. The card shows **Confirmation email: Sent**
   and **Administrator: Notified by email**, and both emails arrive. The first time, check the
   spam folder.

### Good to know

- **Permissions.** The app asks only for `gmail.send` (send, not read) and your address. Nothing
  else in your mailbox is reachable.
- **Testing mode expires.** While the consent screen is in Testing mode, Google ends the access
  after **7 days**. Emails then show `failed`, and the log shows `gmail_auth_failed`. Open
  `/api/config/gmail/connect` again. Publishing the app removes that limit (Google may ask for
  verification).
- **This computer only.** The `/api/config/...` addresses answer only on the computer running the
  app, because the app has no login.
- **Secrets stay on the server.** No key, secret or token is ever sent to the page or written to a
  log; the one-time code in Google's return address is hidden in the access log.
- **The app emails whatever address a student types,** from your account. Set
  `ALLOWED_EMAIL_DOMAINS` to your college's domain to limit that. Gmail's own daily sending limits
  apply.
- **Where settings come from.** A connection saved by the app wins over `GMAIL_REFRESH_TOKEN`, and
  `.env` is never changed. A configuration screen for all of this is planned (pass 6, Stage 4).

**Troubleshooting**

| You see | Fix |
|---|---|
| `redirect_uri_mismatch` at Google | The redirect URI at Google must equal `GMAIL_REDIRECT_URI`, character for character (`localhost`, not `127.0.0.1`; same port) |
| "Access blocked" / `access_denied` | Add the account as a **Test user** on the consent screen |
| "permission to send email was not given" | Connect again and tick **Send email on your behalf** |
| Emails `failed` with `gmail_auth_failed` | The access was revoked or expired (Testing mode: 7 days). Connect again |
| `not_configured` | `/api/config/gmail/status` lists what is missing |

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

Tickets are **application-level demo tickets**, stored in `data/campusconnect.db`. With Gmail
connected ([Gmail notifications](#gmail-notifications)), each new ticket emails a confirmation to
the student's address and a notification to `ADMIN_EMAIL`; without it nothing is emailed, and the
ticket card says so. To reset the tickets, stop the server and delete that file.

**1. Through the assistant** (needs a real LLM; mock mode does not call tools):

1. Say or type: "Can you raise a ticket?" Mira asks how you'd like to do it, and a card shows
   **Fill out a form** and **Fill by speaking** (**Answer here in chat** in text chat).
   - **Form:** fill it in (try an empty form, a bad email or a short description to see the
     messages), press **Review**, then **Edit** or **Submit Ticket**. A **Ticket created** card shows
     the ID, status, category and what you submitted. **Cancel** (or Esc) submits nothing. In voice
     mode, listening pauses while the form is open; afterwards Mira says the ticket ID and whether
     the confirmation email was sent. The card shows both emails' status.
   - **Speaking / chat:** continue with step 2. Saying "the form" by voice opens the form too, with
     anything you already gave filled in.
   - Ask for a form directly ("Can you give me a form to fill in?"): the form opens without the
     question. A request that already says what it is about ("Can you raise a ticket for the
     application link?") still gets the question, and the form opens with that description.
2. Mira asks for one detail at a time: your name, your email, what the issue is about, and what
   went wrong. Use demo details such as `Test Student` / `test.student@example.com`. By voice, she
   reads the name and the email back and asks if they're right: say "yes", or "no, it's …". Try
   the name in two parts, or say the email aloud ("test dot student at example dot com").
3. The assistant reads back a summary and asks **"Would you like me to create this support
   ticket?"** A Yes / No card appears.
4. Click **Yes** (or say "yes" / "haan"). A **Ticket created** card shows the ID, such as
   `CC-7K4M2Q`. It is built from the database record.
5. Check the safety rules:
   - Answering **No** creates nothing.
   - "yes but change my email" is not taken as a yes.
   - Saying yes before any summary was shown creates nothing.
   - Half-way through, say "let's talk about something else" and ask a placement question. Mira
     answers and doesn't bring the ticket up again. Then say "let's finish my ticket": she carries
     on from the details already given. "Forget the ticket" discards them.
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
| GET | `/api/health` | Server, database, LLM, STT and Gmail status (never key values) |
| POST | `/api/chat` | One agent turn: `{session_id, message, input_mode}` → `{reply, speech_text, language, language_reason, source, events, pending_ticket, expects}`. `input_mode` is `text` (default) or `voice`. `language_reason` says why the language was chosen: `request` ("Hindi mein batao"), `script`, `words`, `context` (a short message keeps the conversation's language) or `default`. `expects` is what Mira just asked for while a ticket is being filled in (`student_name`, `email`, `category`, `description`, `confirmation`, or `method` for "form or speaking?"; a read-back of a heard name or email is that field), or `null`; the voice loop waits longer for a name, email or description. `ticket_choice` (offer the form or answering here) and `ticket_form` (open the form) carry the details saved so far, to fill in the form |
| POST | `/api/chat/stream` | The same turn as newline-delimited JSON. A `{"type": "tool", "tool": ...}` line is sent as each tool starts, then `{"type": "result", "data": ...}` (the same body as `/api/chat`) or `{"type": "error", ...}`. The page uses this one |
| DELETE | `/api/chat/sessions/{session_id}` | Forget a conversation and any ticket draft (used by "Clear chat") |
| DELETE | `/api/chat/sessions/{session_id}/ticket-draft` | Forget only the ticket details collected in a conversation (the ticket form's **Cancel**); `409` while Mira is answering |
| POST | `/api/stt?language=auto\|en\|hi\|hinglish` | Transcribe a recording (raw audio body, max 5 MB) with Groq Whisper. `auto` (the default) lets Whisper detect the language. Only when `STT_PROVIDER=groq_whisper` |
| POST | `/api/tickets` | Create a support ticket: `201` when new, `200` with `"duplicate": true` for a repeat. The ticket form adds `?session_id=…`: the ticket is stored with channel `form`, and that conversation's ticket draft is finished (Mira knows the new ID). The response also says what happened to the two emails: `user_email_status` and `admin_email_status` (`sent` only when Gmail confirmed it, `failed`, `not_configured`, `unconfirmed`), and `email_note` in words |
| GET | `/api/tickets/{ticket_id}` | Ticket status: no name, masked email, and `user_email_status` / `admin_email_status`. The ID's case and dash are optional |
| GET | `/api/config/gmail/status` | Whether Gmail can send, where each setting comes from (saved or `.env`), and what is missing. Never a key or token. **This computer only** (403 otherwise) |
| GET | `/api/config/gmail/connect` | Open in the browser to connect the Gmail account that sends the emails (Google's consent page). This computer only |
| GET | `/api/config/gmail/callback` | Where Google sends the browser back; saves the refresh token in `instance/` (never `.env`) |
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
| `prepare_support_ticket` | Saves the ticket details given so far (any of name, email, category, description), checking each one, and returns the next step: offer the form or answering here (when nothing is given yet), open the form (`method: "form"`), read back a heard name or email, ask for what is still missing, or, when all four are there, the summary to confirm. Creates nothing |
| `create_support_ticket` | Creates the drafted ticket. Takes no arguments, and only works after a clear yes in a later turn |
| `cancel_support_ticket` | Discards the saved details |
| `get_ticket_status` | Looks up a ticket by ID (no name, masked email) |

The tools behave as follows:
- Unknown tool names and invalid arguments are refused.
- A failure goes back to the model as an error, which it must pass on honestly.
- A ticket ID in a reply that no tool returned is replaced with an honest message.

## Running the tests

```powershell
.venv\Scripts\python -m pytest                     # 735 tests, about 18 seconds, no key or network
.venv\Scripts\python scripts\validate_data.py      # check the knowledge files
node --test "tests/js/*.test.mjs"                  # only the JavaScript unit tests (Node 21+)
```

Tests use an in-memory or temporary database and never touch `data/campusconnect.db`. Agent tests
use a scripted fake LLM, including one that misbehaves on purpose, to show that the code (not just
the prompt) stops unsafe actions. The JavaScript tests drive the voice loop with fake speech,
microphone and chat functions. Without Node 18+, those six pytest items are skipped.

The optional browser checks (`tests/browser/e2e_mira.mjs`) drive the real page in headless Chrome
or Edge, with speech and the microphone simulated. Setup and run instructions are at the top of that
file. They need `npm install --no-save playwright-core` and are not part of `pytest`.

[docs/TESTING.md](docs/TESTING.md) has the full test matrix, the browser checks, the live-LLM
results, the bugs fixed, and the status of real-person testing.

## Known limitations

The most important ones:

- **Demo data only.** The 8 placement records and 10 FAQs are fictional, and none is verified.
- **Not inventing placement facts is a prompt rule.** The code checks ticket IDs, but not every
  sentence about placements. The Sources list is the safety net.
- **Hinglish is best effort** in language detection, speech recognition and spoken replies. Hindi
  speech needs a Hindi voice installed in the browser. Language detection is a scored heuristic,
  not a trained model.
- **Voice is turn-based, not full duplex.**
  - Mira doesn't listen while she is thinking.
  - The first moment of a voice interruption can be lost.
  - A turn ends after a pause: 1.5 s, 2.5 s after Mira asks for a name, email or description, or
    3 s when the words so far sound unfinished. On desktop, sound from the student holds the turn
    open; on a phone a pause after a phrase that sounds finished still ends the turn.
  - On speakers, her own voice can be heard by the microphone. Interruption by voice adapts to
    that, and a tap always works, but headphones work best.
- **The browser's speech recognition can't detect the language from audio.** In automatic mode it
  listens in Hindi after a Hindi reply and in Indian English otherwise. Whisper
  (`STT_PROVIDER=groq_whisper`) detects the language from the audio.
- **Provider dependency.** Real answers need an LLM key. Groq's free plan allows about 100 requests
  a day per model, and model choice matters (20/20 against 13/20 in the live runs).
- **Not production-ready.**
  - There is no login and no rate limiting.
  - Sessions are kept in server memory, so they are lost on restart and limited to one process.
  - Tickets are stored in SQLite, with no staff dashboard.
  - Emails are sent during the request, so a slow Gmail delays the reply (up to 10 s per email).
    An email that failed is retried only when the same ticket is submitted again.
- **Testing by another real person is still pending.** So are real voice conversations with a
  real microphone and speakers, Whisper, and browsers other than Chrome and Edge. The automated
  checks simulate speech.
- **Real Gmail delivery is checked by hand.** The automated tests use a fake Google. Sending
  through a real Gmail account needs your own OAuth client and sign-in.

The full list is in **[docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md)**.

## Using the app

The page has three views. They share **one** conversation: the same session, history and chat log.

| View | What it shows |
|---|---|
| **Welcome** | Silent. Choose **Start conversation** (Mira introduces herself, then listens) or **Continue with text chat** |
| **Voice** | Mira's circle, what she is doing ("Listening…", "Thinking…", "Mira is speaking"), a live caption, and **Mute mic · Mute Mira · Text chat · End**. The transcript sits beside it, or behind **Show transcript** on a phone |
| **Text chat** | The chat, the message box with dictation, the voice-conversation button (sound-wave icon), example questions and **Check a ticket** |

| On screen | What it does |
|---|---|
| Mira's circle (voice view) | Tap to start, to interrupt Mira while she speaks, to send now instead of waiting for a pause, or to continue after a pause |
| Message box and send button | Type instead (Enter sends, Shift + Enter adds a line) |
| Microphone button (text chat) | Dictation: speak, then check the words in the box before sending |
| Sound-wave button (text chat) | Switch to the voice conversation, keeping the conversation |
| Activity bar above the box | Shows what is happening now: "Processing your question…", "Searching placement records…", "Creating your support ticket…". The tool steps are reported live by the server, not guessed. In voice mode the same steps appear under the circle |
| **Sources** under an answer | The exact records or FAQs the answer was based on, with a Demo data / Verified badge, the source and the last-updated date |
| Confirmation card | Shown before any ticket is created: Yes or No. In a voice conversation, saying "yes" or "haan, bana do" works too |
| Ticket created / Ticket status cards | Built from the database record (with a Copy button for the ID), not from the AI's wording |
| **Check a ticket** (side panel, or the "Check ticket status" example on a phone) | Looks a ticket up directly, without the AI |
| **Settings** (header) | Speech recognition language (**Auto-detect** by default), Mira's speaking speed, reading replies aloud in text chat, and interrupting Mira by speaking. Remembered in the browser |
| Clear chat | Starts a new conversation (not shown on the welcome screen, where there is nothing to clear) |

While an answer is being prepared, Send, Clear chat, the microphone and the examples are disabled,
so a question can't be sent twice. **Esc** interrupts Mira in voice mode, and cancels dictation or
stops speaking in text chat.

## Talking to Mira (voice conversation)

1. Press **Start conversation** (or the sound-wave button in text chat). The browser asks for the
   microphone the first time.
2. Speak. When you pause for about a second and a half, your turn ends: there is no Send button.
   If your words so far sound unfinished ("I want to know about…"), she waits about 3 seconds, and
   after she asks for your name, email or the problem, about 2.5 seconds. While you are still
   making sound (on desktop), she keeps listening.
3. Mira thinks (the circle spins, with the live step underneath), answers on screen and speaks.
   Then she listens again.
4. Interrupt her at any time by tapping the circle, or by starting to talk. Interrupting by voice
   works best with headphones, can be turned off in Settings, and is not used on phones (a tap works
   everywhere).
5. Press **Text chat** to continue typing in the same conversation, or **End** to stop the
   microphone.

A spoken message goes through **the same agent, tools and safety rules as a typed one.** The only
difference is `input_mode: "voice"`, which adds to the system prompt:
- the text may contain recognition mistakes, so if a word doesn't fit, the model should ask ("Did
  you mean computer vision internships?") instead of quietly using its own guess;
- replies are written for listening: one to three short sentences, no lists or symbols, a few
  opportunities named in one sentence, at most one question;
- when the page is unsure of the transcript (low confidence, a recording cut off at the time limit,
  or the first words after a voice interruption), the model is told to check names, emails and
  companies before acting on them.

Spoken emails such as "name dot surname at gmail dot com" are turned into an address by the
server when the ticket details are saved.

A ticket is created only after a clear yes, whether spoken or typed, by the same check in code.

What the voice loop handles:

| Situation | What Mira does |
|---|---|
| Browser blocks audio on page load | The welcome screen says so, and **Start conversation** plays her welcome after the click |
| Microphone blocked | Explained on the welcome screen before starting, where the browser can report it. If it happens mid-way, voice stops and **Switch to text chat** is offered |
| Nothing heard twice | Pauses ("tap the circle when you want to talk") instead of listening forever |
| Recognition or network failure twice | Pauses with the error and a **Try again** button |
| AI service fails twice in a row | Pauses with the error and **Try again**, instead of asking the student to keep talking |
| Tab goes to the background | Stops listening and pauses, so no microphone is left open unnoticed |
| Student talks for over 60 seconds | Recording stops, and a note says the end may be missing |
| No voice for the reply's language (often Hindi) | The reply stays on screen with a note; the conversation continues |
| Mute mic / Mute Mira | The microphone is really released, not just ignored / replies stay on screen only |
| The student asks something else in the middle of a ticket | Mira answers; the details stay saved, and she doesn't bring the ticket up again unless the student does |
| "Not now" / "forget the ticket" | The ticket is kept for later / its details are discarded and nothing is submitted |

The level meter that animates the circle and detects interruption measures loudness only. It does
not record, and nothing from it is uploaded.

## Languages

Mira replies in the language of the student's latest message: English, Hindi (Devanagari) or
Hinglish (Hindi in Roman letters, mixed with English). The server decides the language for every
message before the model is called (`backend/app/services/language.py`) and tells the model in the
system prompt. That decision considers:

- **Explicit requests** come first: "Achha, ab mujhe eligibility criteria Hindi mein samjhao." gives
  Hindi; "Please answer in English from now on" gives English.
- **The script:** mostly Devanagari letters mean Hindi.
- **Weighted evidence, not a single keyword list:**
  - Hindi function words and verb endings, sentence-final verbs and postpositions;
  - against English function words;
  - names, emails, IDs and campus terms (CGPA, batch, internship) count for neither.
- **Context:** a short or neutral message ("ok", "yes", a ticket ID) keeps the conversation's
  language. The previous language is only a fallback and never overrides a message that clearly
  shows a new one.

The response's `language_reason` (`request`, `script`, `words`, `context`, `default`) shows which rule
decided.

Speech follows the language:
- **Recognition:** in **Auto-detect** mode the browser's recognizer listens in Hindi (`hi-IN`) after
  a Hindi reply, and otherwise in Indian English (`en-IN`), which writes Hinglish in Roman letters as
  students type it. English spoken while it listens in Hindi can come back in Devanagari ("टेल मी
  मोर अबाउट…"); the detector recognises that as English, so Mira switches back. Whisper detects the
  language from the audio. A fixed language can be chosen in Settings if speech is often misheard.
- **The reply:** when the language changes, the model is told explicitly ("The student has just
  switched from English to Hinglish…"), because otherwise it tends to continue in the language of
  the earlier conversation.
- **Spoken replies:** the voice is chosen for the reply's language (see below).

## Dictation and speech recognition engines

In text chat, the microphone button is **dictation**: the words go into the message box to check
and correct before sending. Nothing is sent automatically. This is the better choice for details
such as email addresses.

1. Click the microphone and speak.
2. Click it again, or press **Done**, when you finish. You can also just stop talking.
3. **Check and correct the words, then send.** **Esc** or **Cancel** throws the recording away.

Both dictation and the voice conversation use one of these engines:

| | Browser (default) | Groq Whisper (optional) |
|---|---|---|
| Setting | `STT_PROVIDER=browser` | `STT_PROVIDER=groq_whisper` plus `GROQ_API_KEY` |
| Cost or key | None | Groq free tier (rate-limited), the same key as the LLM |
| Browsers | Chrome and Edge (Safari partly, Firefox not at all) | Any browser that can record audio (`MediaRecorder`) |
| Where the audio goes | The browser maker's speech service (Google for Chrome, Microsoft for Edge) | Recorded in the browser, sent to this server, then to Groq. Not stored |
| Languages | `en-IN` and `hi-IN`, chosen from the conversation's language (Hinglish uses `en-IN`) | Detected from the audio (`auto`). A result in Urdu script is retried as Hindi. A fixed language can be set |
| Quality signal | The browser's confidence score, when it gives one | Whisper's `no_speech_prob`, `avg_logprob` and `compression_ratio` |

What it handles:

- **Microphone blocked or missing.** A clear message says how to allow it, or to type instead.
- **Silence.** After about 8–10 seconds with nothing heard, it stops and says so. The Whisper
  engine never uploads a silent recording.
- **Poor quality.** A low-confidence result, or a known Whisper "phantom" phrase such as "Thank
  you for watching", comes with a warning to check it, repeat it or type.
- **Long input.** Recordings stop at 60 seconds, with a note. Transcripts are cut to the
  1,000-character message limit, with a note.
- **Pauses mid-sentence (browser engine).** After unfinished words ("about", "for the", "aur",
  "के") the turn waits about 3 s instead of 1.5 s. The words still being recognised when the turn
  ends are kept, not dropped.
- **A name or email said in parts (browser engine).** Chrome reports words late, so a turn used to
  end before the second part of "Muhammad … Wasim" arrived. Now, on desktop, the end of a turn is
  real silence (the microphone level shows the student is still talking). A recognizer that stops
  by itself mid-turn is restarted with the words kept, and a name, email or description gets 2.5 s.
- **Spelling hints (Whisper).** Company and role names from Mira's last reply are sent with the
  recording, so a follow-up such as "tell me about Demo Vision AI" is spelled the way she said it.
- **Room noise (Whisper).** Silence is measured against the room's own noise level, so a fan or
  traffic doesn't keep the recording open.
- **Recognition or network failure.** A plain message appears, and the microphone is ready to try
  again.

Limitations:

- **Hinglish recognition is best effort.** Neither engine has a Hinglish mode, so expect mixed
  scripts.
- The browser engine needs an internet connection.
- Company names and email addresses are the most common mistakes. Check them, or type them.

### Manual voice checklist

The automated tests simulate speech. Recognition quality, echo and voices can only be judged with a
real microphone and speakers. Try these in Chrome or Edge at http://localhost:8000:

| Try | Expected |
|---|---|
| Open the page for the first time | The welcome screen, silent. Press **Start conversation**: Mira says her one-sentence introduction once, then listens |
| Start a voice conversation: "Show AI internships for the 2027 batch", then pause | After about 1.5 s of silence Mira answers aloud, in a sentence (not a read-out list), then listens again |
| Say "I want to know about", pause for two seconds, then "computer vision internships" | One message with the whole sentence, not two |
| "Achha, ab mujhe eligibility criteria Hindi mein samjhao." | The reply is in Hindi (Devanagari), read by a Hindi voice, or a "No Hindi voice" note |
| Then ask a question in Hindi | Recognized in Hindi: the recognizer switched to `hi-IN` |
| "ok thanks" | Still answered in Hindi |
| Tap the circle while Mira speaks (or start talking, with headphones) | She stops at once and listens |
| Ask to raise a ticket, give your details, then say "haan, bana do" | One question at a time; ticket created only after the yes. "Yes but change my email" is not taken as a yes |
| Asked for your name, say your first name, pause for about two seconds, then your surname (desktop) | One message with the whole name; the summary shows it whole and the email is asked for once |
| Say a long sentence slowly, with a short pause mid-way after a word that sounds finished (desktop) | One message, not two |
| During a ticket, say your email aloud: "test dot student at example dot com" | Saved as `test.student@example.com` (check it in the summary) |
| During a ticket, say "leave it, what documents do I need?", then later "let's finish my ticket" | She answers the question, doesn't mention the ticket again, then carries on without asking for saved details again |
| Stay silent twice | Pauses: "tap the circle when you want to talk" |
| Press **Text chat** and type a follow-up | Same conversation, same language, same draft ticket |
| Switch to another tab while Mira listens | It pauses; tap the circle to continue |
| Block the microphone in the address bar, then reload | The welcome screen explains it before you start |
| Turn off Wi-Fi (browser engine) | A plain message; after two failures it pauses with **Try again** |
| In text chat, dictate "my email is test dot student at example dot com" | Transcript in the box to correct before sending |

## Spoken replies (text-to-speech)

It works like this:
- **In a voice conversation** Mira speaks every reply. **Mute Mira** keeps replies on screen only.
- **In text chat** replies are silent by default. Every answer has a **Listen / Stop** button, and
  **Read replies aloud in text chat** in Settings turns automatic reading on.
- **Mira's speaking speed** in Settings offers Slow, Normal or Fast. Settings are remembered in the
  browser.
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
- Among equally good voices, a female voice is preferred, so Mira sounds like one person.
  Language and quality always come first.

Available voices depend on the browser and the operating system:
- Edge has natural online voices, including Hindi.
- Desktop Chrome usually adds online Google voices.
- Windows on its own may only have US English voices unless a language pack is installed.

### Manual speech checklist

Try these in Chrome or Edge at http://localhost:8000, with sound on:

| Try | Expected |
|---|---|
| Ask anything in a voice conversation | The answer appears, then is read aloud while the circle pulses |
| Ask in Hindi (Devanagari) | Read by a Hindi voice, or a "No Hindi voice" note if none is installed |
| Ask in Hinglish | Read by an Indian English voice (pronunciation is best effort) |
| A long answer | About a minute is read, then "the rest is on screen", with no cut-off mid-sentence |
| In text chat, press **Listen**, then **Stop** | Starts reading; stops at once |
| Set Mira's speaking speed to Slow | The next answer is read more slowly |
| Turn on **Read replies aloud in text chat** | New text-chat answers are read automatically |

## Data notice

The placement records and FAQs shipped with this project are **demo data**. The companies are
fictional, and nothing in them is a real college notice, eligibility rule or deadline. The page
labels them as demo data under **Sources** and in the welcome-screen note; Mira doesn't repeat
that in every answer, but says it honestly when asked whether something is official. FAQ answers are general guidance, and students
should confirm details with their Training & Placement cell.
