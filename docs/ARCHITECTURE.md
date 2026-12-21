# CampusConnect architecture (with Mira, the voice-first assistant)

CampusConnect is one FastAPI app. It serves the page and the API from the same server, keeps
tickets in SQLite, reads placement data from JSON files, and talks to one LLM provider over HTTP.
When Gmail is connected, it also sends notification emails through the Gmail API. There is one
agent loop, one tool registry, no background workers and no other services.

**Mira** is the assistant students meet on the page. She is a voice-first front end, a persona in
the system prompt and a language detector on the server. She is not a second agent: a spoken
message and a typed message reach the same agent loop through the same endpoint.

## Overall architecture

```mermaid
flowchart LR
    subgraph Browser["Browser (plain HTML, CSS, JS modules)"]
        UI["Page controller: welcome, voice, text views<br/>app.js, cards.js, format.js"]
        VL["Voice loop<br/>conversation.js"]
        MM["Mic level + interruption<br/>mic-monitor.js (Web Audio)"]
        STT["Speech recognition<br/>stt.js"]
        TTS["Spoken replies<br/>tts.js (speechSynthesis)"]
    end

    subgraph Server["FastAPI server (one process)"]
        API["API routes<br/>/api/chat/stream, /api/chat,<br/>/api/tickets, /api/stt, /api/health,<br/>/api/config/gmail (this computer only)"]
        AGENT["Agent loop<br/>services/agent.py"]
        SESS["Session store (in memory)<br/>history + ticket draft"]
        REG["Tool registry<br/>validates every tool call"]
        KT["Knowledge tools<br/>placements, companies, FAQs"]
        TT["Ticket tools<br/>prepare, create, cancel, status"]
        PS["Placement and FAQ services"]
        TS["TicketService<br/>SQLAlchemy ORM"]
        NS["Notifications<br/>services/notifications.py"]
    end

    JSON[("data/*.json<br/>DEMO DATA")]
    DB[("SQLite<br/>data/campusconnect.db")]
    LLM["LLM provider<br/>Groq or Gemini<br/>(OpenAI-compatible API)"]
    WH["Groq Whisper<br/>(optional)"]
    BSR["Browser speech service<br/>(Chrome or Edge)"]
    GM["Gmail API<br/>(optional, OAuth)"]

    UI -- "JSON / NDJSON over HTTP" --> API
    UI <--> VL
    VL --> STT
    VL --> TTS
    VL --> MM
    STT -- "default engine" --> BSR
    STT -- "audio, only in Whisper mode" --> API
    API --> AGENT
    AGENT <--> SESS
    AGENT <-->|"messages + tool schemas"| LLM
    AGENT --> REG
    REG --> KT --> PS --> JSON
    REG --> TT --> TS --> DB
    API -- "ticket form" --> TS
    TS -- "after the ticket is saved" --> NS
    NS --> DB
    NS --> GM
    API -- "/api/stt" --> WH
    API -- "reply + speech_text" --> UI
    UI --> TTS
```

Main points:

- **The LLM never touches data directly.** It sees the conversation and a list of tool schemas.
  To do anything it must ask for a tool. The registry checks the name and the arguments before any
  code runs.
- **Voice and text use the same path.** Speech is turned into text in the browser (or by Whisper)
  and sent as a normal chat message with `input_mode: "voice"`. In a voice conversation it is sent
  as soon as the student pauses; with dictation in text chat the student checks it in the box
  first. Either way it reaches the same agent, tools and confirmation guard as typed text.
- **One conversation, three views.** Welcome, voice and text views share one session id, one
  history and one chat log element (moved between the text view and the voice transcript), so
  switching modes never loses context.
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
| `saved_config` | `SavedConfig`: settings saved by the app itself (`instance/campusconnect.json`, git-ignored), such as the Gmail connection |
| `gmail` | `GmailManager`: which Gmail settings are in use (saved ones first, then `.env`), the Google sign-in, and the `GmailClient` |
| `notifications` | `NotificationService`, given to `TicketService` by the ticket API and the ticket tools |

## Frontend and backend communication

The page is served by FastAPI at `/`, with its files under `/static`, so the page and the API share
an origin and no CORS setup is needed. All calls go through `frontend/js/api.js`.

| Call | When |
|---|---|
| `GET /api/health` | On page load and every 30 seconds: drives the status pill and tells the page which speech engine to use |
| `POST /api/chat/stream` | Every chat message, typed or spoken (`input_mode` says which) |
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
    G-->>B: {"type":"result","data":{reply, speech_text, language, language_reason, events, pending_ticket, expects}}
    A->>A: Unlock the session
    B->>B: Show text, sources and cards, then speak speech_text (in voice mode: then listen again)
```

- The browser generates a random `session_id` per conversation and keeps it in `sessionStorage`
  (per tab) along with the messages it shows and the current view. Preferences from Settings are
  kept in `localStorage`.
- **Why NDJSON:** the page can show what is really happening ("Searching placement records…",
  "Creating your support ticket…") while the turn runs. A `tool` line is emitted just before each
  tool runs. The answer text itself arrives in one piece at the end.
- **Errors:** a busy session (409) or an invalid message (422) is refused before streaming starts,
  as a normal JSON error. After streaming starts, an error arrives as an `{"type":"error"}` line,
  because the 200 status has already been sent. Every error body has the same shape,
  `{"error": {"code", "message"}}`, and the message is safe to show to a student.
- **Waits:** when the AI service asks the server to wait before retrying (its per-minute limit), a
  `{"type":"wait","seconds":20}` line comes first, and the page shows "The AI service is busy for a
  moment. Mira will answer in about 20 s…" in text chat and on the voice screen.
- **Timeouts:** the page waits up to 120 seconds for an answer, enough for one such wait in each of
  a turn's two calls. The server allows 20 seconds per LLM call (`LLM_TIMEOUT_SECONDS`).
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
  - Mira's persona, including feminine self-reference in Hindi and Hinglish ("main madad kar
    sakti hoon");
  - how to talk: like a friendly person at the helpdesk, 1 to 3 sentences, detail only when asked,
    follow-ups understood from the conversation, no "As an AI assistant", and no second
    self-introduction (the app has already greeted the student);
  - the list of available tools, plus the rules in `knowledge_rules.md` and `ticket_rules.md`;
  - a last section, "This message": the reply language and why it was chosen (see
    [Language detection](#language-detection)), and for voice input a note that the text may
    contain recognition mistakes and that replies should be short and spoken-style. It comes last
    because the instruction a model reads last is the one it follows most reliably.

  The prompt tells the model to answer only from tool results, never to invent companies, CGPA
  cut-offs or deadlines, never to call demo data verified (and to say it is demo data when asked,
  not in every answer), and to say honestly when something is not available.
- **A short list first, details on request.** A placement search gives the model a short list
  (company, role, batch, minimum CGPA, deadline status and the demo label), and the rules ask for a
  numbered "Role – Company" list followed by "which one would you like to know more about?". When
  the student picks one ("tell me more about the first one"), the model works out which from the
  conversation and calls `get_company_details`, which returns the full record. The records have no
  responsibilities or duration fields, so Mira says those aren't listed rather than inventing them.
  The page still receives the full search result, so the Sources list under an answer is unchanged.
- **Keeping requests small (the per-minute token limit).** Groq's free plan allows 8,000 tokens a
  minute (read from its `x-ratelimit-*` headers on 2026-12-19), and every call resends the system
  prompt, the tool definitions and the history. Before this was addressed, a placement follow-up
  sent about 5,700 tokens per call and grew with every turn, because full tool results stayed in
  the history; two or three exchanges in a minute ran out, and Groq asked for a 30-50 s wait that
  the app did not honour. Now:
  - tools can give the model a smaller view of a result (`Tool.llm_view`: the search's short list)
    and keep an even smaller one for later turns (`Tool.history_view`: just the company and role
    names a search or details lookup returned). Ticket results are kept whole, because the safety
    check needs their IDs;
  - the history is limited to 24 messages **and** about 8,000 characters, cutting only at the
    start of a turn;
  - the prompt and the tool definitions were shortened (optional fields no longer carry
    `anyOf: [..., null]`, and a developer docstring is no longer sent as a schema description).

  Measured on the same 5-turn sample conversation, the largest request fell from about 22,900 to
  15,600 characters, and a request late in the conversation is now about the same size as an early
  one.
- **Reliability.**
  - Timeouts (20 s per call).
  - Temporary failures are retried up to twice. After a 429 the server waits exactly as long as
    the provider's `Retry-After` asks, up to 35 seconds: retrying any sooner is only refused again.
    5xx, timeouts and network errors back off exponentially (1 s, then 2 s). A call never spends
    more than 40 s in total, so two slow timeouts are not followed by a third.
  - Before each wait, the provider calls `notify_wait()`. The agent connects that to the streaming
    endpoint for the duration of the turn (a context variable, so the provider interface and every
    test fake stay unchanged), and the page shows the wait.
  - If the provider asks for a longer wait (for example, the day's request quota is used up), the
    call fails at once with a message that says roughly when to try again ("Please try again in
    about 40 minutes"), instead of holding the student.
  - Permanent failures (bad key, unknown model) are not retried. A broken tool call (400
    `tool_use_failed`: Groq couldn't parse the tool call the model wrote) is asked for once more
    at once, because it is a slip in one generated answer: in a live run the same request then
    worked.
  - Every failure becomes a 503 with a student-safe message: `llm_not_configured`,
    `llm_auth_error`, `llm_config_error`, `llm_rate_limited`, `llm_unavailable`,
    `llm_bad_response`.
  - Duplicate or overlapping requests can't happen: the page sends nothing while a reply is
    pending, and the server refuses a second message for a busy session with a 409.
  - The server log records each call's token counts (`tokens in=2226 out=412`), never its content.
- **Privacy.** The key is only placed in the `Authorization` header. Logs record status codes and
  error types, never request or response bodies (they contain student messages).

### The agent loop (`services/agent.py`)

1. Build the messages: the system prompt, the session's recent history (last 24 messages, cut only
   at a turn boundary so a tool call is never separated from its result), and the new message.
2. Call the LLM with the tool schemas and `tool_choice: "auto"`, or `"required"` on a ticket turn
   (`_ticket_turn()`): the message mentions a ticket or complaint (English, Hindi, Hinglish), or
   the previous turn asked for a ticket detail or showed the summary. In a live run before this,
   gpt-oss-120b answered "Can you raise a ticket?" and the next three answers without calling
   `prepare_support_ticket`, so nothing was saved: "Muhammad", then "Wasim", became two names and
   the email question was asked twice. Forcing the first call makes the model save each answer
   (or cancel, or check a status). The later rounds of the same turn are `"auto"` again.
   - Groq rejected 5 of 22 forced calls with 400 `tool_use_failed` in the live runs,
     mostly when the model would rather just ask a question ("Can you raise a ticket?"). After
     the provider's own retry, a rejected forced call is asked once more with `"auto"`, so the
     student still gets an answer. If that turn mentioned a ticket and ended without any tool,
     the next turn is forced instead, so the first detail (usually the name) is still saved.
3. If it asks for tools, run each through the registry, append the real results, and call the LLM
   again. At most **4 tool rounds**. A fifth call is made with `tool_choice: "none"` so the loop
   always ends with text.
4. Clean the reply:
   - hyphen look-alikes in ticket IDs become a plain `-`;
   - several replies glued into one answer (gpt-oss sometimes writes them, and Groq joins them
     with no space: "…your email?Please share your email.") are cut after the first question or
     request ("Please describe…"), so the glued text never reaches the history, where the next
     answer would copy and extend it. A glued piece that repeats an earlier one is dropped (seen
     live: "Your ticket has been created….Your ticket has been created…."). A filler after the
     question ("…registration? Okay.") goes too;
   - stage directions the model sometimes writes ("*(waiting for the student's response)*",
     "Waiting for your reply.") are removed. Only brackets or sentences about waiting for an
     answer match, so "(awaiting approval)" in a real sentence stays;
   - "the record" becomes "the listing", and "isn't listed in the record" becomes "isn't listed".
     The tools say "records" everywhere, and the model kept repeating it to students in every live
     run, even with a prompt rule against it. "A demo record", "placement records" and "for the
     record" are not changed;
   - a bracketed demo-data tag ("(DEMO DATA)", "*(demo record, not an official notice)*") is
     removed: the page's **Sources** list already shows each record's status. Company names in
     brackets and whole sentences are never changed;
   - an empty reply becomes a fallback sentence;
   - a reply that names a ticket ID which no tool returned and the student never typed is replaced
     with an honest "I couldn't verify the ticket details" message.
5. Save the turn to history only after it succeeds. If the LLM fails mid-turn, history is
   unchanged and the ticket details are restored, with one exception: if a ticket was already
   created in this turn, the student gets a short reply built from the database result (with the
   real ticket ID) instead of an error.

## Language detection

`services/language.py` decides the reply language for **every** message before the model is called.
`analyze_language(text, previous)` returns a `LanguageDecision(language, reason)`:

| Order | Rule | Reason |
|---|---|---|
| 1 | An explicit request wins: "Hindi mein samjhao", "please answer in English", "Hinglish mein bolo". If two are named, the last one counts | `request` |
| 2 | Mostly Devanagari letters (30% or more) means Hindi, unless the words are English grammar words spelled in Devanagari ("टेल मी मोर अबाउट द फर्स्ट"), which is English | `script` (`words` for that exception) |
| 3 | Weighted evidence, below | `words` |
| 4 | Too little evidence, such as "ok", "yes", a name or a ticket ID: keep the conversation's language | `context` |
| 5 | No evidence and no conversation yet: English | `default` |

The weighted evidence (not a single keyword list):
- **Hindi points:** function words (weight 2 for words like *hai, nahi, kya, mujhe*, 1 for weaker
  ones), Hindi verb endings (*-iye, -enge, -wala*), a clause-final verb as in Hindi word order,
  postposition pairs (*ke liye, ke baare mein*), and letter pairs that are rare in English.
- **English points:** English function words.
- **Neither:** names, emails, URLs, ticket IDs, numbers, campus terms (CGPA, batch, internship) and
  words shared by both languages (*main, to, me, par*).
- **Decision:** Hindi-weighted Roman text is Hinglish. English wins a tie. A message with only one
  point of evidence, or a one- or two-word message without a strong signal, counts as too little
  evidence (rule 4).

**Why the Devanagari exception (rule 2).** The browser's speech recognizer can only listen in one
language. After a Hindi answer it listens in Hindi (hi-IN), and when the student then speaks
English, it writes the English words in Devanagari. Without the exception, "Tell me more about the
first opportunity" spoken after a Hindi answer would be judged Hindi, and Mira would stay in Hindi.
The check weighs Hindi grammar words in Devanagari (है, के, में, मुझे, बताओ…) against English grammar
words as a Hindi recognizer spells them (टेल, मी, अबाउट, व्हाट, इज, द…). Words that are also everyday
Hindi, such as आई ("came") and दे ("give"), are left out, so a Hindi sentence with an
English-looking word stays Hindi.

The previous language (`session.language`, saved only after a successful turn) is used **only** as
the fallback in rule 4. It never overrides a message that clearly shows another language. The
decision and its reason go into the system prompt ("The student just asked you to use Hindi, so
switch to it now…", "…too short to show a language, so continue in Hindi…"). When the language
changes, the line says so explicitly: "The student has just switched from English to Hinglish, so
switch with them now, even though earlier messages were in English". That matters because the
whole history is in the old language, and models tend to continue in the conversation's language
rather than the latest message's. The line sits in the prompt's last section, where a model weighs
it most; live testing earlier showed the model would otherwise answer "ok thanks" in English after
a Hindi conversation. `language_reason` is returned in the chat response and written to the log.

It is a heuristic, not a trained model, so unusual mixes can be misread. The tests in
`tests/test_language.py` include full sentences in each language and the switching cases from the
assignment brief.

## Voice conversation (Mira)

The hands-free loop lives in the browser, in `frontend/js/conversation.js`. It is a small state
machine with no DOM code. Speech recognition, speech synthesis, the microphone monitor and the
chat request are passed in as functions. `app.js` wires them up and draws each state, and the unit
tests in `tests/js/` drive it with fakes.

```mermaid
stateDiagram-v2
    [*] --> starting: Start talking
    starting --> greeting: welcome not heard yet
    starting --> listening
    greeting --> listening: finished or interrupted
    listening --> hearing: sound or words
    hearing --> thinking: silence of about 1.5 s (longer mid-sentence or for a name, email, description)
    thinking --> speaking: reply arrives (same /api/chat/stream)
    speaking --> listening: finished, tap, or the student's voice
    listening --> paused: silent twice, errors twice, AI failed twice, tab hidden
    paused --> listening: tap
    listening --> muted: Mute mic
    muted --> listening: Unmute
    starting --> error: microphone blocked or missing
    error --> [*]: Switch to text chat
```

- **Turn-taking.** The recognizer ends a turn after about 1.5 seconds without new words
  (`CONVERSATION_TIMING` in `stt.js`), so there is no Send button. A tap on the circle ends the turn
  at once. Silence for about 9 seconds counts as "nothing heard".
  - **Mid-sentence pauses.** When the words so far end with one that leaves the sentence open
    ("I want to know about", "2027 batch ke", "my email is"), the wait is 1.5 s longer
    (`looksUnfinished()`). Before this, a breath after "about" sent "I want to know about" as a turn
    of its own, and the rest became a second question.
  - **The last words are kept.** If the turn ends while the recognizer is still finalising its last
    words, they are joined on (`joinTranscript()`); before, they could be dropped.
  - **Silence, not "no new words".** Chrome reports words late, often half a second or more after
    they are said. So "Muhammad … Wasim" with a breath in the middle used to end as "Muhammad": the
    1.5 s timer ran out before "Wasim" arrived. In voice mode the microphone level monitor now
    records when the student's voice was last heard (`lastVoiceAt()`), and while they are still
    making sound the turn is held open (`holdTurnMs()` in `stt.js`). Sound with no new words for
    4 s (`MAX_SOUND_WITHOUT_WORDS_MS`: a fan, a TV) can't hold it any longer. Phones have no level
    monitor, so there the timer works as before.
  - **A recognizer that stops by itself is restarted.** Chrome can end a recognition session on its
    own after a phrase. That used to end the turn at once, with half a sentence. Now, if words were
    heard and nobody stopped it, recognition starts again (at most 5 times a turn) and the words so
    far are kept.
  - **Longer waits for details.** Each reply carries `expects`: what Mira just asked for while a
    ticket is filled in (`student_name`, `email`, `category`, `description` or `confirmation`). The
    server works it out from the ticket draft, not from the reply's wording. For a name, an email or
    a description the turn waits 2.5 s and 12 s for the first word (`DETAIL_TIMING`), because these
    are said slowly and in parts. Every other turn keeps 1.5 s, so ordinary questions are not
    slower.
- **Unsure transcripts.** A turn goes to the server with `speech_uncertain: true` when the
  recognizer reported low confidence, the recording hit its 60-second limit, or the student
  interrupted Mira by voice (their first words came before listening restarted). The prompt then
  tells the model to ask the student to repeat or confirm a name, email or company that could be
  misheard, instead of answering on a guess. After a voice interruption, listening starts without
  the usual 150 ms pause.
- **Interruption.** A tap always stops Mira. Interruption by voice uses `mic-monitor.js`:
  - a Web Audio analyser reads the microphone level every 50 ms; it doesn't record or upload;
  - while nobody speaks, it learns the room's noise level;
  - when Mira's audio starts, it measures her echo for 0.6 s;
  - after that, only sound well above both (at least 2.2 times the echo, 4 times the room and
    0.03 RMS) that lasts 320 ms counts as the student.

  The decision is the `InterruptDetector` class, unit-tested separately. Voice interruption is off
  on phones, where a second microphone capture can break recognition, and it can be switched off
  in Settings.
- **Language.** Before each listen, `resolveRecognitionLanguage()` picks the recognizer language:
  - an override from Settings wins;
  - Whisper gets `auto`;
  - otherwise the browser listens in `hi-IN` after a Hindi reply, and `en-IN` otherwise.

  Replies are spoken in the language the server chose.
- **Never stuck, never listening unattended.** The loop pauses after two silent rounds, two
  recognition errors or two AI-service failures in a row. It also pauses when the tab goes to the
  background, before listening again. Fatal microphone errors (permission denied, no microphone,
  microphone busy, insecure page) stop voice and offer text chat. A `run` counter cancels stale async
  work when voice mode ends or restarts, so a late reply is never spoken.
- **Microphone permission up front.** Where the browser supports the Permissions API, the page
  checks `microphone` permission without prompting, so a blocked microphone is explained on the
  welcome screen.
- **A silent welcome.** The welcome screen never plays audio. Mira's introduction is spoken only
  after **Start conversation** is pressed (`startVoiceSession()` in `app.js`, the one place that
  triggers it), so browser autoplay rules never block it: the page has just had a click. The loop
  gets the microphone first (the level monitor, or on phones a quick permission request); if it is
  denied she says nothing and the error is shown. Then the greeting (shown as the first message of
  the transcript), then listening. It plays once per session: an in-memory flag is set when the
  greeting actually starts (`onGreeting`), so a denied microphone doesn't use it up; **End** resets
  it, so starting again with the circle plays it again; switching between voice and text and
  **Continue with text chat** never play it; with Mira muted it is skipped.
- **No stale scripts.** The page and `/static` files are sent with `Cache-Control: no-cache`, so
  the browser re-checks them on every load (a 304 when unchanged). The page also links its files
  as `/static/v-<version>/...`, where the version is a hash of the frontend files, so a copy the
  browser cached earlier (it may reuse one for hours without asking the server) is never run with a
  newer page; the scripts' relative imports inherit the versioned folder. Without this, Chrome kept
  running an old cached `app.js` after it was fixed, even on F5.
- **Buttons in voice mode.** A Yes / No press on a ticket card during a voice conversation goes
  through the same loop as a typed message (`input_mode: "text"`), so the reply is spoken and
  listening continues.
- **Replies written for listening.** For a spoken message, the prompt asks for 1 to 3
  conversational sentences with no lists, numbering, dashes or symbols and at most one question.
  Opportunities are named in one flowing sentence ("There's a … internship at …, a … role at … and
  …"), and details come only when asked. Text chat keeps its short numbered list. Both come from the
  same tool results, so the facts are the same.

**It is turn-based, not full duplex.** Mira doesn't listen while she is thinking, and the start of
a voice interruption can be lost while the recognizer restarts. A streaming speech-to-speech model
would avoid that, but it would need a paid real-time API and audio streaming infrastructure that
this prototype doesn't have.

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
| `prepare_support_ticket` | saves details in the session's draft, any number at a time | `student_name`, `email`, `category`, `description` (all optional) |
| `create_support_ticket` | writes a ticket | none |
| `cancel_support_ticket` | discards the draft and its details | none |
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

Details are collected in conversation, one at a time; creating the ticket needs a "yes" checked in
code:

```mermaid
sequenceDiagram
    participant S as Student
    participant L as LLM
    participant T as Ticket tools
    participant DB as SQLite

    S->>L: I want to raise a ticket
    L->>S: What's your name?
    loop until nothing is missing
        S->>L: One detail ("Priya", "priya dot sharma at gmail dot com", "placement"...)
        L->>T: prepare_support_ticket(that detail)
        T->>T: Check it (same rules as the REST API), save it in the session's draft
        T-->>L: collecting + still_needed (or: ask which category)
        L->>S: Asks for the next missing detail only
    end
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

- **Collecting details** (`services/ticket_fields.py`). Each detail is checked on its own with the
  ticket API's rules, so a bad email is asked for again without repeating the name. Spoken emails
  ("priya dot sharma at gmail dot com", "at the rate") become plain addresses; if the recognizer
  left a gap between words ("priya sharma@gmail.com"), the joined address is saved but flagged for
  the student to confirm. Everyday category words map to the five categories ("technical issue",
  "marksheet", "दस्तावेज़"); "placement" alone could be registration or eligibility, so the student
  is asked, never guessed for.
- **Two pieces of state per conversation** (`services/session_store.py`):
  - `ticket_draft`: the details so far. It stays until the ticket is created or cancelled, so the
    student can change the topic or pause and carry on later without repeating anything.
  - `pending_ticket`: the complete summary that was just shown, waiting for a yes or no.
- **Each turn's prompt says where the ticket stands** (`ticket_note()` in `agent.py`): the saved
  details (the description only as "given") and what is missing, and whether the student is
  answering ticket questions, has just seen the summary, or moved on. In the last case the model is
  told not to mention the ticket unless the student comes back to it. The details live on the
  server, so trimming the chat history never makes Mira ask for them again.
- **A name in two parts** (`is_rest_of_name()` in `ticket_tools.py`). When the saved name is one
  word and the student's whole next message is one other word ("Muhammad", then "Wasim" when asked
  for the email), the server saves "Muhammad Wasim". In two live runs the model replaced the name
  instead, even when the per-turn note told it to combine them. It is not applied when the message
  says more ("No, it's Wasim" is a correction) or Mira had just asked about the name, and the
  summary is read back before any ticket is created.
- **What Mira is waiting for** (`expects` in each reply): after a turn that saved ticket details,
  the next missing detail, or `confirmation` after the summary. It comes from the draft, not from
  the reply's words. The voice loop uses it to wait longer for a name, email or description (see
  Turn-taking).
- **The guard is in code** (`tools/ticket_tools.py`). `create_support_ticket` takes no arguments,
  so the ticket is created from exactly the summary the student saw. It refuses unless:
  - a complete summary is waiting for an answer in this conversation;
  - it was shown in an **earlier** turn, so it can't be prepared and created in one reply;
  - `services/confirmation.py` classifies the student's current message as a clear **yes**.
- **The yes check is a fixed word list** for English, Hindi and Hinglish. Any refusal word means no.
  A yes with anything extra, like "yes but change my email", is unclear (the student is asked
  again). Long messages are unclear.
- **Pause, change topic, cancel.** A summary not answered in the next message stops waiting, and a
  "no" withdraws it: a later "yes" can't create anything. The details stay in the draft either way;
  going ahead means showing the summary again (`prepare_support_ticket` with no arguments does
  that). Only `cancel_support_ticket` ("cancel", "forget the ticket") discards the details. An
  incomplete ticket can never be created.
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
- **Demo tickets.** The status stays `open` and there is no staff screen. When Gmail is connected,
  the student and the administrator are emailed (below).

### Notification emails

`TicketService.create()` is the one place a ticket is made, for the form, a conversation and the
API alike. After the ticket is committed, it hands the ticket to `NotificationService`, which sends
two emails through the Gmail API: a confirmation to the student and a notice to `ADMIN_EMAIL`.

- **The ticket never depends on email.** Sending happens after the commit. Every error is caught
  and becomes a status: `sent`, `not_configured`, `failed`, `unconfirmed` or `sending`. It is never
  a failed request.
- **"Sent" means Gmail returned a message ID.** A timeout, a 5xx or a 200 without an ID is
  `unconfirmed`, because the email may have gone out.
- **No duplicate emails.** The `ticket_notifications` table has one row per ticket and email kind
  (a unique constraint). A request is claimed by inserting that row, or by changing a `failed` or
  `not_configured` row. A repeated request (the duplicate window returns the same ticket) therefore
  sends only what has not gone yet. An `unconfirmed` email is never sent again.
- **What the student is told comes from the statuses.**
  - The API returns `user_email_status`, `admin_email_status` and `email_note`.
  - The model gets only `email_note`, not the status codes, with a next step to say it and nothing
    more. Later turns keep the note but not the next step.
  - The card shows the statuses; the page's spoken sentence after the form is built from them.
- **Gmail access is OAuth, not a password.**
  - The owner signs in once at `/api/config/gmail/connect` (authorization code flow with PKCE;
    scopes `gmail.send` and `openid email`, so the app can send but not read the mailbox).
  - The refresh token is saved in the app's settings file (git-ignored; owner-only on Linux and
    macOS). It can also come from `.env`.
  - `GmailClient` renews short-lived access tokens with it, using `httpx`; there is no Google SDK.
  - The configuration routes answer only requests from this computer. No secret reaches a
    response, the page or the logs.
- **Synchronous on purpose.** The emails go out before the response, so it waits for two Gmail calls
  (and a token renewal when needed, at most 10 s each). A queue would mean a worker process; the
  table already records what still needs sending.

## Speech-to-text

```mermaid
flowchart LR
    MIC["Voice conversation<br/>or dictation button"] --> E{"STT engine<br/>from /api/health"}
    E -- "browser (default)" --> W["Web Speech API<br/>en-IN or hi-IN, from the conversation"]
    E -- "groq_whisper" --> R["MediaRecorder"] --> P["POST /api/stt?language=auto"] --> G["Groq Whisper"]
    W --> V{"Which mode?"}
    G --> V
    V -- "voice conversation" --> CHAT["Sent at once, input_mode: voice<br/>same chat pipeline as typing"]
    V -- "dictation" --> BOX["Transcript in the message box<br/>student checks and edits"] -- "Send" --> CHAT
```

- **Default: the browser's speech recognition** (Chrome or Edge). It costs nothing and needs no
  key, but the audio goes to the browser maker's speech service. It needs a language before it
  starts and can't detect one from the audio. In **Auto-detect** mode the page uses `hi-IN` after
  a Hindi reply and `en-IN` otherwise; Hinglish uses `en-IN`, which writes it in Roman letters.
- **Optional: Groq Whisper** (`STT_PROVIDER=groq_whisper`).
  - The browser records with `MediaRecorder` and uploads the raw audio to `/api/stt` (max 5 MB,
    60 seconds).
  - The server forwards it to Groq and never stores it.
  - With `language=auto` (the default), Whisper detects the language. If it returns Urdu
    script for what is usually Hindi speech, the server asks again with `language=hi`.
  - Whisper's `no_speech_prob`, `avg_logprob` and `compression_ratio` are used to flag silence,
    low confidence and repeated text. Known phantom phrases ("Thank you for watching") on silent
    audio count as no speech.
  - **Context.** The page sends its session id, and the server adds the names from Mira's latest
    reply (companies and roles she just listed) to Whisper's prompt, which Whisper reads as the
    preceding text, for spelling. Only names, never whole sentences: a sentence in the old language
    would push Whisper towards it when the student switches language.
  - **Silence over room noise.** The page ends a recording when the level stays below a threshold.
    That threshold was a fixed 0.02 RMS, so a fan or traffic above it kept the recording open until
    the 60-second limit. It now follows the quietest moments (the gaps between words), at 2 times
    that level, between 0.02 and 0.05.
  - The model is `whisper-large-v3` (Groq's most accurate Whisper; `-turbo` is faster), with
    `temperature` 0 and `verbose_json` for the confidence values.
- **Dictation sends nothing automatically.** In text chat the transcript goes into the message box
  so the student can fix names, emails and ticket IDs. **In a voice conversation** it is sent when
  the student pauses, because that is what a conversation is. `input_mode: "voice"` then tells the
  model the text may contain recognition mistakes: a word that doesn't fit is asked about ("Did you
  mean computer vision internships?"), not silently replaced, and `speech_uncertain` adds a firmer
  instruction (see above). Emails are always read back in the summary before a ticket, and the
  ticket needs an explicit yes.
- **Failures handled in the page:**
  - microphone blocked or missing;
  - silence (stops after about 8 to 10 seconds);
  - low confidence (warning shown);
  - recordings over 60 seconds (voice mode says the end may be missing);
  - transcripts over 1,000 characters (cut, with a note);
  - network or provider errors.

  Each gives a plain message, and typing always works. If Whisper is selected but has no key, the
  page falls back to the browser engine.

## Text-to-speech

- **The browser's `speechSynthesis`.** It is free, needs no key and adds nothing to the server.
- **The server prepares a speakable copy.** Each reply includes `speech_text`, made by
  `services/speech_text.py`. The text on screen is unchanged.
  - Markdown, emoji, code and tool names are removed.
  - A short list is spoken as one sentence: "1. Data Analyst Intern – Demo Analytics Co." and the
    next items become "Data Analyst Intern at Demo Analytics Co., … and …" ("mein"/"में" in
    Hinglish and Hindi). Longer items, or items with a second sentence, keep a pause each.
  - Links become "the link shown on screen".
  - `CC-7K4M2Q` is read letter by letter.
  - `2026-12-31` becomes "31 December 2026", or the Hindi equivalent.
  - The copy is capped at about 900 characters, then "The rest of the answer is on screen."
- **Voice choice** (`frontend/js/tts.js`):
  - English uses an Indian English voice, then British or US English.
  - Hindi uses a `hi-IN` voice. If none is installed, the page shows a note instead of reading
    Hindi with an English voice. In a voice conversation the note appears and the loop carries on.
  - Hinglish uses Indian English, then Hindi.
  - Among equally good voices a female voice is preferred, so Mira sounds like one person across
    languages. Language and quality always come first.
- **Playback.**
  - Speech is split into pieces of about 180 characters, because Chrome can cut off long speech.
  - Playback that doesn't start within a time limit counts as failed. That is how a blocked
    welcome is detected.
  - It stops when the microphone starts, a new question is sent, the chat is cleared, the view
    changes or the page is left.
  - In a voice conversation every reply is spoken unless **Mute Mira** is on. In text chat,
    automatic reading is off by default (a Settings option), and any answer can be played with
    **Listen**. Speed is Slow, Normal or Fast. Settings are kept in `localStorage`.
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
| Turn-based voice loop in the browser | Real voice conversation with no streaming servers or paid real-time API; fully unit-testable | Not full duplex: no listening while thinking; interruption by voice depends on echo |
| Heuristic language detection | Instant, free, explainable (`language_reason`), testable sentence by sentence | Unusual mixes of Hindi and English can be misread |

Limits and gaps are listed in [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).
