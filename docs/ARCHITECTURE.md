# CampusConnect architecture

CampusConnect is one FastAPI app. It serves the page and the API from the same server, keeps
tickets in SQLite, reads placement data from JSON files, and talks to one LLM provider over HTTP.
There is one agent loop, one tool registry, no background workers and no other services.

## Overall architecture

```mermaid
flowchart LR
    subgraph Browser["Browser (plain HTML, CSS, JS modules)"]
        UI["Chat page<br/>app.js, cards.js, format.js"]
        STT["Speech input<br/>stt.js"]
        TTS["Spoken replies<br/>tts.js (speechSynthesis)"]
    end

    subgraph Server["FastAPI server (one process)"]
        API["API routes<br/>/api/chat/stream, /api/chat,<br/>/api/tickets, /api/stt, /api/health"]
        AGENT["Agent loop<br/>services/agent.py"]
        SESS["Session store (in memory)<br/>history + ticket draft"]
        REG["Tool registry<br/>validates every tool call"]
        KT["Knowledge tools<br/>placements, companies, FAQs"]
        TT["Ticket tools<br/>prepare, create, cancel, status"]
        PS["Placement and FAQ services"]
        TS["TicketService<br/>SQLAlchemy ORM"]
    end

    JSON[("data/*.json<br/>DEMO DATA")]
    DB[("SQLite<br/>data/campusconnect.db")]
    LLM["LLM provider<br/>Groq or Gemini<br/>(OpenAI-compatible API)"]
    WH["Groq Whisper<br/>(optional)"]
    BSR["Browser speech service<br/>(Chrome or Edge)"]

    UI -- "JSON / NDJSON over HTTP" --> API
    STT -- "default engine" --> BSR
    STT -- "audio, only in Whisper mode" --> API
    API --> AGENT
    AGENT <--> SESS
    AGENT <-->|"messages + tool schemas"| LLM
    AGENT --> REG
    REG --> KT --> PS --> JSON
    REG --> TT --> TS --> DB
    API -- "/api/stt" --> WH
    API -- "reply + speech_text" --> UI
    UI --> TTS
```

Main points:

- **The LLM never touches data directly.** It sees the conversation and a list of tool schemas.
  To do anything it must ask for a tool. The registry checks the name and the arguments before any
  code runs.
- **Voice and text use the same path.** Speech is turned into text in the browser (or by Whisper),
  the student checks it, and it is sent as a normal chat message with `input_mode: "voice"`.
- **Cards come from data, not wording.** The "Ticket created" card, the ticket status card and the
  **Sources** list under an answer are built from tool results the server returns, not from the
  model's text.

How `create_app()` in `backend/app/main.py` wires it together:

| Built at startup | What it is |
|---|---|
| `settings` | `Settings` from `.env` (pydantic-settings). Keys are `SecretStr` |
| `engine`, `session_factory` | SQLAlchemy engine for SQLite; tables are created in the lifespan hook |
| `llm` | `MockLLMProvider`, `UnconfiguredLLMProvider` (a provider is chosen but the key or model is missing) or `OpenAICompatibleProvider` |
| `placements`, `faqs` | Services over `JsonDataSource`, which validates the JSON files and reloads them when they change |
| `tool_registry` | 3 knowledge tools and 4 ticket tools |
| `sessions` | In-memory `SessionStore` |
| `stt` | Whisper client, used only when `STT_PROVIDER=groq_whisper` |
| `system_template` | `prompts/system_prompt.md`, loaded once |

## Frontend and backend communication

The page is served by FastAPI at `/`, with its files under `/static`, so the page and the API share
an origin and no CORS setup is needed. All calls go through `frontend/js/api.js`.

| Call | When |
|---|---|
| `GET /api/health` | On page load and every 30 seconds: drives the status pill and tells the page which speech engine to use |
| `POST /api/chat/stream` | Every chat message |
| `POST /api/stt` | Only in Whisper mode, with the raw recording as the body |
| `GET /api/tickets/{id}` | The **Check a ticket** form (does not go through the AI) |
| `DELETE /api/chat/sessions/{id}` | **Clear chat** |

### A chat turn, step by step

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant A as FastAPI /api/chat/stream
    participant G as Agent loop
    participant L as LLM provider
    participant R as Tool registry

    B->>A: {session_id, message, input_mode}
    A->>A: Lock the session (409 if a turn is already running)
    A-->>B: HTTP 200, NDJSON stream starts
    A->>G: run_turn() in a worker thread
    G->>L: system prompt + last 24 messages + new message + tool schemas
    L-->>G: tool call, e.g. search_placement_records {...}
    G-->>B: {"type":"tool","tool":"search_placement_records"}
    G->>R: execute(call)
    R-->>G: {"ok": true, "data": {...records...}}
    G->>L: same messages + tool result
    L-->>G: final text
    G->>G: Check ticket IDs, save the turn to history
    G-->>B: {"type":"result","data":{reply, speech_text, language, events, pending_ticket}}
    A->>A: Unlock the session
    B->>B: Show text, sources and cards, then speak speech_text
```

- The browser generates a random `session_id` per conversation and keeps it in `localStorage`
  along with the messages it shows.
- **Why NDJSON:** the page can show what is really happening ("Searching placement records…",
  "Creating your support ticket…") while the turn runs. A `tool` line is emitted just before each
  tool runs. The answer text itself arrives in one piece at the end.
- **Errors:** a busy session (409) or an invalid message (422) is refused before streaming starts,
  as a normal JSON error. After streaming starts, an error arrives as an `{"type":"error"}` line,
  because the 200 status has already been sent. Every error body has the same shape,
  `{"error": {"code", "message"}}`, and the message is safe to show to a student.
- **Timeouts:** the page waits up to 60 seconds for an answer. The server allows 20 seconds per LLM
  call (`LLM_TIMEOUT_SECONDS`).
- `POST /api/chat` runs the same turn and returns plain JSON. The tests and API users use it; the
  page uses the stream.

## LLM integration

- **One HTTP client for two providers.** Groq and Gemini both offer an OpenAI-compatible
  chat-completions API, so `services/llm/openai_compatible.py` (httpx, no vendor SDK) covers both.
  `services/llm/factory.py` is the only file that knows the vendor names.
- **Provider and model come from `.env`:** `LLM_PROVIDER`, `LLM_MODEL` and `GROQ_API_KEY` /
  `GEMINI_API_KEY`. The recommended model is `openai/gpt-oss-120b` on Groq; it passed all 20 live
  scenarios (see [TESTING.md](TESTING.md#live-llm-runs-stage-10)).
- **Mock mode** (`LLM_PROVIDER=mock`, the default) returns fixed placeholder replies through the
  same agent pipeline, so the app runs without a key. It gives no placement facts.
- **System prompt.** `prompts/system_prompt.md` is filled in each turn by
  `services/prompt_builder.py` with:
  - today's date, used for deadlines;
  - the reply language, from `services/language.py`, which counts Devanagari letters and checks a
    Hinglish word list;
  - the list of available tools, plus the rules in `knowledge_rules.md` and `ticket_rules.md`;
  - for voice input, a note that the text may contain recognition mistakes.

  The prompt tells the model to answer only from tool results, never to invent companies, CGPA
  cut-offs or deadlines, to label demo data, and to say honestly when something is not available.
- **Reliability.**
  - Timeouts.
  - One retry for temporary failures (429, 5xx, timeout, network). After a 429 it waits for the
    provider's `Retry-After`, up to 15 seconds.
  - Permanent failures (bad key, unknown model) are not retried.
  - Every failure becomes a 503 with a student-safe message: `llm_not_configured`,
    `llm_auth_error`, `llm_config_error`, `llm_rate_limited`, `llm_unavailable`,
    `llm_bad_response`.
- **Privacy.** The key is only placed in the `Authorization` header. Logs record status codes and
  error types, never request or response bodies (they contain student messages).

### The agent loop (`services/agent.py`)

1. Build the messages: the system prompt, the session's recent history (last 24 messages, cut only
   at a turn boundary so a tool call is never separated from its result), and the new message.
2. Call the LLM with the tool schemas and `tool_choice: "auto"`.
3. If it asks for tools, run each through the registry, append the real results, and call the LLM
   again. At most **4 tool rounds**. A fifth call is made with `tool_choice: "none"` so the loop
   always ends with text.
4. Clean the reply:
   - hyphen look-alikes in ticket IDs become a plain `-`;
   - an empty reply becomes a fallback sentence;
   - a reply that names a ticket ID which no tool returned and the student never typed is replaced
     with an honest "I couldn't verify the ticket details" message.
5. Save the turn to history only after it succeeds. If the LLM fails mid-turn, history is
   unchanged and any earlier ticket draft is restored, with one exception: if a ticket was already
   created in this turn, the student gets a short reply built from the database result (with the
   real ticket ID) instead of an error.

## Placement retrieval

```mermaid
flowchart LR
    Q["Student:<br/>2027 batch ke liye AI wali internship batao"] --> M["LLM turns words into filters"]
    M --> C["search_placement_records<br/>{role_keywords: AI, job_type: internship, batch: 2027}"]
    C --> V["Pydantic validation<br/>batch is a year, CGPA 0 to 10,<br/>unknown fields rejected"]
    V --> S["PlacementService<br/>exact filters over the records"]
    S --> D[("placement_records.json")]
    S --> R["Matches with source, last_updated,<br/>verified, verification_label,<br/>deadline_status"]
    R --> A["LLM answers only from these records"]
    R --> U["Page shows a Sources list<br/>from the same records"]
```

- **Data.** `data/placement_records.json` (8 records) and `data/faqs.json` (10 FAQs). All are
  **DEMO DATA**: fictional companies, `verified: false`, with a source and a last-updated date on
  every record.
- **Loading.** `services/data_source.py` validates each file against a Pydantic schema and reloads
  it when the file changes, with no restart needed. A record cannot be `verified: true` if its
  source mentions DEMO. If an edit breaks the file, the error is logged and the last valid version
  keeps being served.
- **Search.** `services/placement_service.py` applies exact filters: company, role keywords
  (whole-word match, so "AI" does not match "Chennai"), job type, batch, the student's CGPA,
  skills, location, `verified_only`, `has_deadline`, and `include_closed`. Records whose deadline
  has passed are hidden unless asked for. Missing values come back as "not specified".
- **No vector database, on purpose.** Placement questions are filters ("2027 batch", "CGPA 7.2",
  "needs Python"). With a few dozen records, exact filters are more precise, testable and easy to
  explain than embeddings.
- **Three read-only tools.** `search_placement_records`, `get_company_details` (with close-name
  suggestions for typos) and `search_faqs`. Every record handed to the model carries its
  verification label: for demo records, "DEMO DATA - not verified, not an official college
  notice".
- **What the code does not check.** Whether the model's sentences match the records is a prompt
  rule, not a code check. The **Sources** list under each answer shows the records that were
  really returned, so a student can compare. See [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

## Tool execution

The registry (`backend/app/tools/registry.py`) is the only way the LLM can make the backend do
anything.

| Tool | Kind | Arguments |
|---|---|---|
| `search_placement_records` | read-only | filters (all optional) |
| `get_company_details` | read-only | `company` |
| `search_faqs` | read-only | `query` |
| `prepare_support_ticket` | saves a draft in the session | `student_name`, `email`, `category`, `description` |
| `create_support_ticket` | writes a ticket | none |
| `cancel_support_ticket` | drops the draft | none |
| `get_ticket_status` | read-only | `ticket_id` |

For every tool call, `execute()`:

1. Refuses a name that was never registered. The model cannot run Python, SQL or shell commands,
   because no such tool exists.
2. Parses the arguments as JSON and validates them with the tool's Pydantic model. Unknown fields
   are rejected. The ticket tool uses the same `TicketCreate` model as the REST API.
3. Runs the handler with a `ToolContext` set by the agent (session, current message, turn number),
   never by the model.
4. Returns a `ToolResult`, `{"ok": true, "data": ...}` or `{"ok": false, "error": "..."}`. It never
   raises. A failure goes back to the model so it can tell the student or ask for corrected
   details. Internal error details stay in the server log.

Tool schemas are generated from the Pydantic models, with `$ref`s inlined and titles removed,
because some providers reject `$ref` and fewer tokens help smaller models.

## Ticket creation

Creating a ticket needs two tools and a "yes" checked in code:

```mermaid
sequenceDiagram
    participant S as Student
    participant L as LLM
    participant T as Ticket tools
    participant DB as SQLite

    S->>L: Registration page shows an error
    L->>S: Asks for name, email, description
    S->>L: Gives details
    L->>T: prepare_support_ticket(details)
    T->>T: Validate (same rules as the REST API), save draft in session
    T-->>L: awaiting_confirmation + summary
    L->>S: Summary + "Would you like me to create this support ticket?"
    Note over S: Page shows a Yes / No card
    S->>L: "Yes" (next turn)
    L->>T: create_support_ticket()
    T->>T: Draft exists? Shown in an earlier turn? Message is a clear yes?
    T->>DB: TicketService.create (ORM)
    DB-->>T: Real ticket record
    T-->>L: ticket_id, status, masked email
    L->>S: Reply with the ticket ID
    Note over S: "Ticket created" card built from the tool result
```

- **The guard is in code** (`tools/ticket_tools.py`). `create_support_ticket` takes no arguments,
  so the ticket is created from exactly the draft the student saw. It refuses unless:
  - a draft exists for this conversation;
  - the draft was prepared in an **earlier** turn, so it can't be prepared and created in one
    reply;
  - `services/confirmation.py` classifies the student's current message as a clear **yes**.
- **The yes check is a fixed word list** for English, Hindi and Hinglish. Any refusal word means no
  (the draft is dropped). A yes with anything extra, like "yes but change my email", is unclear
  (the student is asked again). Long messages are unclear. A draft not answered in the next message
  expires.
- **The database.**
  - `TicketService` writes through the SQLAlchemy ORM with bound parameters; there is no raw SQL
    except the health probe `SELECT 1`.
  - Ticket IDs are `CC-` plus 6 random characters from an alphabet without look-alikes (no 0, O,
    1, I), made with `secrets`.
  - The same email and description within 10 minutes returns the existing ticket instead of a
    duplicate.
- **Proof of success is the tool result.** The page draws the "Ticket created" card from the
  `create_support_ticket` event. A ticket ID in the model's text that no tool returned is replaced,
  so a made-up success message never reaches the student.
- **Status lookup.** `get_ticket_status` and `GET /api/tickets/{id}` return the category,
  description, status and a masked email, never the name. Case and the dash are optional, so a
  spoken "cc 7k4m2q" works.
- **Demo tickets only.** Nobody is notified and the status stays `open`; there is no staff screen.

## Speech-to-text

```mermaid
flowchart LR
    MIC["Microphone button"] --> E{"STT engine<br/>from /api/health"}
    E -- "browser (default)" --> W["Web Speech API<br/>en-IN or hi-IN"]
    E -- "groq_whisper" --> R["MediaRecorder"] --> P["POST /api/stt"] --> G["Groq Whisper"]
    W --> BOX["Transcript in the message box<br/>student checks and edits"]
    G --> BOX
    BOX -- "Send, input_mode: voice" --> CHAT["Same chat pipeline as typing"]
```

- **Default: the browser's speech recognition** (Chrome or Edge). It costs nothing and needs no
  key, but the audio goes to the browser maker's speech service. The page uses `en-IN` or `hi-IN`;
  Hinglish uses `en-IN`.
- **Optional: Groq Whisper** (`STT_PROVIDER=groq_whisper`).
  - The browser records with `MediaRecorder` and uploads the raw audio to `/api/stt` (max 5 MB,
    60 seconds).
  - The server forwards it to Groq and never stores it.
  - Whisper's `no_speech_prob`, `avg_logprob` and `compression_ratio` are used to flag silence,
    low confidence and repeated text. Known phantom phrases ("Thank you for watching") on silent
    audio count as no speech.
- **Nothing is sent automatically.** The transcript goes into the message box so the student can
  fix names, emails and ticket IDs. On sending, `input_mode: "voice"` adds one line to the system
  prompt asking the model to confirm unclear details.
- **Failures handled in the page:**
  - microphone blocked or missing;
  - silence (stops after about 8 to 10 seconds);
  - low confidence (warning shown);
  - recordings over 60 seconds;
  - transcripts over 1,000 characters (cut, with a note);
  - network or provider errors.

  Each gives a plain message, and typing always works. If Whisper is selected but has no key, the
  page falls back to the browser engine.

## Text-to-speech

- **The browser's `speechSynthesis`.** It is free, needs no key and adds nothing to the server.
- **The server prepares a speakable copy.** Each reply includes `speech_text`, made by
  `services/speech_text.py`. The text on screen is unchanged.
  - Markdown, emoji, code and tool names are removed.
  - Links become "the link shown on screen".
  - `CC-7K4M2Q` is read letter by letter.
  - `2026-12-31` becomes "31 December 2026", or the Hindi equivalent.
  - The copy is capped at about 900 characters, then "The rest of the answer is on screen."
- **Voice choice** (`frontend/js/tts.js`):
  - English uses an Indian English voice, then British or US English.
  - Hindi uses a `hi-IN` voice. If none is installed, the page shows a note instead of reading
    Hindi with an English voice.
  - Hinglish uses Indian English, then Hindi.
- **Playback.**
  - Speech is split into pieces of about 180 characters, because Chrome can cut off long speech.
  - It stops when the microphone starts, a new question is sent, the chat is cleared or the page
    is left.
  - Students can stop or replay any answer, turn automatic reading off and choose Slow, Normal or
    Fast. These settings are kept in `localStorage`.
- **Text always comes first.** The answer is shown before audio starts. Only answers are spoken,
  never error messages.

## What is deliberately simple

| Choice | Why | Cost |
|---|---|---|
| One process, sessions in memory | Simple and fast; the server must own the ticket draft so the browser can't forge it | Lost on restart; can't run several workers |
| SQLite | No setup; enough for demo tickets | Not for many simultaneous writers |
| JSON files for knowledge | Easy to edit and check with `scripts/validate_data.py`; reloaded without a restart | No admin screen; edits are by hand |
| Exact filters, no vector database | Precise and explainable for structured placement data | Free-text questions depend on the model choosing good filters |
| One agent and a fixed tool list | Easy to test and to reason about safety | No planning across many steps |
| Browser speech engines | Free, no keys | Quality depends on the browser and installed voices |

Limits and gaps are listed in [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).
