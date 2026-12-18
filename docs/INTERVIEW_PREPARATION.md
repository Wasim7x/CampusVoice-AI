# Interview preparation

Short answers to likely questions about CampusConnect. Every answer describes the code as it is.
File names are given so each point can be shown on screen.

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
- The transcript goes into the message box to check before sending.
- The answer is always shown as text first.
- Typing always works.

Spoken and typed messages go through the same agent. The only difference is
`input_mode: "voice"`, which tells the model the text may contain recognition mistakes.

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
   - `prepare_support_ticket` validates the details and saves a draft in the server-side session.
     It writes nothing to the database.
   - `create_support_ticket` takes **no arguments**, so it can only create exactly the draft the
     student saw.
2. `create_support_ticket` refuses unless all three hold:
   - a draft exists;
   - the draft was shown in an **earlier** turn;
   - the student's current message is a clear yes.
3. The yes check (`services/confirmation.py`) is a fixed word list in English, Hindi and Hinglish.
   - "no", "nahi", "रद्द" and similar mean no, and the draft is dropped.
   - A yes with anything extra, like "yes but change my email", counts as unclear.
4. The draft lives on the server, so the browser can't forge it.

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

- **Nothing is sent automatically.** The transcript lands in the message box, where the student
  can fix it or type instead.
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
`Retry-After` (up to 15 s).

## 9. What would break with 1,000 users?

In roughly the order things would fail:

1. **The LLM quota.**
   - Groq's free plan allows about 100 requests a day per model, plus a tokens-per-minute limit.
   - A placement question takes two model calls of about 4,100 input tokens each.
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
| Staff dashboard, email notifications | Tickets are demo tickets; this is my first "next week" item |
| Microservices, Kubernetes, Docker | One FastAPI process is enough; no infrastructure to explain away |
| Frontend framework | Plain HTML/CSS/JS modules, with no build step |
| Word-by-word streaming | The stream sends real tool progress; the answer arrives in one piece, which is simpler and keeps the ticket-ID check before anything is shown |
| Own speech servers | Browser speech is free and needs no keys; Whisper is optional |
| Real placement data | I don't have verified data, and the brief says never to invent it, so everything is labelled demo data |

## Quick facts

| | |
|---|---|
| Stack | FastAPI, Pydantic, SQLAlchemy + SQLite, httpx, plain JS |
| LLM | Groq `openai/gpt-oss-120b` via the OpenAI-compatible API (Gemini also supported); mock mode without a key |
| Tools | 7: three read-only knowledge tools, four ticket tools |
| Tests | 396 automated (`pytest`, scripted fake LLM), 20 live scenarios (gpt-oss-120b 20/20), 13 browser check runs |
| Data | 8 demo placement records, 10 demo FAQs, none verified |
| Real-person testing | Pending at the time of writing |
