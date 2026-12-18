# CampusConnect: AI Campus Helpdesk Voice Agent

CampusConnect is a multilingual (English, Hindi, Hinglish) voice assistant for college students.
It answers placement questions from a curated knowledge base, helps students raise support tickets,
and speaks its answers back.

> **Status: Stage 5, safe agent tools.** Chat is answered by a configurable LLM (Groq or Gemini)
> with conversation memory and strict no-invention rules. The agent can search placement records
> and FAQs, look up companies, raise support tickets (only after the student confirms) and check
> ticket status, all through validated, registered tools. Voice is added in Stages 6–7. Without an
> API key the app runs in **mock mode**.

## Tech stack

FastAPI · Pydantic · SQLAlchemy + SQLite · plain HTML/CSS/JavaScript · configurable LLM
provider (Groq or Gemini via their OpenAI-compatible APIs) · browser or Whisper speech-to-text ·
browser text-to-speech.

## Connect an AI model

1. Create a free API key at https://console.groq.com/keys (or Google AI Studio for Gemini).
2. In `.env` set, for example:
   ```
   LLM_PROVIDER=groq
   LLM_MODEL=llama-3.3-70b-versatile
   GROQ_API_KEY=your-key-here
   ```
   Copy the model name exactly from your provider's current model list.
3. Restart the server. The status pill shows `Online · AI: groq`, and `/api/health` shows `"ready": true`.

Optional live check (makes about 45 real API calls and prints the conversations, including the
tools the agent used and any ticket awaiting confirmation):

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

## Run tests

```powershell
.venv\Scripts\python -m pytest
```

Tests use an in-memory or temporary database and never touch `data/campusconnect.db`.
Agent tests use a scripted fake LLM, so they need no API key or network.

## API

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/health` | Server, database and provider status (never key values) |
| POST | `/api/chat` | One agent turn: `{session_id, message}` → `{reply, language, source, events, pending_ticket}` |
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

## Project structure

```text
backend/app/
  main.py      app factory: settings, database, error handlers, routers, static frontend
  api/         HTTP routes (/api/health, /api/chat, /api/tickets, /api/placements, /api/faqs)
  core/        configuration (.env), error handling, logging, privacy helpers
  database/    SQLAlchemy engine, session, table creation
  models/      ORM models (Ticket)
  prompts/     system prompt plus knowledge and ticket rules (markdown, no code changes needed)
  schemas/     Pydantic request/response models
  services/    business logic: agent loop, LLM providers (llm/), session memory,
               language detection, ticket service, confirmation check, placement and FAQ
               search, JSON data loader
  tools/       tool registry, knowledge tools and ticket tools (the only actions the LLM can request)
frontend/      index.html (served at /), css/ and js/ (served under /static)
data/          placement_records.json and faqs.json (DEMO DATA); runtime SQLite database (git-ignored)
scripts/       validate_data.py: check the knowledge files
tests/         pytest suite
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
| `DATABASE_URL` | SQLAlchemy URL | `data/campusconnect.db` |
| `ALLOWED_EMAIL_DOMAINS` | comma-separated domains | *(empty = any)* |
| `PLACEMENT_DATA_FILE` / `FAQ_DATA_FILE` | path to a JSON file | `data/placement_records.json` / `data/faqs.json` |

## Data notice

Placement records and FAQs shipped with this project are **demo data**: the companies are
fictional, and nothing in them is a real college notice, eligibility rule or deadline. The
assistant labels them as demo data in its answers. FAQ answers are general guidance; students
should confirm details with their Training & Placement cell.
