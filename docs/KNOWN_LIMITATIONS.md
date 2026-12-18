# Known limitations

CampusConnect is an assignment prototype built in a few hours. This page lists:
- what it does not do;
- what has not been verified;
- the trade-offs made on purpose.

Test results are in [TESTING.md](TESTING.md) and the design is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Not verified yet

- **Testing by another real person is pending.** Nobody other than the developer has used the app
  yet. The [tester guide](TESTER_GUIDE.md) and [feedback form](FEEDBACK_TEMPLATE.md) are ready.
- **Real LLM behaviour beyond the scripted scenarios.** The 20 live scenarios were run once per
  model on 19 December 2026; `openai/gpt-oss-120b` passed 20/20. Model output varies between runs
  and wordings, so this is good evidence, not a guarantee.
- **Real speech quality.** Recognition accuracy and voice quality were tested only with simulated
  speech, a generated WAV file and a silent voice. Judging them needs a person with a microphone
  and speakers.
- **Browsers and devices.** Only desktop Chrome was tested, including a phone-sized viewport for
  the layout. Edge, Firefox, Safari and real phones were not tested.
- **Gemini.** It is supported through the same code path as Groq, but it was not run against the
  real Gemini API.

## Speech recognition

- **The browser engine has requirements.**
  - It works in Chrome and Edge; Safari only partly, Firefox not at all.
  - It needs an internet connection.
  - The page must be opened from `localhost` or `https`.
  - The audio goes to the browser maker's speech service.
- **The optional Whisper engine** needs a Groq key and accepts up to 60 seconds (5 MB) per
  recording. Groq's free plan rate-limits it too.
- **Hinglish has no dedicated mode** in either engine, so mixed scripts are expected: English words
  in Devanagari, or Hindi in Roman letters.
- **Accuracy drops** with background noise, strong accents, and very short or very long clips.
- **Company names and email addresses** are the most common mistakes. This is why the transcript
  is always shown for editing before it is sent, and why ticket details are read back before the
  student confirms.
- **From another device on the network over plain `http`,** the microphone is blocked by the
  browser. Typing still works.

## Language

- **Language detection is a heuristic.** It counts Devanagari letters and checks a Hinglish word
  list. Short or mixed messages can be classified as English, so the reply may come back in
  English.
- **Hindi replies can be terse.** In the live run, a Hindi message about a registration problem got
  "please tell me your full name" without first saying a ticket would be raised.
- **The yes/no check uses word lists.** "yes", "haan", "हाँ" and similar count as yes. Anything
  else is treated as unclear, and the student is asked again. This fails safe (no ticket without a
  clear yes), but unusual phrasings may need a second answer.
- **Spoken replies depend on the voices installed.** Many setups have no Hindi voice. The app then
  says so and shows the answer as text only. Hinglish is read by an Indian English voice when one
  is available, and can sound unnatural.
- Only English, Hindi and Hinglish are supported. Other Indian languages are not.

## Provider dependencies

- **Real answers need an LLM provider and a key.** Without one, the app runs in mock mode with
  placeholder replies and no placement facts.
- **The model matters.** On the same tests, `openai/gpt-oss-120b` passed 20/20, while Groq's
  preview model `qwen/qwen3.8-27b` passed 13/20 (broken tool calls, tickets never prepared).
  Preview models can be withdrawn at short notice; Groq retired `llama-3.3-70b-versatile` in
  August 2026.
- **Free-plan limits are tight.**
  - Groq's free plan allows about 100 requests a day per model and limits tokens per minute.
  - Every model call sends the system prompt and tool definitions (about 4,100 input tokens), and
    a question that uses a tool needs two calls.
  - When the limit is hit, the app waits up to 15 seconds and tries once more. If it is still
    limited, the student sees "too many requests, please wait".
  - A live-test run and a tester session do not fit in one day's quota.
- **`/api/health` checks that a key is set, not that it works.** With a wrong key or an unreachable
  provider, the status pill still shows "Online". The first message then gets a clear error.
- **Speech depends on the browser vendor** (Google or Microsoft speech services) or on Groq for
  Whisper. Student messages go to the LLM provider, and recordings go to Groq in Whisper mode.

## Demo data

- **All placement records and FAQs are demo data.** The companies are fictional (8 records,
  10 FAQs) and none is marked verified. The app is built to label demo data, but it contains no
  real college information. Real data must be added to `data/*.json` with sources and dates, then
  checked with `scripts/validate_data.py`.
- **There is no admin screen.** Records are edited by hand in JSON. The server reloads the file
  automatically.
- **Deadlines are compared with the server's local date.** Records whose deadline has passed are
  hidden by default, so the same question gives different results on different days.
- **Not inventing placement facts is a prompt rule, not a code check.** The model is told never to
  invent companies, cut-offs or deadlines, and every record it receives says whether it is
  verified. The code checks ticket IDs (an ID that no tool returned is replaced), but it cannot
  check every sentence the model writes about placements. As a safety net, the **Sources** block
  under an answer lists the records the search actually returned, marked as demo data.
- **FAQ answers are general guidance,** not college policy.

## What is not production-ready

| Area | Current state | Needed for real use |
|---|---|---|
| Users | No login: anyone who can open the page can chat and create tickets | Student sign-in (e.g. college SSO) |
| Abuse and cost | No rate limiting on chat, tickets or speech upload | Per-user rate limits to protect the API quota |
| Conversations | Kept in server memory: lost on restart, only one process, idle ones expire after 2 hours, at most 500 kept, last 24 messages sent to the model | Sessions in Redis or a database |
| Tickets | Demo tickets in a local SQLite file. Nobody is notified, there is no staff screen, and the status stays `open` | Postgres, a staff dashboard, email notifications |
| Duplicates | Same email and description within 10 minutes returns the existing ticket; a reworded description creates a new one | Smarter duplicate detection |
| Ticket privacy | The ticket ID is the only key. A lookup shows category, description, status and a masked email (not the name). IDs are random (about one billion possibilities), but there is no rate limiting | Lookups tied to the signed-in student |
| Data | Demo JSON files edited by hand | Verified data with an admin page and an audit trail |
| Deployment | Runs locally with `uvicorn --reload`; not deployed. No HTTPS, so a microphone only works on `localhost` | HTTPS hosting, several workers, monitoring |
| Load | No load testing | Load tests, async provider calls |

Other behaviour to know about:

- **If the model fails right after a ticket is created,** the student gets a short fixed reply with
  the real ticket ID instead of the model's full answer.
- **An unanswered ticket draft expires** after one unrelated message, so a later "yes" does not
  create it. The student has to ask again.
- **Progress shows tool steps only.** The page shows "Searching placement records…" and similar
  while it works, but the answer text arrives all at once (no word-by-word streaming).
- **The chat shown on the page is stored in the browser** (localStorage). If the connection drops
  mid-answer, the server may have saved a turn the page never showed.
- **Long answers are read only up to about 900 characters.** The rest stays on screen.
- **Server logs** contain no messages, emails or keys.

## Testing

- **Browser checks used local scripts that are not committed** (they need a Node.js setup the app
  does not). The README's manual checklists cover the same journeys by hand.
- No load testing was done.
- Real-person testing is pending (see above).
