# Known limitations

CampusConnect is an assignment prototype built in a few hours. This page lists what it does not
do, what has not been verified, and the trade-offs made on purpose. Test results are in
[TESTING.md](TESTING.md).

## Not verified yet

- **Real LLM behaviour beyond the scripted scenarios.** The 20 live scenarios were run once per
  model on 19 December 2026 (`openai/gpt-oss-120b`: 20/20). Model output varies between runs and
  wordings, so this is good evidence, not a guarantee.
- **Real speech quality.** Recognition accuracy and voice quality were tested only with simulated
  speech, a generated WAV file and a silent voice. They need a person with a microphone and
  speakers (Stage 10).
- **Browsers and devices.** Tested in desktop Chrome only (with a phone-sized viewport for layout).
  Edge, Firefox, Safari and real phones were not tested.

## Data

- **All placement records and FAQs are demo data.** The companies are fictional (8 records,
  10 FAQs) and none is marked verified. The app is built to label demo data, but it contains no
  real college information. Real data must be added to `data/*.json` with sources and dates, then
  checked with `scripts/validate_data.py`.
- Deadlines are compared with the server's local date.

## AI answers

- **The model matters.** On the same tests, `openai/gpt-oss-120b` passed 20/20 and Groq's preview
  model `qwen/qwen3.8-27b` passed 13/20 (broken tool calls, tickets never prepared). Preview models
  can also be withdrawn at short notice; Groq retired `llama-3.3-70b-versatile` in August 2026.
- **Free-plan limits are tight.** Groq's free plan allows 100 requests a day per model and limits
  tokens per minute. Every model call sends the system prompt and tool definitions (about 4,100
  input tokens), and a question that uses a tool needs two calls. When the limit is hit the app
  waits up to 15 seconds and then answers; if it is still busy, the student sees "too many
  requests, please wait". A live-test run plus a tester session do not fit in one day's quota.

- **Not inventing placement facts is a prompt rule, not a code check.** The model is told never to
  invent companies, cut-offs or deadlines, and every record it receives says whether it is
  verified. The code does check ticket IDs (an ID that no tool returned is replaced), but it cannot
  check every sentence the model writes about placements. Safety nets: the **Sources** block under
  an answer lists the records actually returned by the search, marked as demo data.
- **Hinglish is best effort.** Language is detected with a simple word-list heuristic. Short or
  mixed messages can be classified as English, so the reply may come back in English.
- **Hindi replies can be terse.** In the live run, a Hindi message about a registration problem got
  "please tell me your full name" without first saying a ticket would be raised.
- **The confirmation check uses word lists.** "yes", "haan", "हाँ" and similar count as yes; anything
  else is treated as unclear and the student is asked again. This fails safe (no ticket without a
  clear yes), but unusual phrasings may need a second answer.
- **An unanswered ticket draft expires** after one unrelated message, so a later "yes" does not
  create it. The student has to ask again.
- **If the model fails right after a ticket is created,** the student gets a short fixed reply with
  the real ticket ID instead of the model's full answer.
- **Progress shows tool steps only.** The page shows "Searching placement records…" and similar
  while it works, but the answer text arrives all at once (no word-by-word streaming).
- `/api/health` checks that a key is *set*, not that it *works*. With a wrong key or an
  unreachable provider the status pill still shows "Online"; the first message then gets a clear
  error.

## Conversations

- **Conversation memory is in server memory.** It is lost when the server restarts, and it only
  works with one server process. Idle conversations expire after 2 hours; at most 500 are kept;
  only the last 24 messages are sent to the model.
- **The chat shown on the page is stored in the browser** (localStorage). If the connection drops
  mid-answer, the server may have saved a turn the page never showed.

## Tickets

- **Tickets are demo tickets.** They are stored in a local SQLite file. Nobody is notified, no
  email is sent, and there is no staff screen to update a ticket's status, so it stays `open`.
- **Duplicate protection is simple.** The same email and description within 10 minutes returns
  the existing ticket. A slightly reworded description creates a new one.
- SQLite is fine for a demo, not for many simultaneous users.

## Security and privacy

- **No login.** Anyone who can open the page can chat and create tickets.
- **A ticket ID is the only key to a ticket.** Looking up an ID shows its category, description,
  status and a masked email (not the name). IDs are random (about one billion possibilities), but
  there is no rate limiting, so this is not suitable for real personal data as is.
- **No rate limiting** on chat, tickets or speech upload. A public deployment would need it to
  protect the free-tier API quota.
- Student messages are sent to the configured LLM provider (and recordings to Groq when Whisper
  is used). The server logs do not contain messages, emails or keys.

## Voice

- **Browser speech recognition** needs Chrome or Edge, an internet connection, and `localhost` or
  `https`. Firefox does not support it. The optional Whisper engine needs a Groq key and accepts up
  to 60 seconds per recording.
- **Spoken replies depend on the voices installed in the browser.** Many setups have no Hindi
  voice; the app then says so and shows the answer as text only. Hinglish is read with an Indian
  English voice when one is available, which can sound unnatural.
- Long answers are read only up to about 900 characters; the rest is on screen.
- Company names and email addresses are the most common recognition mistakes, which is why the
  transcript is always shown for editing before it is sent.

## Testing

- The browser checks were run with local scripts that are not part of the repository (they need
  a Node.js setup the app does not). The README's manual checklists cover the same journeys by hand.
- No load testing was done.
