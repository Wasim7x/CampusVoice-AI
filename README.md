# CampusConnect: AI Campus Helpdesk Voice Agent

CampusConnect is a multilingual (English, Hindi, Hinglish) voice assistant for college students.
It answers placement questions from a curated knowledge base, helps students raise support tickets,
and speaks its answers back.

> **Status: Stage 3, text AI agent.** Chat is answered by a configurable LLM (Groq or Gemini)
> with conversation memory and strict no-invention rules. Support tickets can be created and looked
> up through the API. The agent does not yet have placement search or ticket tools (Stages 4–5),
> and voice is added in Stages 6–7. Without an API key the app runs in **mock mode**.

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

Optional live check (makes about 10 real API calls and prints the conversations):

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
| POST | `/api/chat` | One agent turn: `{session_id, message}` → `{reply, language, source, events}` |
| DELETE | `/api/chat/sessions/{session_id}` | Forget a conversation (used by "Clear chat") |
| POST | `/api/tickets` | Create a support ticket: `201` when new, `200` with `"duplicate": true` for a repeat |
| GET | `/api/tickets/{ticket_id}` | Ticket status: no name, masked email; ID case and dash are optional |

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

## Project structure

```text
backend/app/
  main.py      app factory: settings, database, error handlers, routers, static frontend
  api/         HTTP routes (/api/health, /api/chat, /api/tickets)
  core/        configuration (.env), error handling, logging, privacy helpers
  database/    SQLAlchemy engine, session, table creation
  models/      ORM models (Ticket)
  prompts/     system prompt for the agent (markdown, edited without touching code)
  schemas/     Pydantic request/response models
  services/    business logic: agent loop, LLM providers (llm/), session memory,
               language detection, ticket service, mock responder
  tools/       tool registry: the only actions the LLM can request (tools added in Stages 4–5)
frontend/      index.html (served at /), css/ and js/ (served under /static)
data/          runtime SQLite database (git-ignored)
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

## Data notice

Placement records used by this project are **demo data**, not real college notices.
