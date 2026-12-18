# Demo video script (under 5 minutes)

Planned length: **4 minutes 45 seconds**. Times are targets; the spoken lines are suggestions to say
in your own words.

## Before recording

- [ ] `.env` has `LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-120b` and your key. Restart the
      server and check that the status pill shows **Online · AI: groq**.
- [ ] **Quota.** The demo uses about 15–20 model requests, and the free plan allows about 100 a day
      per model. Rehearse once, then record. Don't run the live test suite on the same day.
- [ ] Use Chrome or Edge at **http://localhost:8000**. Allow the microphone. Turn on **Voice
      replies**, set Reply speed to Normal, and click **Clear chat**.
- [ ] Check that a Hindi or Hinglish answer is read aloud. If the browser has no Hindi voice, the
      app shows a note. That is fine to show, but know it in advance.
- [ ] Use demo details only: **Test Student**, **test.student@example.com**. Never use a real
      student's name or email.
- [ ] Close other tabs and turn off notifications. Use a headset to stop the spoken answer echoing
      into the microphone.
- [ ] **Time the spoken answers.** A full placement answer can take 30 seconds or more to read out.
      Let the first answer play for a few seconds, then press **Stop** (or Esc) and carry on.
      Showing Stop is part of the demo.
- [ ] **Dates matter.** Records whose deadline has passed are hidden, so the list of internships
      depends on the day you record. Check the answers during the rehearsal.

**Using a real person:** if a classmate can join, let them do steps 4 and 7 (the Hinglish question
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
| 1 | 0:00–0:25 | Face camera or show the title | "At my college, placement information is spread across PDFs, notice boards and WhatsApp groups, and it's easy to miss a detail. A lot of students would also rather ask in Hindi or Hinglish. So I built CampusConnect, a voice helpdesk that answers placement questions and can raise a support ticket." |
| 2 | 0:25–0:45 | Show the page: status pill, example questions, side panel | "This is CampusConnect running locally, connected to a model on Groq. All the placement data here is demo data. The companies are fictional, and the app labels them that way." |
| 3 | 0:45–1:25 | Click the mic and say: **"Show AI internships for the 2027 batch."** Point at the transcript in the box, then send. Point at "Searching placement records…" and let the answer be read aloud | "What I said goes into the box first, so I can check it before sending. While it works, it shows the real step it's on. The answer comes from the records it found, and it's read aloud." |
| 4 | 1:25–2:00 | Set the language selector to **Hinglish**, click the mic and say: **"Placement registration ke liye kaunse documents chahiye?"** Send | "Now in Hinglish. It answers in Hinglish, from the FAQ list, and points to the Training and Placement cell for the official list." |
| 5 | 2:00–2:35 | Ask (speak or type): **"What is the minimum CGPA and deadline for Demo Vision AI?"** Open the **Sources** block under the answer | "Here's a specific placement question. Under the answer, Sources shows the exact record it used: the Demo data badge, where it came from, and when it was last updated. The model has to answer from that, not from memory." |
| 6 | 2:35–3:00 | Ask: **"What is Google's CGPA cut-off this year?"** | "Google isn't in the data. Instead of guessing, it says it has no verified information and suggests asking the placement cell. Not inventing placement facts was a hard rule for me." |
| 7 | 3:00–4:00 | Click the mic: **"I want to raise a support ticket. The placement registration page shows an error when I submit."** When asked, say: **"My name is Test Student, my email is test.student@example.com."** Fix the email in the box if it was misheard, then send. When the summary and **Yes / No** card appear, say or click **Yes** | "Now an action. It collects my details, and emails are often misheard, which is why I can fix them before sending. Then it reads back a summary and asks for confirmation. That check is in the code, not only in the prompt: no clear yes, no ticket." |
| 8 | 4:00–4:20 | Point at the **Ticket created** card and click **Copy**. Open **Check a ticket**, paste the ID and look it up | "The ticket card comes straight from the database record, not from the AI's text. I can look it up directly: status open, email masked, and no name shown." |
| 9 | 4:20–4:45 | Face camera | "One limitation: the code checks ticket IDs, but not every sentence about placements, which is why the Sources list is there. And the data is demo data. With one more week, I'd add real data with an admin page and a staff dashboard to update tickets. Thanks for watching." |

## If something goes wrong while recording

| Problem | What to do |
|---|---|
| "Too many requests, please wait" | Wait 20–30 seconds and send again. The free plan limits requests per minute. |
| The microphone misheard | Correct the text in the box before sending. This shows the safety net, so it can stay in the video. |
| No Hindi voice | The app shows a note and the text stays. Say so briefly and move on. |
| The model gives a wrong or odd answer | Keep it. Explain that the Sources list shows the real records, and mention it as a limitation. |
| Running long | Type step 6 instead of speaking it, and skip opening Sources in step 5. |
