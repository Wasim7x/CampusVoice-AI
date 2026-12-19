# Demo video script (under 5 minutes)

Planned length: **4 minutes 45 seconds**. Times are targets; the spoken lines are suggestions to say
in your own words.

## Before recording

- [ ] `.env` has `LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-120b` and your key. Restart the
      server and check that the status pill shows **Online · AI: groq**.
- [ ] **Quota.** The demo uses about 15–20 model requests, and the free plan allows about 100 a day
      per model. Rehearse once, then record. Don't run the live test suite on the same day.
- [ ] Use Chrome or Edge at **http://localhost:8000**. Allow the microphone. In **Settings**, keep
      speech recognition on **Auto-detect** and the speaking speed on Normal. Click **Clear chat**,
      then open the page in a new tab so it starts on Mira's welcome screen.
- [ ] Check that a Hindi or Hinglish answer is read aloud. If the browser has no Hindi voice, the
      app shows a note. That is fine to show, but know it in advance.
- [ ] Use demo details only: **Test Student**, **test.student@example.com**. Never use a real
      student's name or email.
- [ ] Close other tabs and turn off notifications. Use a headset, so Mira's voice doesn't echo into
      the microphone and interrupt her.
- [ ] **Time the spoken answers.** A full placement answer can take 30 seconds or more to read out.
      Let the first answer play for a few seconds, then tap the circle (or press Esc) to interrupt
      her. Showing the interruption is part of the demo.
- [ ] **Dates matter.** Records whose deadline has passed are hidden, so the list of internships
      depends on the day you record. Check the answers during the rehearsal.

**Using a real person:** if a classmate can join, let them do steps 4 and 7 (the language switch
and the voice ticket) on camera. Mention them only with their permission. If nobody is available,
do it yourself, and don't call it a tester session.

**Honesty rules for the video:**
- You may trim silent waiting time. Don't cut or re-order answers to hide a mistake.
- If the model says something wrong, leave it in and explain it. That is a good moment to mention
  the Sources list and the limitations.
- Don't show a simulated session as a real user test.

## Script

| # | Time | Do | Say (suggested) |
|---|---|---|---|
| 1 | 0:00–0:20 | Face camera or show the title | "At my college, placement information is spread across PDFs, notice boards and WhatsApp groups, and it's easy to miss a detail. A lot of students would also rather ask in Hindi or Hinglish. So I built CampusConnect, with a voice assistant called Mira who answers placement questions and can raise a support ticket." |
| 2 | 0:20–0:40 | Show the welcome screen. Mira greets out loud, or click **Start conversation** if the browser blocked audio | "This is running locally, connected to a model on Groq. Browsers usually block sound until you click, so if her welcome can't play, the button changes and she greets after the click. All the placement data here is demo data: the companies are fictional, and the app labels them that way." |
| 3 | 0:40–1:20 | Start the voice conversation and say: **"Show AI internships for the 2027 batch."** Pause. Point at the step under the circle ("Searching placement records…"). Let her answer for a few seconds, then tap the circle | "I just talk and pause; there's no Send button. While she works, it shows the real step she's on. The answer comes from the records she found. And I can interrupt her: I tap, she stops and listens." |
| 4 | 1:20–1:55 | Say: **"Achha, ab mujhe eligibility criteria Hindi mein samjhao."** Let the Hindi answer play briefly | "I never chose a language. The server detects it on every message, and follows a request like this one, so she switches to Hindi. Short replies like 'ok' keep the language we're in." |
| 5 | 1:55–2:30 | Press **Text chat**. Type: **"What is the minimum CGPA and deadline for Demo Vision AI?"** Open the **Sources** block under the answer | "Same conversation, now typed: what we said by voice is all here. Under the answer, Sources shows the exact record it used, with the Demo data badge, where it came from and when it was last updated. The model has to answer from that, not from memory." |
| 6 | 2:30–2:50 | Type: **"What is Google's CGPA cut-off this year?"** | "Google isn't in the data. Instead of guessing, it says it has no verified information and suggests asking the placement cell. Not inventing placement facts was a hard rule for me." |
| 7 | 2:50–3:55 | Press the sound-wave button to go back to voice. Say: **"I want to raise a support ticket. The placement registration page shows an error when I submit."** When asked: **"My name is Test Student, my email is test dot student at example dot com."** When she reads the summary back and asks, say: **"Yes, create it."** | "Now an action, by voice. Emails are often misheard, so she reads the details back. Then she asks for confirmation. That check is in the code, not only the prompt, and it's the same for voice and text: no clear yes, no ticket." |
| 8 | 3:55–4:20 | Point at the **Ticket created** card in the transcript. Press **Text chat**, click **Copy**, open **Check a ticket**, paste the ID and look it up | "The ticket card comes straight from the database record, not from the AI's text. I can look it up directly: status open, email masked, and no name shown." |
| 9 | 4:20–4:45 | Face camera | "Two limitations: the voice is turn-based on the browser's speech engines, not real-time streaming, and the code checks ticket IDs but not every sentence about placements, which is why Sources is there. With one more week, I'd add real data with an admin page and a staff dashboard. Thanks for watching." |

## If something goes wrong while recording

| Problem | What to do |
|---|---|
| "The AI service is busy for a moment. Mira will answer in about 20 s…" | Nothing to do: the free plan limits tokens per minute, so the server waits as long as Groq asks and then answers. You may trim the wait when editing. Speaking a little slower between questions makes it rarer. |
| "Please try again in about N minutes" | The day's free quota (100 requests) is used up. Record on another day, or after the time it gives. |
| The microphone misheard | Say it again, or press **Text chat** and type it. For a ticket, Mira reads the details back, so correct them before saying yes. This shows the safety net, so it can stay in the video. |
| Mira interrupts herself | Echo from the speakers: use the headset, or turn off **Interrupt Mira by speaking** in Settings (tapping still works). |
| Mira pauses ("tap the circle when you want to talk") | Nothing was heard twice. Tap the circle and continue. |
| No Hindi voice | The app shows a note and the text stays. Say so briefly and move on. |
| The model gives a wrong or odd answer | Keep it. Explain that the Sources list shows the real records, and mention it as a limitation. |
| Running long | Interrupt answers sooner, and skip opening Sources in step 5. |
