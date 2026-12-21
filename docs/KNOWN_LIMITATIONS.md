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
- **The conversational ticket passed live once, end to end, with the name said in one go**
  (21 December 2026, voice mode): every detail asked once, the ticket created after "yes". In the
  same runs, three problems were found and fixed afterwards, and none of those fixes has been
  re-run live, because the day's free quota ran out:
  - a name said in two turns, which the server now joins (one later run saved "Muhammad Wasim",
    then stopped on the quota before the ticket was created);
  - a promised confirmation email that doesn't exist (now a rule);
  - a rejected forced tool call that showed the student an error (now asked again).

  See [TESTING.md](TESTING.md#conversation-flow-end-of-turn-and-natural-replies).
- **A follow-up about one detail can be answered without a lookup.** Asked "Can you give me the
  application link?" after the details, the model answered "not listed" without calling the tool,
  in the baseline and after the fixes. Later turns keep only names, so it didn't have the field.
  The answer was right, because no demo record has a link, but with real data that included one
  it could be wrong. The rules say to look it up again; nothing in the code enforces it.
- **Real speech quality.** Recognition accuracy and voice quality were not tested with a real
  microphone. Judging them needs a person with a microphone and speakers. What was tested:
  - Groq Whisper on five clips made with a Windows English voice (16 kHz): all five came back
    word for word, including a name, a spoken email and a sentence with a pause in the middle.
    Clean synthetic speech is far easier than a student in a room, so this shows that the pipeline
    works, not how accurate it is.
  - This computer has no Hindi voice, so **Hindi and Hinglish audio were not tested at all**.
  - **Chrome's own recognizer could not be tested with audio.** It is what the app uses by
    default. Under browser automation it heard the sound but returned no words, so everything
    about it was checked with simulated recognition results.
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
- **Real Gmail delivery.** The notification emails were tested against a fake Google only (the
  requests, the message, every error). No email has been sent through the real Gmail API yet: that
  needs an OAuth client and a sign-in by the account owner (README, Gmail notifications).

## Voice conversation (Mira)

- **Turn-based, not full duplex.** Mira listens, then thinks, then speaks. She does not listen while
  she is thinking, so words said then are lost. This is a loop around the browser's speech
  recognition and speech synthesis, not a streaming speech-to-speech model.
- **The end of a turn is a pause.** It is about 1.5 seconds, 2.5 seconds after Mira asks for a
  name, email or description, and 3 seconds when the words so far end like an unfinished sentence
  ("I want to know about", "aur", "के").
  - The unfinished-sentence check is a word list (English, Hinglish, Hindi). On desktop, sound from
    the student also holds the turn open, so a phrase that sounds finished followed by more speech
    is kept together. On a phone there is no level monitor: a student who pauses for 1.5 s after
    "Tell me about internships" and then says "for 2027" is still cut off, and the second part
    arrives as the next message.
  - Sound without new words holds the turn for at most 4 s. In a noisy room (a TV, people talking
    nearby) a turn can therefore end up to 4 s later than it would in a quiet one.
  - The longer waits work only with the browser engine, which shows the words as they are heard.
    With Whisper the page hears only sound, so the pause is always 1.5 s.
  - **The fix for "Muhammad Wasim" heard as "Muhammad" was tested with simulated Chrome results**
    (late words, a session that ends by itself, microphone sound), in unit tests and the headless
    browser. It has not been tested with a real microphone and Chrome's real recognizer, which
    can't be automated here. Check it by hand (README, manual voice checks).
  - When Mira finishes speaking, recognition starts again. Words said in the first fraction of a
    second, before it is ready, can be missed.
  - Pressing the circle ends a turn early. There is no way to make a turn longer except to keep
    talking.
- **Interrupting by voice is approximate.**
  - The first moment of what the student says while interrupting can be lost, because the
    recognizer starts after Mira stops. That turn is marked as unsure, so Mira checks a detail
    that could be wrong instead of acting on it, but she can't hear the lost words.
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
  may contain recognition mistakes and to ask rather than swap in its own guess, and ticket
  details are always read back before the student confirms, but a student may still need to
  correct a detail or switch to typing for an email address.
- **Spoken emails are converted, not guessed.** "priya dot sharma at gmail dot com", "at the rate"
  and similar become an address. If the words were run together oddly, Mira reads the address back
  and asks. An address that still isn't valid is asked for again. Unusual spoken forms aren't
  covered.
- **"Unsure" is a rough signal.** A turn is marked unsure when the recognizer reports low
  confidence, when the recording hit the time limit, or right after a voice interruption. Chrome
  often reports no confidence at all, so in practice the last two cases do most of the work. A
  confident mishearing is not caught.
- **Names from Mira's last reply help only Whisper.** With `STT_PROVIDER=groq_whisper`, company and
  role names from her last reply are sent as spelling hints. In the synthetic test this changed
  only the casing of a name that was already right. Chrome's engine takes no such hints.
- **Whisper's silence detection** now measures the room's noise and needs speech to be clearly
  louder. The numbers were tuned with a synthetic signal, not a real microphone in a real room.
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

## Notification emails

- **Off until the owner connects Gmail.** Without it, tickets are created as before, and the student
  is told no confirmation email was sent.
- **A personal Gmail account in Testing mode.** Google ends the access after 7 days, and emails then
  fail until Gmail is connected again. The sign-in shows "Google hasn't verified this app". Gmail's
  daily sending limits apply. Real use needs a college Google Workspace account and a published
  (verified) app.
- **Sent during the request.** The student waits for the two Gmail calls. There is no queue and no
  automatic retry: a `failed` email is sent again only if the same ticket is submitted again within
  the 10-minute duplicate window. An `unconfirmed` email (Gmail may have sent it) is never resent.
- **The saved refresh token is a plain file.** `instance/campusconnect.json` is git-ignored and, on
  Linux and macOS, readable by its owner only. On Windows only the user folder's permissions protect
  it, and it is not encrypted.
- **Any address can receive a confirmation.** The ticket's email is not verified, so a student can
  type someone else's address. With `ALLOWED_EMAIL_DOMAINS` set, only college addresses are
  accepted.
- **Delivery is not tracked after Gmail accepts the email.** "Sent" means Gmail returned a message
  ID; a bounce or a spam folder is not seen by the app.

## What is not production-ready

| Area | Current state | Needed for real use |
|---|---|---|
| Users | No login: anyone who can open the page can chat and create tickets | Student sign-in (e.g. college SSO) |
| Abuse and cost | No rate limiting on chat, tickets or speech upload | Per-user rate limits to protect the API quota |
| Conversations | Kept in server memory: lost on restart, only one process, idle ones expire after 2 hours, at most 500 kept, last 24 messages sent to the model | Sessions in Redis or a database |
| Tickets | Demo tickets in a local SQLite file. There is no staff screen and the status stays `open`. Emails go out only if the owner connects Gmail, and are sent during the request (no queue) | Postgres, a staff dashboard, a send queue with retries, a Google Workspace sending account |
| Duplicates | Same email and description within 10 minutes returns the existing ticket; a reworded description creates a new one | Smarter duplicate detection |
| Ticket privacy | The ticket ID is the only key. A lookup shows category, description, status and a masked email (not the name). IDs are random (about one billion possibilities), but there is no rate limiting | Lookups tied to the signed-in student |
| Data | Demo JSON files edited by hand | Verified data with an admin page and an audit trail |
| Deployment | Runs locally with `uvicorn --reload`; not deployed. No HTTPS, so a microphone only works on `localhost` | HTTPS hosting, several workers, monitoring |
| Load | No load testing | Load tests, async provider calls |

Other behaviour to know about:

- **If the model fails right after a ticket is created,** the student gets a short fixed reply with
  the real ticket ID instead of the model's full answer.
- **Ticket details are kept, the question is not.** Details given so far stay saved for the
  conversation (in server memory, so not across a restart). But the confirmation question counts only
  for the next message: after another topic, or after a "no", a later "yes" creates nothing, and Mira
  must show the summary and ask again.
- **Collecting ticket details still depends on what the model passes.** On a ticket turn the first
  model call must now call a tool (`tool_choice: "required"`), so the model can no longer answer
  without saving anything, which is what it did in the live run before this. But the tool still
  gets the details the model chose to pass, and the model may pass a wrong one.
  - A name given in two parts is joined by the server only in a narrow case: the saved name is one
    word and the student's whole next message is another single word. "Wasim Khan" said after
    "Muhammad" replaces the name, as a correction would.
  - The forced tool call also applies when the student changes the topic in the middle of a ticket
    ("actually, what's the deadline?"). The model can still call a search tool then, so the
    question is answered, but it can't answer from the conversation alone in that turn.
- **Everyday category words are a word list.** "placement", "documents", "login problem", "kuch
  aur" and similar map to the five categories; a word that isn't on the list is asked about. Just
  "placement" is asked about on purpose (registration or eligibility?).
- **Replies glued together are cut.** The model sometimes writes several replies in one answer (seen
  live). The server keeps the text up to the first question. A reply that really needed something
  after its question would lose it, which the rules (one question, at the end) make rare.
- **Some of the model's wording is fixed by code, not by the model.** The server removes "waiting
  for your response" narration, fillers after the question and repeated glued sentences, and
  changes "the record" to "the listing". These are word patterns. A new way of saying the same
  thing gets through until it is added.
- **Spoken replies can still sound written.** Live voice replies included "(e.g., placement
  registration, eligibility or technical)" and dashes in the category question, and some ended
  with a generic "Anything else I can help with?" despite the rule. The voice prompt can't grow
  much: each request is close to the size guard (16,713 of 16,800 characters), which protects the
  free plan's 8,000 tokens a minute.
- **Forcing a tool call has a cost.** Groq rejects some forced calls (400 `tool_use_failed`: 5 of
  22 forced calls in the live runs). The turn then takes one or two extra requests before it is asked
  without forcing. The student gets an answer, but a second or two later, and it uses more of
  the daily quota.
- **Progress shows tool steps only.** The page shows "Searching placement records…" and similar
  while it works, but the answer text arrives all at once (no word-by-word streaming).
- **The chat shown on the page is stored in the browser tab** (sessionStorage). If the connection
  drops mid-answer, the server may have saved a turn the page never showed.
- **Long answers are read only up to about 900 characters.** The rest stays on screen.
- **Only short lists are turned into a spoken sentence.** In voice mode Mira is asked to speak
  opportunities as a sentence. If she still writes a list, the spoken copy joins short items of
  one kind ("Data Analyst Intern – Demo Analytics Co." becomes "Data Analyst Intern at Demo
  Analytics Co.", with "and" before the last).
  Long or mixed items are read one by one with pauses.
- **Server logs** contain no messages, emails or keys.

## Testing

- **The first version's browser checks used local scripts that are not committed.** The README's
  manual checklists cover the same journeys by hand. The Mira browser checks are committed
  (`tests/browser/`) but optional: they need `npm install --no-save playwright-core` and are not run
  by `pytest`.
- **The JavaScript unit tests need Node 18+.** Without it, `pytest` skips them.
- No load testing was done.
- Real-person testing is pending (see above).
