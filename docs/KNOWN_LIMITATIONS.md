# Known limitations

CampusConnect, with its voice-first assistant Mira, is an assignment prototype built in a few
hours. This page lists:
- what it does not do;
- what has not been verified;
- the trade-offs made on purpose.

Test results are in [TESTING.md](TESTING.md) and the design is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Not verified yet

- **Testing by another real person is pending.** Nobody other than the developer has used the app
  yet. The [tester guide](TESTER_GUIDE.md) and [feedback form](FEEDBACK_TEMPLATE.md) are ready.
- **Real LLM behaviour beyond the scripted scenarios.** The 20 live scenarios were run once per
  model on 19 December 2026; `openai/gpt-oss-120b` passed 20/20. The 3 Mira scenarios were run
  once, plus one re-run after a fix. Model output varies between runs and wordings, so this is good
  evidence, not a guarantee.
- **Real speech quality.** Recognition accuracy and voice quality were tested only with simulated
  speech, a generated WAV file and a silent voice. Judging them needs a person with a microphone
  and speakers.
- **A real voice conversation has not been tried.** The voice loop was tested with fakes (unit
  tests) and with simulated speech and a synthetic microphone signal (browser checks). Turn-end
  timing with real pauses, interruption with real echo on speakers, and Whisper's language
  detection on real audio are unverified.
- **Screen readers.** Accessible names, language tags and focus were checked automatically, not
  with NVDA, JAWS or VoiceOver.
- **Browsers and devices.** Only desktop Chrome was tested, including tablet and phone-sized
  viewports for the layout. Edge, Firefox, Safari and real phones were not tested.
- **Gemini.** It is supported through the same code path as Groq, but it was not run against the
  real Gemini API.

## Voice conversation (Mira)

- **Turn-based, not full duplex.** Mira listens, then thinks, then speaks. She does not listen while
  she is thinking, so words said then are lost. This is a loop around the browser's speech
  recognition and speech synthesis, not a streaming speech-to-speech model.
- **The end of a turn is a pause of about 1.5 seconds.** A student who pauses mid-sentence to think
  may be cut off. Pressing the circle ends a turn early; there is no way to make a turn longer except
  to keep talking.
- **Interrupting by voice is approximate.**
  - The first moment of what the student says while interrupting can be lost, because the
    recognizer starts after Mira stops.
  - On speakers, the microphone also hears Mira. The detector measures her echo and needs clearly
    louder, sustained sound, but a loud room or loud speakers can still cause a false interruption,
    or make a real one harder.
  - Headphones work best. Tapping the circle always works, and voice interruption can be turned
    off in Settings.
  - It is not used on phones, where a second microphone capture can break speech recognition.
- **Pauses instead of endless listening.** After two silent rounds, two recognition errors or two
  AI-service failures, and whenever the tab goes to the background, the conversation pauses until
  the student taps. That is deliberate (no unattended open microphone), but it means a tap is needed
  to continue.
- **Audio autoplay.** Most browsers block Mira's spoken welcome until the student clicks. The page
  detects this and greets after the click, but a first-time visitor usually sees, not hears, the
  welcome.
- **Microphone permission is checked up front only where the browser supports it** (the
  Permissions API, for example Chrome and Edge). Elsewhere, a blocked microphone is found when voice
  starts.
- **The voice conversation needs speech recognition.** In browsers without it (Firefox) and
  without the Whisper engine configured, only text chat and spoken replies are available, and the
  page says why.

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
- **Company names and email addresses** are the most common mistakes. With dictation in text chat
  the transcript is shown for editing before it is sent. **In a voice conversation it is sent as
  soon as the student pauses**, so a misheard word reaches the model. The model is told the text
  may contain recognition mistakes and to ask when something important is unclear, and ticket
  details are always read back before the student confirms, but a student may still need to
  correct a detail or switch to typing for an email address.
- **The browser engine can't detect the language from audio.** It must be told a language before
  listening. In Auto-detect mode it uses Hindi (`hi-IN`) after a Hindi reply and Indian English
  (`en-IN`) otherwise.
  - Hindi after English: Indian English recognition can write Hindi speech in Roman letters
    ("mujhe internship chahiye"), which the detector reads as Hinglish, so Mira switches. But it can
    also turn Hindi into wrong English words; then she may answer in English. Saying "Hindi mein
    baat karo", choosing Hindi in Settings, or typing fixes it.
  - English after Hindi: Hindi recognition can write English speech in Devanagari ("टेल मी मोर…").
    The detector now recognises that as English, so Mira switches back. It is a word-list check, so
    a sentence with few grammar words may stay Hindi.
  - None of this was tested with a real microphone and real speech; the cases above come from
    typed transcripts. Whisper (`STT_PROVIDER=groq_whisper`) detects the language from the audio
    and avoids the guessing.
- **From another device on the network over plain `http`,** the microphone is blocked by the
  browser. Typing still works.

## Language

- **Language detection is a heuristic, not a trained model.** It scores the script, weighted Hindi
  and English grammar words, Hindi verb endings and word order, and explicit requests ("Hindi mein
  samjhao"). Short or neutral messages keep the conversation's language. Unusual mixes can still be
  misread, for example a Hinglish sentence made mostly of English words.
- **The reply language is decided in code but written by the model.** The prompt tells the model
  which language to use, and says so explicitly when the student has just switched. In the live
  tests it followed, after one fix (it had answered "ok thanks" in English during a Hindi
  conversation). A different wording could still slip.
- **The style rules are instructions, not guarantees.** Short answers, a names-only list first and
  no second self-introduction are asked for in the prompt and checked in the live run, but the
  model can occasionally give a longer answer or more detail than asked.
- **Mira is a persona in the prompt.** She speaks of herself in the feminine form in Hindi and
  Hinglish because the prompt asks for it; the model can occasionally slip.
- **Hindi replies can be terse.** In the live run, a Hindi message about a registration problem got
  "please tell me your full name" without first saying a ticket would be raised.
- **The yes/no check uses word lists.** "yes", "haan", "हाँ" and similar count as yes. Anything
  else is treated as unclear, and the student is asked again. This fails safe (no ticket without a
  clear yes), but unusual phrasings may need a second answer.
- **Spoken replies depend on the voices installed.** Many setups have no Hindi voice. The app then
  says so and shows the answer as text only. Hinglish is read by an Indian English voice when one
  is available, and can sound unnatural. Mira prefers a female voice in each language, but if the
  only voice for a language is male, she uses it, so she may not sound like the same person in
  every language.
- Only English, Hindi and Hinglish are supported. Other Indian languages are not.

## Provider dependencies

- **Real answers need an LLM provider and a key.** Without one, the app runs in mock mode with
  placeholder replies and no placement facts.
- **The model matters.** On the same tests, `openai/gpt-oss-120b` passed 20/20, while Groq's
  preview model `qwen/qwen3.8-27b` passed 13/20 (broken tool calls, tickets never prepared).
  Preview models can be withdrawn at short notice; Groq retired `llama-3.3-70b-versatile` in
  August 2026.
- **Free-plan limits are tight.**
  - Groq's free plan for `openai/gpt-oss-120b` allows 100 requests a day and **8,000 tokens a
    minute** (read from Groq's rate-limit headers on 2026-12-19). Groq also counts part of each
    call's reserved reply length (`LLM_MAX_TOKENS`, 1,024) against the minute's budget, not just
    the tokens actually used.
  - Every model call sends the system prompt and tool definitions (about 2,200 input tokens,
    measured; about 14% less than before by character count) plus the conversation, and a
    question that uses a tool needs two calls. Old search results no longer pile up in the
    conversation, but in a fast conversation the minute's budget can still run out after a few
    placement questions.
  - When it does, the server waits as long as Groq asks (each wait up to 35 seconds; 2-22 s in the
    live run) and then answers. Waits can stack: in the live run one turn waited twice in each of
    its two calls and took about 41 s. The student sees "The AI service is busy for a moment. Mira will answer in about
    20 s…", so this is a pause, not an error. Only if Groq asks for a longer wait (for example
    the day's 100 requests are used up) does the student get an error, which says roughly when to
    try again.
  - A paid plan, or a model with higher limits, removes the waits; nothing in the code needs to
    change.
  - A live-test run and a tester session do not fit in one day's quota.
- **Old search results are kept only as names.** To keep requests small, later turns see an
  earlier placement result only as its company and role names. A follow-up question about an
  earlier record therefore makes a fresh lookup (one more tool call); that is also what keeps the
  details accurate.
- **The placement records have no responsibilities or duration fields.** When a student asks for
  an opportunity's details, Mira gives what the record has (batches, minimum CGPA, skills,
  location, stipend, deadline, how to apply) and says responsibilities and duration aren't listed.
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
- **The chat shown on the page is stored in the browser tab** (sessionStorage). If the connection
  drops mid-answer, the server may have saved a turn the page never showed.
- **Long answers are read only up to about 900 characters.** The rest stays on screen.
- **Server logs** contain no messages, emails or keys.

## Testing

- **The first version's browser checks used local scripts that are not committed.** The README's
  manual checklists cover the same journeys by hand. The Mira browser checks are committed
  (`tests/browser/`) but optional: they need `npm install --no-save playwright-core` and are not run
  by `pytest`.
- **The JavaScript unit tests need Node 18+.** Without it, `pytest` skips them.
- No load testing was done.
- Real-person testing is pending (see above).
