# CampusConnect: submission note

> **Before submitting:** fill in the two places marked **[TO FILL]** (the real-person test and the
> other AI assistant), or remove them. Everything else describes what actually happened.

## Who it's for and why I picked it

CampusConnect is for college students, mainly final-year students going through placements. At
college, placement information is scattered across PDFs, notice boards and WhatsApp groups, and
it's easy to miss or misread something. My friends and I have missed or misunderstood placement
details ourselves. A lot of students are also more comfortable asking in Hindi or Hinglish than in
formal English.

It also suited a voice agent. It isn't only answering questions: there's a real action too,
raising a support ticket. So I could build tool calling, a confirmation step and a database write,
not just a chatbot.

## What it does

- You can talk to the assistant, **Mira**, hands-free, or type, in English, Hindi or Hinglish.
  She greets you, listens, answers on screen and out loud, and listens again; you can interrupt her.
  Voice and text are one conversation, so switching keeps everything. The language is detected
  for every message, and she switches when asked ("Hindi mein samjhao").
- Placement answers come from a structured search over placement records and FAQs. Each answer
  shows its sources, and the data is clearly labelled. All the data in this version is **demo
  data** (fictional companies), because I don't have verified college data and didn't want to
  invent any.
- If something isn't in the data, it says so instead of guessing.
- It can raise a support ticket. It collects the details, reads them back and asks "Would you like
  me to create this support ticket?". The ticket is created in SQLite only after a clear yes, and
  that check is in the code, not just the prompt. You can check a ticket's status later by its ID.

## What broke and how I fixed it

- **The first model kept failing at tool calls.** Groq's preview model `qwen/qwen3.8-27b` passed
  only 13 of my 20 live test scenarios. Its tool calls were often rejected as malformed, and it
  never actually prepared tickets. I tried `openai/gpt-oss-120b` on the same scenarios, it passed
  20/20, and I switched.
- **Free-tier rate limits.** I measured Groq's free plan: the qwen model allows 7,000 input tokens
  per minute, but one call from my app sends about 4,100 (system prompt plus tool definitions). A
  question that uses a tool needs two calls, so the second one often hit the limit. I changed the
  retry to wait as long as Groq asks (Retry-After), up to 15 seconds, instead of giving up after a
  short wait. Later, in voice conversations, that still failed after 2-3 exchanges: Groq allows 8,000
  tokens a minute and my requests resent every earlier search result. I made requests smaller (a
  short list first, old results kept only as names) and made the app wait as long as Groq asks,
  showing the wait on screen.
- **A ticket was saved but the student saw an error.** In testing, if the AI failed right after
  creating a ticket, the student got "assistant temporarily unavailable" even though the ticket
  existed. Now, if a ticket was really created, the reply is built from the database result, so the
  student always gets the real ticket ID.
- **Retired model and a config mix-up.** Groq had retired `llama-3.3-70b-versatile`, the model I
  first planned to use. My `.env` also used `GROQ_MODEL` while the app reads `LLM_MODEL`, so the
  model setting was ignored. I fixed the setting name and updated the README and `.env.example`.

Integration testing also caught a few smaller bugs, such as the Yes/No buttons turning off after a
ticket lookup and Clear chat doing nothing while an answer was loading. They are listed in
`docs/TESTING.md`.

**Making it voice-first (Mira).** After the first version I turned it into a voice-first assistant:
a welcome screen, a hands-free voice conversation, automatic language detection instead of a
language menu, and voice-specific error handling. Things that came up:
- **The model ignored a language switch.** In a live test, after the student switched to Hindi,
  "ok thanks" was correctly kept as Hindi by the detector, but the model replied in English. The
  general "reply in the language of the latest message" rule in the prompt beat the per-turn
  instruction. I put the per-turn decision first and said short replies don't switch the language,
  and the re-run answered in Hindi.
- **Browsers block audio until the user clicks,** so a spoken welcome on page load was unreliable,
  and unexpected sound on load is unwelcome anyway. The welcome screen is now silent, and Mira
  introduces herself only after **Start conversation** is pressed.
- **The microphone can't be left open.** The voice loop pauses after repeated silence or errors,
  and when the tab goes to the background.
- **It is turn-based, not real-time streaming.** It uses the browser's speech recognition and
  speech synthesis in a listen, think, speak loop. Real-time speech-to-speech would need a paid
  streaming API.
- **A ticket by voice felt like filling in a form.** The tool wanted every detail at once, so
  details lived only in the chat history and got asked for again. Now each detail is saved as the
  student gives it. The student can change the topic or say "not now" and come back later without
  repeating anything. A pause in the middle of a sentence no longer ends the turn. The live runs
  also found the model sometimes gluing several replies into one, which the server now cuts at the
  first question.

## When someone else tested it

**Not done yet at the time of writing.** I have prepared a tester guide and a feedback form
(`docs/TESTER_GUIDE.md`, `docs/FEEDBACK_TEMPLATE.md`).

**[TO FILL after a real session]** Who tried it (first name or "a classmate"), what they did,
where they got stuck, and what they said, in their words. Leave this as "not done yet" if nobody
has tested it.

## What I'd build next with one more week

1. **Real placement data and an admin page,** so the placement cell can add and verify records
   with a source and date, instead of editing JSON by hand.
2. **A staff ticket dashboard** to update ticket status, with an email to the student when it
   changes.
3. **Login and rate limits,** so only students can raise tickets and nobody can use up the AI
   quota.
4. **Deployment on HTTPS with persistent sessions** (Redis or a database instead of server memory),
   so it works on phones and survives restarts.
5. **Test the voice conversation with real students,** with real microphones and speakers, to tune
   when a turn ends and how interruption handles echo.

## Tools and AI systems used

- **Claude Code (Claude Opus 5.5):** my coding assistant. I worked in planned stages, for the
  first version and then for the voice-first Mira enhancement. It wrote most of the code, tests and
  docs, and I reviewed, tested and approved each stage and made the commits myself.
- **Groq:** `openai/gpt-oss-120b` is the app's LLM. I also tried `qwen/qwen3.8-27b`.
- **[TO FILL]** Other AI assistant: name it and say what you used it for, or remove this line.
- **VS Code and GitHub.**
- **In the app:** FastAPI, SQLAlchemy with SQLite, plain HTML/CSS/JavaScript, and the browser's
  speech recognition, speech synthesis and Web Audio (for the microphone level).
