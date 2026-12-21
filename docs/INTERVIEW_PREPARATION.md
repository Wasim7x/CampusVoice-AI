# Interview preparation

Short answers to likely questions about CampusConnect and its voice-first assistant, Mira. Every
answer describes the code as it is. File names are given so each point can be shown on screen.
Questions 11–15 are about the Mira enhancement.

## 1. Why did you choose this use case?

Placement information at college is scattered across PDFs, notice boards and WhatsApp groups. As
final-year students, my friends and I have missed or misunderstood placement details ourselves.
Many students are also more comfortable asking in Hindi or Hinglish than writing formal English.
And it suits a voice agent well. It isn't only Q&A: there is an action too, raising a support
ticket. That let me show tool calling, a confirmation step and a real database write, not just a
chatbot.

## 2. Why is voice better than a normal chatbot here?

- Students often ask quick questions on their phone, between classes. Saying "2027 batch ke liye
  AI internship batao" is faster than typing Hinglish.
- Hearing the answer helps when you can't look at the screen. Ticket IDs are read letter by letter
  so they can be written down.

Voice has costs, so I didn't make it voice-only:
- Voice and text chat are one conversation, so the student can switch to typing at any moment,
  for example to type an email address.
- In text chat, dictation puts the transcript in the box to check before sending.
- The answer is always shown as text too.

Spoken and typed messages go through the same agent. The only difference is
`input_mode: "voice"`, which tells the model the text may contain recognition mistakes and that
answers should be short and spoken-style.

## 3. How does the agent retrieve placement information?

Through a tool, not from the model's memory.

1. The model turns the question into filters and calls `search_placement_records`, for example
   `{"role_keywords": "AI", "job_type": "internship", "batch": "2027"}`.
2. The tool validates the filters with Pydantic. The batch must be a year, CGPA must be 0–10, and
   unknown fields are rejected.
3. `PlacementService` applies the filters exactly to the records in `data/placement_records.json`.
   Records past their deadline are hidden by default.
4. Each record returned carries its `source`, `last_updated`, `verified` flag and a verification
   label ("DEMO DATA – not verified…").
5. The model must answer from those records only. The page shows the same records as a **Sources**
   list.

There is no vector database. Placement questions are naturally filters (batch, CGPA, skills), and
with a few dozen records exact filters are more precise and easier to test. Two more tools,
`get_company_details` and `search_faqs`, work the same way.

## 4. How does the agent decide which tool to call?

The LLM decides, using standard function calling:

- It gets the JSON schema and description of the 7 registered tools.
- The system prompt adds rules for each tool group (`prompts/knowledge_rules.md`,
  `prompts/ticket_rules.md`).

My code does not route by keywords. It controls what happens next:

- Unknown tool names are refused.
- Arguments are validated before anything runs.
- Failures go back to the model as error results.
- The loop is capped at 4 tool rounds, and the last call forbids tools so it always ends with text
  (`services/agent.py`).

The model choice matters a lot here. On my 20 live test scenarios, `openai/gpt-oss-120b` chose the
right tools every time (20/20). `qwen/qwen3.8-27b` passed 13/20: it made broken tool calls and
never prepared tickets.

## 5. How do you prevent unauthorized ticket creation?

"Ask before creating" is enforced in code, not only by the prompt (`tools/ticket_tools.py`).

1. Creating a ticket needs two tools.
   - `prepare_support_ticket` checks the details and saves them in the server-side session, one
     or more at a time. Once all four are there, it returns a summary to confirm. It writes nothing
     to the database.
   - `create_support_ticket` takes **no arguments**, so it can only create exactly the summary the
     student saw.
2. `create_support_ticket` refuses unless all three hold:
   - a complete summary is waiting;
   - it was shown in an **earlier** turn (the question counts only for the next message);
   - the student's current message is a clear yes.
3. The yes check (`services/confirmation.py`) is a fixed word list in English, Hindi and Hinglish.
   - "no", "nahi", "रद्द" and similar mean no: nothing is created and the question is withdrawn.
     The details stay, so the student can correct one and confirm again.
   - A yes with anything extra, like "yes but change my email", counts as unclear.
4. The details live on the server, so the browser can't forge them. A ticket left for another
   topic keeps its details, but a later stray "yes" can't create it: the summary must be shown
   and confirmed again.

My tests script a model that tries to create a ticket without asking, or ignores a "no". The code
refuses both.

Honest caveat: "authorized" here means *the student agreed*. There is no login, so anyone who can
open the page can raise a ticket. A real deployment needs sign-in and rate limiting.

## 6. What happens when the LLM gives incorrect information?

- **Prevention.** The prompt forbids inventing companies, cut-offs or deadlines. The model only
  gets placement facts from tool results, and every record says whether it is verified.
- **Things the code checks.**
  - A ticket ID in the reply that no tool returned is replaced with an honest message.
  - The "Ticket created" and status cards are built from database results, not from the model's
    text.
  - A ticket created just before the model fails is still reported, using the real ID.
- **What the code does not check.** Whether every sentence about placements matches the records.
  The **Sources** list lets the student compare, and all shipped data is labelled demo data.
- **Evidence.** In the live runs, gpt-oss-120b refused to make up a deadline and said it had no
  verified record for Google and Infosys. That is evidence for those scenarios, not a guarantee.
- **Next step.** Check the numbers and dates in a reply against the records that were returned.

## 7. What happens when speech recognition fails?

- **What is sent depends on the mode.** With dictation in text chat, the transcript lands in the
  message box, where the student can fix it. In a voice conversation it is sent when the student
  pauses, like in a real conversation. The model is told it may contain mistakes, and ticket
  details are always read back before the yes. Two failed rounds in a row pause the conversation
  instead of looping.
- **Each failure gets its own plain message:**
  - microphone blocked or missing;
  - silence (stops after about 8–10 seconds; Whisper mode doesn't upload silent audio);
  - recognition or network error;
  - recording longer than 60 seconds;
  - transcript longer than 1,000 characters.
- **Doubtful results get a "please check" warning:**
  - low confidence from the browser engine;
  - Whisper's own quality numbers look bad;
  - Whisper "hears" a stock phrase in silence ("Thank you for watching").
- **The model is warned too.** For voice input, the prompt says the text may contain mistakes and
  that names, emails and ticket IDs should be confirmed. Ticket details are always read back before
  the yes.
- **Engine fallback.** If Whisper is selected but has no key, the page uses the browser engine. If
  neither works, the mic button is disabled with an explanation.

## 8. What was the most difficult bug?

The hidden ticket success.

- **What happened.** In one turn, the model created a ticket, and then the LLM call for the final
  reply failed. The API returned 503 "assistant temporarily unavailable", even though the ticket
  was in the database. The student would think it failed and might try again.
- **Why it was hard.** It only appears when a failure happens at one exact moment. My safety rule
  "don't save a failed turn" was hiding a real action.
- **How I found it.** With a probe that made the LLM fail right after the create tool.
- **The fix** (`services/agent.py`).
  - The turn's tool events are kept outside the loop.
  - On a failure, if a `create_support_ticket` succeeded, the reply is built from the tool result:
    "Your support ticket is CC-… (status: open)". The turn is saved and the status is 200.
  - Any other failure is still an honest 503.
- **Proof.** The regression tests fail on the old code and pass on the new.

Another candidate is the model problem. `qwen/qwen3.8-27b` failed 7 of 20 live scenarios with
broken tool calls, and Groq's free plan limits it to 7,000 input tokens per minute. One call sends
about 4,100, so the second call of a tool question was often rate-limited. I measured this,
switched to `openai/gpt-oss-120b` (20/20), and made the retry wait for the provider's
`Retry-After` (up to 15 s). That turned out not to be enough for a voice conversation: see question 16.

## 9. What would break with 1,000 users?

In roughly the order things would fail:

1. **The LLM quota.**
   - Groq's free plan allows 100 requests a day and 8,000 tokens a minute for `gpt-oss-120b`.
   - A placement question takes two model calls of roughly 2,200-3,100 input tokens each
     (measured), so even one fast user can hit the minute's limit (question 16).
   - Fix: a paid plan or a different provider, per-user rate limits, and caching answers to common
     questions.
2. **Sessions in memory.**
   - Conversations and ticket drafts live in one Python process, capped at 500. With 1,000 active
     users, the least recently used ones would be dropped.
   - They are also lost on restart, and a second worker process wouldn't see them.
   - Fix: store sessions in Redis or the database.
3. **Concurrency.**
   - Each turn runs in a worker thread and blocks while waiting for the LLM, so one process
     handles a few dozen turns at once.
   - Fix: async HTTP calls and several workers behind a load balancer, once sessions are shared.
4. **SQLite.** It allows one writer at a time. Fine for demo tickets, but it needs Postgres for
   real load.
5. **No login and no rate limiting.** Anyone could flood tickets or use up the quota.

## 10. What did you deliberately choose not to build?

| Not built | Why |
|---|---|
| Multi-agent setup / LangGraph | One agent with 7 tools covers the job and is easy to test and explain |
| Vector database / embeddings | The data is small and structured; exact filters are more accurate |
| Login and user accounts | Out of scope for a few-hour prototype; listed as the top production gap |
| Staff dashboard, email queue | Tickets are demo tickets with no staff screen; emails are sent during the request, with no worker. Both are my first "next week" items |
| Microservices, Kubernetes, Docker | One FastAPI process is enough; no infrastructure to explain away |
| Frontend framework | Plain HTML/CSS/JS modules, with no build step |
| Word-by-word streaming | The stream sends real tool progress; the answer arrives in one piece, which is simpler and keeps the ticket-ID check before anything is shown |
| Own speech servers | Browser speech is free and needs no keys; Whisper is optional |
| Real placement data | I don't have verified data, and the brief says never to invent it, so everything is labelled demo data |

## 11. How does the voice conversation work?

It is a loop in the browser, `frontend/js/conversation.js`: listen, send, speak, listen again.

- It is a small state machine with phases such as listening, hearing, thinking, speaking, paused,
  muted and error. It has no DOM code: speech recognition, speech synthesis, the microphone monitor
  and the chat request are passed in as functions. `app.js` wires in the real ones and draws each
  phase on Mira's circle.
- A turn ends when the student is silent for about 1.5 seconds (2.5 s for a name, email or
  description, 3 s after an unfinished phrase), so there's no Send button. A tap on the circle
  ends it at once.
- What was heard goes to the **same** `/api/chat/stream` as typed text, with `input_mode: "voice"`.
  So the agent, tools, memory and ticket confirmation are exactly the same. There is no second
  "voice agent" to keep in sync.
- Voice and text share one session id and one chat log element, which is moved between the text
  view and the voice transcript. That is why switching modes never loses context.

## 12. How does automatic language detection work?

`backend/app/services/language.py` decides the language of **every** message before the model is
called, in this order:

1. An explicit request wins ("Achha, ab mujhe eligibility criteria Hindi mein samjhao.").
2. Mostly Devanagari means Hindi.
3. Otherwise it scores weighted evidence. Hindi points come from grammar words, verb endings,
   verb-last word order and postpositions; English points from English grammar words. Names,
   emails and campus terms like CGPA count for neither.
4. A short or neutral message ("ok", "yes", a ticket ID) keeps the conversation's language.

The previous language is only a fallback for step 4. It never overrides a message that clearly
shows a new language. The decision and its reason (`language_reason`: request, script, words,
context, default) go into the prompt and the API response.

I chose a heuristic over a trained model because it is instant, free and explainable, and I can
test it sentence by sentence (`tests/test_language.py`, 54 tests). The trade-off is that unusual
mixes can be misread.

The interesting bug: in a live test, "ok thanks" after a switch to Hindi was correctly detected as
Hindi, but the model replied in English. The prompt's general rule "reply in the language of the
latest message" beat my per-turn hint. I put the per-turn decision first, and the re-run replied in
Hindi. The lesson: code can decide, but the prompt must not contradict it.

## 13. How do you handle interruption and echo?

- **A tap on the circle always interrupts.** That works on every device.
- **Interruption by voice** (`frontend/js/mic-monitor.js`):
  - a Web Audio analyser reads the microphone level every 50 ms; it doesn't record anything;
  - it learns the room's noise level while nobody speaks;
  - when Mira's audio starts, it measures her echo for 0.6 seconds;
  - after that, only sound well above both, lasting 320 ms, counts as the student.

  The decision is a pure class, `InterruptDetector`, so it is unit-tested with level sequences.
- **Honest limits.** On loud speakers it can still misfire, and the first moment of the student's
  words can be lost. So headphones are recommended, it can be turned off in Settings, and it is not
  used on phones, where a second microphone capture can break speech recognition.

## 14. Is this real-time voice?

No, and I don't claim it is. It is **turn-based**: the browser's speech recognition gives the
student's words, the agent answers, and the browser's speech synthesis reads the answer.

- **What that costs:** Mira doesn't listen while she is thinking, and an interruption can lose the
  first moment of speech.
- **What it buys:** no paid real-time API, no audio streaming servers, everything unit-testable,
  and one agent for voice and text.
- **Real full-duplex voice** would need a streaming speech-to-speech model and a WebSocket audio
  pipeline. The confirmation guard would stay the same, because it is enforced at the tool.

## 15. How do you test voice without a microphone?

Three levels:

1. **JavaScript unit tests** (`tests/js/`, Node's built-in runner, no npm packages; also run by
   pytest). The voice loop gets fake speech, a fake microphone and a fake chat request, so each rule
   is a quick test: two silent rounds pause, a tap interrupts, two AI failures pause, a late reply
   after End is dropped. To check the tests can fail, I put three bugs into the loop on purpose,
   and each one made its own test fail.
2. **Browser checks** (`tests/browser/`, optional). The real page in headless Chrome, with speech,
   the microphone (a generated tone whose loudness the test controls) and permission stubbed:
   110 checks.
3. **Live LLM scenarios** for what only the real model can show: following a language switch, and a
   ticket confirmed by voice.

What none of these prove: recognition accuracy, voice quality and echo in a real room. That needs
a person with a microphone, and it is listed as pending.

## 16. Mira stopped answering after two or three exchanges. How did you find the cause?

- **Symptom.** After 2-3 exchanges the student saw "too many requests, try again in 30-50 seconds".
- **Measure, don't guess.** One tiny request to Groq returned its rate-limit headers: 100 requests
  a day and **8,000 tokens a minute** for `gpt-oss-120b`. A second probe showed Groq also counts
  part of the reserved reply length (`max_tokens`), not only the tokens used. Then I measured our
  requests offline: about 12,500 characters (roughly 2,600 tokens) of prompt and tool definitions
  on every call, two calls per placement question, and every full search result kept in the history and resent each turn. So
  a greeting plus one placement question already exceeded the minute.
- **Why it failed instead of waiting.** Groq asked for about 30 s; the retry waited at most 15 s,
  tried once, was refused again and gave up.
- **The fix, in two halves.**
  1. Send less: the model gets a short list from a search (which is also what the "list first,
     details on request" requirement needed), later turns keep only the names, the history has a
     size budget, and the prompt and schemas were trimmed. Requests no longer grow with the
     conversation.
  2. Wait properly: honour `Retry-After` up to 35 s, two retries, exponential backoff for other
     errors, a 40 s budget per call, and stream a `wait` event so the page says "Mira will answer
     in about 20 s" instead of looking frozen.
- **Honest limit.** On the free plan a fast conversation still hits the limit: in the live run
  Groq refused 9 calls, the app waited each one out (2-22 s), and no turn failed. A paid plan
  removes the waits without code changes.

## 17. How did you make the voice conversation feel natural?

I looked for causes in the code first, then fixed each one where it starts:

- **Lists read aloud.** The knowledge rules asked for a numbered list, the voice hint said "no
  lists", and the spoken copy read each line as a sentence. Now voice turns name a few
  opportunities in one sentence, and if a list still comes, `speech_text.py` joins short "Role –
  Company" items into "… at …, … at … and …".
- **Cut off mid-sentence.** The browser engine ended a turn 1.5 s after any words, so a breath
  after "I want to know about" sent half a question. Now unfinished endings ("about", "for the",
  "aur", "के") get 3 s, and the words still being recognised are kept. A browser check reproduces
  the old bug when the fix is removed.
- **Guessing misheard words.** The page marks a turn as unsure (low confidence, cut off by the time
  limit, or right after a voice interruption), and the model is told to ask, not guess. With
  Whisper, names from Mira's last reply go in as spelling hints.
- **Tickets.** The old tool wanted all four details at once and forgot an unanswered draft after
  one turn, so details lived only in the trimmed history and got asked again. Now each detail is
  saved as it comes (`ticket_fields.py` turns "priya dot sharma at gmail dot com" into an address
  and "placement" into a question: registration or eligibility?). Each turn's prompt says what is
  saved and whether the student is still on the ticket or has moved on. A ticket the student left
  isn't brought up again. "Not now" keeps it; "forget the ticket" discards it.
- **What the live runs added.** gpt-oss sometimes wrote several replies glued together
  ("…email?Please share your email."); the next turn copied it into seven questions. The server
  now keeps a reply up to its first question. A one-off 400 `tool_use_failed` is now asked for once
  more.

**Honest limits:** no real-microphone test; no Hindi audio (no Hindi voice to make clips); Chrome's
engine returned no words under automation; and the conversational ticket didn't finish live
before the day's free quota ran out, so the last three fixes rest on scripted tests.

## 18. "Muhammad Wasim" was heard as "Muhammad" and Mira asked for the email twice. What was wrong?

Two separate bugs that made each other worse. I ran the real conversation first (Groq, voice mode)
to see what actually happened, then read the code.

- **The model wasn't saving anything.** Asked "Can you raise a ticket?", gpt-oss answered "May I
  have your name?" without calling `prepare_support_ticket`, and kept collecting in its own words
  for four turns. With no server draft, the per-turn note that says what is saved never appeared.
  So "Muhammad", then "Wasim", looked like two names, and the email was asked twice.
  - Fix: on a ticket turn the first model call uses `tool_choice: "required"`. A ticket turn means
    the message mentions a ticket or complaint, or the last turn asked for a detail. Groq's
    gpt-oss-120b supports it; I checked with one live call before relying on it.
  - The model still replaced "Muhammad" with "Wasim" in the next live run. So the server now joins
    a lone second word to a one-word name, in a narrow, tested case.
- **The end of a turn was measured wrongly.** The browser engine ended a turn 1.5 s after the last
  *recognition result*, not after the last *sound*. Chrome reports words late, so after a short
  breath the timer ran out before "Wasim" arrived. Chrome can also end its session by itself,
  which ended the turn at once. Making the timeout longer would have slowed every reply, which the
  task said not to do without finding the cause. Instead:
  - the microphone level monitor (already used for interruption) says when the student last made
    sound, and the turn is held while they are still talking (at most 4 s without new words);
  - a session that ends by itself is restarted with the words kept;
  - the server says what Mira just asked for (`expects`), so only a name, email or description
    gets 2.5 s. Ordinary questions keep 1.5 s.
- **Proof.** A browser check replays Chrome-like late results. Against the old frontend it failed
  4 of 6 ("Muhammad" sent alone, the email split in two), and now it passes. The unit tests include
  the old behaviour on purpose: with no level monitor (phones), the name is still cut, and the
  limitations say so.

**Honest limit:** real speech in real Chrome can't be automated, so the end-of-turn fix is
verified with simulated recognizer timing, not a real microphone.

## 19. How do the ticket emails work, and how do you know one was really sent?

After a ticket is saved, the student gets a confirmation and the administrator a notice, through
the Gmail API.

- **One place.** `TicketService.create()` makes every ticket (form, conversation, API) and calls
  the notifier only after the commit. Every email error is caught and recorded, so email can never
  fail a ticket.
- **OAuth, not a password.**
  - Gmail's API takes OAuth, not an API key. I use the authorization code flow with PKCE and ask only
    for `gmail.send` (plus `openid email`, to show which account is connected), so the app can send
    but never read the mailbox.
  - The owner signs in once on a page that only answers on this computer. The single-use `state`
    blocks a forged callback, and PKCE makes a stolen code useless.
  - The refresh token is kept in a git-ignored settings file (owner-only on Linux and macOS), never
    in the page or the logs. I wrote the client with `httpx` instead of the Google SDK: two
    endpoints didn't justify a new dependency.
- **"Sent" only on proof.** An email is `sent` only when Gmail returns a message ID. A timeout or
  a 5xx is `unconfirmed`, not failed, because Gmail may have sent it, and it is never resent. The
  student hears what happened from those statuses: the model is given a note and told to say it,
  and nothing else. In the first live run the model ignored the note, so I added that next step.
- **No duplicate emails.** A table with a unique (ticket, kind) row. A request claims an email by
  inserting the row, so a retried request finds it and sends only what failed.
- **Proof.** 48 tests run the real app against a fake Google that checks PKCE and the tokens and
  records each message. They cover the brief's 7 scenarios and that no secret reaches a response or
  a log.

**Honest limit:** no email has gone through the real Gmail API yet, because it needs my own
Google sign-in. Everything up to Google's answer is tested; the real delivery is a manual check.

## Quick facts

| | |
|---|---|
| Stack | FastAPI, Pydantic, SQLAlchemy + SQLite, httpx, plain JS; Gmail API over OAuth (optional) |
| LLM | Groq `openai/gpt-oss-120b` via the OpenAI-compatible API (Gemini also supported); mock mode without a key |
| Tools | 7: three read-only knowledge tools, four ticket tools |
| Tests | 735 automated (`pytest`, scripted fake LLM and a fake Google; includes 74 JavaScript unit tests of the voice loop, the ticket form's checks and the ticket card), 20 + 3 + 1 + 2 + 1 live scenarios plus the conversation-flow, ticket form and email-note runs of 21 December, 13 first-version browser runs, 203 Mira browser checks, 5 synthetic clips through Whisper |
| Voice | Turn-based loop on the browser's speech recognition and synthesis; optional Groq Whisper; one agent for voice and text |
| Languages | English, Hindi, Hinglish, detected per message (explicit requests, script, weighted words, context fallback) |
| Data | 8 demo placement records, 10 demo FAQs, none verified |
| Real-person testing | Pending at the time of writing |
