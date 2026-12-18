# CampusConnect: AI Campus Helpdesk Voice Agent

CampusConnect is a multilingual (English, Hindi, Hinglish) voice assistant for college students.
It answers placement questions from a curated knowledge base, helps students raise support tickets,
and speaks its answers back.

> **Status: Stage 9, integration tested.** Chat is answered by a configurable LLM (Groq or Gemini)
> with conversation memory and strict no-invention rules. The agent can search placement records
> and FAQs, look up companies, raise support tickets (only after the student confirms) and check
> ticket status, all through validated, registered tools. Students can speak their question (the
> transcript goes into the message box to check and edit before sending) and hear the answer read
> aloud. The page shows each step as it happens, the sources behind every placement answer, and a
> direct ticket-status lookup. Without an API key the app runs in **mock mode**. See
> [docs/TESTING.md](docs/TESTING.md) for test results and
> [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md) for what is not done or not verified yet.

## Tech stack

FastAPI · Pydantic · SQLAlchemy + SQLite · plain HTML/CSS/JavaScript · configurable LLM
provider (Groq or Gemini via their OpenAI-compatible APIs) · browser or Whisper speech-to-text ·
browser text-to-speech.

## Connect an AI model

1. Create a free API key at https://console.groq.com/keys (or Google AI Studio for Gemini).
2. In `.env` set, for example:
   ```
   LLM_PROVIDER=groq
   LLM_MODEL=openai/gpt-oss-120b
   GROQ_API_KEY=your-key-here
   ```
   Copy the model name exactly from your provider's current model list (Groq retired
   `llama-3.3-70b-versatile` for free accounts in August 2026). Free-tier limits are low (per
   minute and per day, for your whole Groq organization), and every message sends the system
   prompt and tool definitions (about 3,000–4,000 tokens per model call), so a few questions in
   quick succession can hit the per-minute limit; the student then sees "too many requests, please
   wait a few seconds".
3. Restart the server. The status pill shows `Online · AI: groq`, and `/api/health` shows `"ready": true`.

Optional live check (makes about 55 real API calls and prints the conversations, including the
tools the agent used and any ticket awaiting confirmation). It pauses between turns to stay within
free-tier rate limits, so it takes about 10 minutes; set `LIVE_LLM_PAUSE_SECONDS=0` on a paid plan:

```powershell
$env:RUN_LIVE_LLM = "1"; .venv\Scripts\python -m pytest tests/test_live_llm.py -s; Remove-Item Env:RUN_LIVE_LLM
```

## Run locally (Windows, PowerShell)

```powershell
# 1. Create the virtual environment and install dependencies (once)
py -m venv .venv
.venv\Scripts\python -m pip install -r backend\requirements-dev.txt

# 2. Create your config file (once). The defaults run in mock mode with no API key.
Copy-Item .env.example .env

# 3. Start the server
.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --reload
```

Then open **http://localhost:8000**. Use this URL rather than opening `index.html` directly,
because the page talks to the API on the same server.

- API docs (Swagger UI): http://localhost:8000/docs
- Health check: http://localhost:8000/api/health

On macOS or Linux, replace `.venv\Scripts\python` with `.venv/bin/python`.

## Using the app

| On screen | What it does |
|---|---|
| Microphone button | Speak a question; the words appear in the box to check before sending |
| Message box and send button | Type instead (Enter sends, Shift + Enter adds a line) |
| Activity bar above the box | Says what is happening now: "Processing your question…", "Searching placement records…", "Creating your support ticket…", "Speaking the answer…" (with Stop). The tool steps are reported live by the server, not guessed |
| **Sources** under an answer | The exact records or FAQs the answer was based on, with a Demo data / Verified badge, the source and the last-updated date |
| Confirmation card | Shown before any ticket is created: Yes or No |
| Ticket created / Ticket status cards | Built from the database record (with a Copy button for the ID), not from the AI's wording |
| **Check a ticket** (side panel, or the "Check ticket status" example on a phone) | Looks a ticket up directly, without the AI |
| Voice replies on/off, Reply speed, Listen / Stop | Spoken answers (see below) |
| Clear chat | Starts a new conversation |

While an answer is being prepared, Send, the microphone and the examples are disabled, so a
question can't be sent twice. **Esc** cancels listening or stops speaking. Without speech support
in the browser, the voice controls are disabled with an explanation and typing still works.

## Run tests

```powershell
.venv\Scripts\python -m pytest
```

Tests use an in-memory or temporary database and never touch `data/campusconnect.db`.
Agent tests use a scripted fake LLM, so they need no API key or network.

[docs/TESTING.md](docs/TESTING.md) has the full test matrix (functional, edge cases, security),
the browser checks, the bugs fixed in Stage 9 and what is not tested yet.
[docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md) lists the known limitations.

## API

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/health` | Server, database and provider status (never key values) |
| POST | `/api/chat` | One agent turn: `{session_id, message, input_mode}` → `{reply, speech_text, language, source, events, pending_ticket}`. `input_mode` is `text` (default) or `voice`; `speech_text` is the reply prepared for reading aloud |
| POST | `/api/chat/stream` | The same turn, as newline-delimited JSON: a `{"type": "tool", "tool": ...}` line as each tool starts, then `{"type": "result", "data": ...}` (same body as `/api/chat`) or `{"type": "error", ...}`. Used by the page for live progress |
| POST | `/api/stt?language=en\|hi\|hinglish` | Transcribe a recording (raw audio body, max 5 MB) with Groq Whisper. Only when `STT_PROVIDER=groq_whisper` |
| DELETE | `/api/chat/sessions/{session_id}` | Forget a conversation (used by "Clear chat") |
| POST | `/api/tickets` | Create a support ticket: `201` when new, `200` with `"duplicate": true` for a repeat |
| GET | `/api/tickets/{ticket_id}` | Ticket status: no name, masked email; ID case and dash are optional |
| GET | `/api/placements` | Read-only placement search with the same filters the agent uses |
| GET | `/api/placements/company/{company}` | All records for one company (or close-name suggestions) |
| GET | `/api/faqs?query=...` | General-guidance FAQ search |

Example ticket request:

```json
{
  "student_name": "Demo Student",
  "email": "demo.student@example.com",
  "category": "placement_registration",
  "description": "The placement registration page shows an error when I submit."
}
```

Categories: `placement_registration`, `eligibility`, `documents`, `technical`, `other`.
Ticket IDs look like `CC-7K4M2Q`. Tickets are **application-level demo tickets** and are not sent
to any college office. To reset all tickets, stop the server and delete `data/campusconnect.db`.

## Placement data and retrieval

Placement records live in `data/placement_records.json` and FAQs in `data/faqs.json`.
**All shipped records are DEMO DATA** (fictional companies, `verified: false`).

How a placement question is answered:

1. The student asks, for example, "2027 batch ke liye AI wali internship batao".
2. The LLM does not answer from memory. It calls the `search_placement_records` tool with
   English filters: `{"role_keywords": "AI", "job_type": "internship", "batch": "2027"}`.
3. The tool validates the filters (batch must be a year, CGPA 0–10, unknown fields rejected), and
   the placement service applies them to the validated records. This is an exact, structured
   search with no vector database.
4. Matching records come back with `source`, `last_updated`, `verified`, a `verification_label`
   and `deadline_status`. Missing values come back as "not specified".
5. The LLM writes the answer only from those records, says when they are DEMO DATA, and says so
   when nothing matched.

Filters: company, role keywords, job type, batch, the student's CGPA, required skills, location,
`verified_only`, `has_deadline`, and `include_closed` (records whose deadline has passed are
hidden by default). Role keywords match whole words, so "AI" does not match "Chennai".

Try it without an API key: http://localhost:8000/api/placements?role_keywords=AI&job_type=internship&batch=2027
(or use the Swagger UI at `/docs`).

### Adding or updating records

1. Edit `data/placement_records.json`. Each record needs `id`, `company`, `role`, `job_type`
   (`internship` or `full_time`), `eligible_batches`, `source`, `last_updated` and `verified`.
2. Mark a record `verified: true` only if it comes from an official source, and name that source.
   A record whose source mentions DEMO can never be verified: validation rejects it.
3. Check the file:
   ```powershell
   .venv\Scripts\python scripts\validate_data.py
   ```
4. No restart is needed. The server reloads the file on the next question. If an edit is invalid,
   the server logs the error and keeps serving the last valid version.

## Agent tools and safety

The LLM never touches the database, SQL, the shell or settings. It can only ask for one of these
registered tools, and every request is validated before anything runs:

| Tool | What it does |
|------|--------------|
| `search_placement_records` | Filtered placement search (read-only) |
| `get_company_details` | All records for one company (read-only) |
| `search_faqs` | General-guidance FAQ search (read-only) |
| `prepare_support_ticket` | Validates name, email, category and description, and saves a **draft**. Creates nothing. |
| `create_support_ticket` | Creates the drafted ticket through `TicketService`. Takes no arguments. |
| `cancel_support_ticket` | Discards the draft |
| `get_ticket_status` | Looks up a ticket by ID (no name, masked email) |

How a tool call is handled (`backend/app/tools/registry.py`):

- An unknown tool name is refused.
- Arguments that are not valid JSON are refused.
- Arguments are validated with Pydantic, and unknown fields are rejected. The ticket tool uses
  the same `TicketCreate` model as the REST API.
- A failure is sent back to the model as an error message, which the model must pass on honestly.
- Internal error details stay in the server log.

### Ticket confirmation is enforced in code

1. The agent collects the four details and calls `prepare_support_ticket`.
2. It reads the summary back and asks **"Would you like me to create this support ticket?"** The
   API returns the draft as `pending_ticket`, and the page shows it with Yes / No buttons.
3. `create_support_ticket` only works when:
   - a draft exists;
   - the draft was shown in the **previous** turn, so it can't be prepared and created in one reply;
   - the student's message is a clear yes.

   The yes check is a fixed word list for English, Hindi and Hinglish, so "yes but change my
   email" doesn't count. A "no" discards the draft. A draft that isn't answered right away expires.
4. The ticket is created from exactly the details the student saw, and the tool returns the real
   database record. The "Ticket created" card on the page is built from that record, not from the
   model's text.
5. If a reply mentions a ticket ID that no tool returned and the student never typed, the reply
   is replaced with an honest message, so an invented ID is never shown.

## Voice input (speech-to-text)

Click the microphone, speak, then click it again (or **Done**). You can also just stop talking.
The words appear in the message box, where you can **check and correct them before sending**.
Nothing is sent automatically. Use the language selector under the box to choose English,
हिन्दी (Hindi) or Hinglish. **Esc** or **Cancel** throws the recording away.

A spoken question goes through **the same agent, tools and safety rules as a typed one**. There is
no separate voice logic. The only difference is `input_mode: "voice"`, which adds one line to the
system prompt: the text may contain recognition mistakes, so ask the student to repeat or type if
it is unclear, and read spoken emails such as "name dot surname at gmail dot com" carefully.

### Two speech engines

| | Browser (default) | Groq Whisper (optional) |
|---|---|---|
| Setting | `STT_PROVIDER=browser` | `STT_PROVIDER=groq_whisper` plus `GROQ_API_KEY` |
| Cost or key | None | Groq free tier (rate-limited), same key as the LLM |
| Browsers | Chrome and Edge (Safari partly, Firefox not at all) | Any browser that can record audio (`MediaRecorder`) |
| Where the audio goes | To the browser maker's speech service (Google for Chrome, Microsoft for Edge) | Recorded in the browser, sent to this server, then to Groq. Not stored |
| Languages | `en-IN` and `hi-IN`; Hinglish uses `en-IN` | `en` and `hi`; Hinglish lets Whisper detect the language, with a hint to write Hindi in Roman script |
| Quality signal | The browser's confidence score, when it gives one | Whisper's `no_speech_prob`, `avg_logprob` and `compression_ratio` |

If Whisper is selected but not configured (no key), the page falls back to the browser engine.
If neither engine is available, the microphone button is disabled with an explanation, and typing
still works.

### What it handles

- **Microphone blocked or missing**: a clear message saying how to allow it, or to type instead.
- **Silence**: after about 8–10 seconds with nothing heard, it stops and says so. The Whisper
  engine does not upload a silent recording at all.
- **Poor quality**: a low-confidence result, or a known Whisper "phantom" phrase such as
  "Thank you for watching", is still placed in the box but with a warning to check it, repeat it
  or type.
- **Long input**: recordings stop at 60 seconds, and transcripts are cut to the 1,000-character
  message limit with a note.
- **Recognition or network failure**: a plain message, and the microphone is ready to try again.

### Limitations

- **Hinglish recognition is best effort.** Neither engine has a dedicated Hinglish mode. Expect
  mixed scripts, and English words written in Devanagari (or the reverse). Editing the transcript
  is the safety net.
- The browser engine needs an internet connection, and the page must be served from `localhost`
  or `https` (browsers block the microphone on plain `http` elsewhere).
- Accuracy drops with background noise, strong accents and very short or very long clips.
- Company names and email addresses are the most common mistakes. Always check them before
  sending, especially for support tickets.

### Manual voice checklist

Automated tests cover the logic with simulated speech, but recognition quality can only be judged
with a real microphone. Try these on Chrome at http://localhost:8000:

| Try | Expected |
|---|---|
| English: "Show AI internships for the 2027 batch" | Transcript in the box; sending gives the same answer as typing it |
| Hindi (selector on हिन्दी): "प्लेसमेंट के लिए कौन से दस्तावेज़ चाहिए?" | Devanagari transcript; reply in Hindi |
| Hinglish: "2027 batch ke liye AI internship batao" | Usable transcript (script may vary); edit if needed |
| Speak with a fan or music in the background | Transcript, possibly with a "please check" warning |
| Click the mic and stay silent | "I didn't hear anything…" after about 10 seconds |
| Block the microphone in the address bar, then click the mic | "Microphone permission is required…" |
| Talk for over a minute | Stops at 60 seconds, keeps what was heard |
| Turn off Wi-Fi and use the browser engine | "Speech recognition couldn't reach its service…" |

## Spoken replies (text-to-speech)

Answers are read aloud as they arrive. Every answer has a **Listen / Stop** button, **Esc** stops
playback, and the **Voice replies** button in the header turns automatic reading on or off. Under
the message box, **Reply speed** offers Slow, Normal or Fast. Both settings are remembered in the
browser.

- **Provider:** the browser's built-in speech synthesis (Web Speech API). It is free, needs no key
  and has no server cost, so there are no new credentials in `.env`.
- **The text always comes first.** The answer is shown before any audio starts. If speech fails,
  the text stays and a short note explains why.
- **Only answers are spoken.** Error notices are never read out, and the server never sends
  developer details to the page.

### What is read aloud

The server sends `speech_text` with every reply, a copy prepared for listening by
`backend/app/services/speech_text.py`. The text on screen is not changed.

| In the reply | Read aloud as |
|---|---|
| `**bold**`, `# headings`, `- bullets`, tables | Plain words, with a pause after each line |
| `https://...` | "the link shown on screen" (in the reply's language) |
| Code blocks, JSON, tool names like `search_placement_records` | Dropped, or read as plain words |
| Emoji and symbols (✅ 🎓 →) | Dropped |
| `CC-7K4M2Q` | "C C 7 K 4 M 2 Q", so it can be written down |
| `2026-12-31` | "31 December 2026" or "31 दिसंबर 2026" |
| `DEMO DATA` | "demo data" |
| Very long answers | The first minute or so, then "The rest of the answer is on screen." |

### Voices, languages and browsers

| Reply | Voice used (first one available) |
|---|---|
| English | Indian English, then British or US English |
| Hindi (Devanagari) | A Hindi voice (`hi-IN`) |
| Hinglish (Roman script) | Indian English, then Hindi, then any English voice |

Neural, natural or online voices are preferred when installed.

- Available voices depend on the browser and the operating system:
  - **Chrome** (desktop) usually adds online Google voices, including Hindi. They need an internet
    connection and did not appear in headless Chrome during testing.
  - **Microsoft Edge** has natural online voices, including Hindi (`hi-IN`).
  - **Windows** on its own may have only US English voices unless a language pack is added.
  - **Android and iPhone** use the phone's own voices.
- **No Hindi voice installed:** a Hindi answer is not read by an English voice, which would sound
  like nonsense. The page shows a note instead. To get Hindi speech, use Edge, or add the Hindi
  speech pack in Windows settings.
- **Hinglish is best effort.** No browser has a Hinglish voice. Roman-script Hindi read by an
  Indian English voice is understandable, but the pronunciation is not perfect.
- Long answers are spoken in short pieces, because Chrome can cut off long speech after about
  15 seconds.
- Speech stops when you press the microphone (so it doesn't hear the answer), send a new
  question, clear the chat, or leave the page.

### Manual speech checklist

Try these in Chrome or Edge at http://localhost:8000, with sound on:

| Try | Expected |
|---|---|
| Ask anything in English | The answer appears, then is read aloud; the button shows **Stop** while speaking |
| Ask in Hindi (Devanagari) | Read by a Hindi voice, or a "No Hindi voice" note if none is installed |
| Ask in Hinglish | Read by an Indian English voice (pronunciation is best effort) |
| A long answer | About a minute is read, then "the rest is on screen"; no cut-off mid-sentence |
| Press **Stop**, then **Listen** | Stops at once; Listen plays it again from the start |
| Press the microphone while it speaks | Speech stops before listening starts |
| Set Reply speed to Slow | The next answer is read more slowly |
| Turn **Voice replies** off | New answers are silent; Listen still works |

## Project structure

```text
backend/app/
  main.py      app factory: settings, database, error handlers, routers, static frontend
  api/         HTTP routes (/api/health, /api/chat, /api/stt, /api/tickets, /api/placements, /api/faqs)
  core/        configuration (.env), error handling, logging, privacy helpers
  database/    SQLAlchemy engine, session, table creation
  models/      ORM models (Ticket)
  prompts/     system prompt plus knowledge and ticket rules (markdown, no code changes needed)
  schemas/     Pydantic request/response models
  services/    business logic: agent loop, LLM providers (llm/), session memory,
               language detection, ticket service, confirmation check, placement and FAQ
               search, JSON data loader, Whisper speech-to-text (stt.py), spoken
               copy of replies (speech_text.py)
  tools/       tool registry, knowledge tools and ticket tools (the only actions the LLM can request)
frontend/      index.html (served at /), css/ and js/ (served under /static):
               app.js page controller · api.js server calls (incl. the progress stream) ·
               cards.js ticket cards and sources · format.js safe formatting of answers ·
               stt.js microphone and speech recognition · tts.js spoken replies
data/          placement_records.json and faqs.json (DEMO DATA); runtime SQLite database (git-ignored)
scripts/       validate_data.py: check the knowledge files
tests/         pytest suite
docs/          TESTING.md (test matrix and results), KNOWN_LIMITATIONS.md,
               TESTER_GUIDE.md and FEEDBACK_TEMPLATE.md (real-person testing)
```

## Configuration

All settings live in `.env` (see `.env.example`). `.env` is git-ignored: never commit API keys.

| Variable | Values | Default |
|----------|--------|---------|
| `LLM_PROVIDER` | `mock`, `groq`, `gemini` | `mock` |
| `LLM_MODEL` | a tool-calling model from your provider | *(empty)* |
| `GROQ_API_KEY` / `GEMINI_API_KEY` | your key | *(empty)* |
| `LLM_TEMPERATURE` / `LLM_MAX_TOKENS` / `LLM_TIMEOUT_SECONDS` | tuning | `0.2` / `1024` / `20` |
| `STT_PROVIDER` | `browser`, `groq_whisper` | `browser` |
| `STT_MODEL` | Groq speech model, e.g. `whisper-large-v3` or `whisper-large-v3-turbo` | `whisper-large-v3` |
| `STT_TIMEOUT_SECONDS` / `STT_BASE_URL` | Whisper tuning / endpoint override | `30` / Groq's endpoint |
| `DATABASE_URL` | SQLAlchemy URL | `data/campusconnect.db` |
| `ALLOWED_EMAIL_DOMAINS` | comma-separated domains | *(empty = any)* |
| `PLACEMENT_DATA_FILE` / `FAQ_DATA_FILE` | path to a JSON file | `data/placement_records.json` / `data/faqs.json` |

## Data notice

Placement records and FAQs shipped with this project are **demo data**: the companies are
fictional, and nothing in them is a real college notice, eligibility rule or deadline. The
assistant labels them as demo data in its answers. FAQ answers are general guidance; students
should confirm details with their Training & Placement cell.
