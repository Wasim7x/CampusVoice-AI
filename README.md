# CampusConnect: AI Campus Helpdesk Voice Agent

CampusConnect is a multilingual (English, Hindi, Hinglish) voice assistant for college students.
It answers placement questions from a curated knowledge base, helps students raise support tickets,
and speaks its answers back.

> **Status: Stage 1, project skeleton.** The UI and API are connected, and chat replies are
> **mock placeholders**. The AI agent, ticket system, placement search and voice features are added
> in later stages.

## Tech stack

FastAPI · Pydantic · SQLite (from Stage 2) · plain HTML/CSS/JavaScript · configurable LLM
provider (Groq or Gemini, from Stage 3) · browser or Whisper speech-to-text · browser text-to-speech.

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

## Project structure

```text
backend/app/
  main.py      app factory: settings, error handlers, routers, static frontend
  api/         HTTP routes (/api/health, /api/chat)
  core/        configuration (.env), error handling, logging
  schemas/     Pydantic request/response models
  services/    business logic (Stage 1: mock responder)
frontend/      index.html (served at /), css/ and js/ (served under /static)
tests/         pytest suite
```

## Configuration

All settings live in `.env` (see `.env.example`). `.env` is git-ignored: never commit API keys.

| Variable | Values | Default |
|----------|--------|---------|
| `LLM_PROVIDER` | `mock`, `groq`, `gemini` | `mock` |
| `LLM_MODEL` | a tool-calling model from your provider | *(empty)* |
| `GROQ_API_KEY` / `GEMINI_API_KEY` | your key | *(empty)* |
| `STT_PROVIDER` | `browser`, `groq_whisper` | `browser` |

## Data notice

Placement records used by this project are **demo data**, not real college notices.
