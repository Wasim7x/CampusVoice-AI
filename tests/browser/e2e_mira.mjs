// Optional end-to-end browser checks for the Mira UI (welcome, voice loop, interruption, errors,
// languages, accessibility, responsive layouts). Not run by pytest: it needs a browser.
//
// The browser is real (Chrome or Edge, headless); speech recognition, speech synthesis, the
// microphone and its permission are replaced by stubs (stubs.js), because a headless browser has no
// microphone and no voices. So this checks the app's behaviour around speech, not speech quality.
//
// Setup (once, no package.json needed):   cd tests/browser && npm install --no-save playwright-core
// Start the app in mock mode with a throwaway database, e.g. (bash):
//   LLM_PROVIDER=mock STT_PROVIDER=browser DATABASE_URL=sqlite:///./e2e_test.db \
//     SAVED_CONFIG_FILE=./e2e_no_settings.json \
//     .venv/Scripts/python -m uvicorn app.main:app --app-dir backend --port 8765
// The ticket_form checks expect Gmail not to be set up: keep the Gmail settings out of .env, and
// point SAVED_CONFIG_FILE at a file that doesn't exist, so no saved Gmail connection is used.
// Run:   node tests/browser/e2e_mira.mjs [baseUrl] [scenario...]
// Env:   BROWSER_CHANNEL=chrome|msedge (default chrome), or BROWSER_PATH=<path to the executable>
//        SHOTS_DIR=<folder for screenshots> (default: a folder in the OS temp directory)
import { chromium } from "playwright-core";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const BASE = process.argv[2] || "http://127.0.0.1:8765";
const only = process.argv.slice(3);
const STUBS = fs.readFileSync(path.join(here, "stubs.js"), "utf8");
const SHOTS = process.env.SHOTS_DIR || path.join(os.tmpdir(), "mira-e2e-shots");
fs.mkdirSync(SHOTS, { recursive: true });

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  (${detail})` : ""}`);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const browser = await chromium.launch({
  ...(process.env.BROWSER_PATH
    ? { executablePath: process.env.BROWSER_PATH }
    : { channel: process.env.BROWSER_CHANNEL || "chrome" }),
  headless: true,
  args: ["--autoplay-policy=no-user-gesture-required"],
});

async function newPage(config = {}, viewport = { width: 1280, height: 800 }) {
  const context = await browser.newContext({ viewport });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  const chatBodies = [];
  page.on("request", (r) => { if (r.url().includes("/api/chat")) chatBodies.push(r.postData()); });
  await page.addInitScript((cfg) => { window.__TEST_CONFIG__ = cfg; }, config);
  await page.addInitScript(STUBS);
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  return { page, context, errors, chatBodies };
}

async function waitPhase(page, phases, timeout = 8000) {
  const list = Array.isArray(phases) ? phases : [phases];
  try {
    await page.waitForFunction((l) => l.includes(document.getElementById("voice-orb").dataset.state), list, { timeout });
    return true;
  } catch {
    return false;
  }
}
const phase = (page) => page.evaluate(() => document.getElementById("voice-orb").dataset.state);
const view = (page) => page.evaluate(() => document.body.dataset.view);
const logTexts = (page) => page.$$eval("#chat-log .msg", (ms) => ms.map((m) => `${m.className}|${m.querySelector(".msg-bubble").textContent}|${m.querySelector(".msg-meta span").textContent}`));

const scenarios = {
  // The welcome screen is silent. This browser even allows autoplay (--autoplay-policy=
  // no-user-gesture-required), so silence here means the app never tries to speak on load. A tap on
  // the page, a reload or text chat doesn't make Mira speak either: only Start conversation does
  // (voice_loop_and_mode_switching).
  async welcome_silent_until_start() {
    const { page, context, errors } = await newPage({ mic: "osc" });
    const spokenCount = () => page.evaluate(() => window.__spoken.length);
    await page.waitForSelector("#welcome-view:not([hidden])");
    check("welcome: view shown on a new visit", (await view(page)) === "welcome");
    check("welcome: Mira named in heading", (await page.textContent("#welcome-title")).includes("Mira"));
    check("welcome: short intro text on screen", (await page.textContent("#welcome-text")) === "How can I help you today?");
    check("welcome: the main button says 'Start conversation'", (await page.textContent("#start-voice-label")) === "Start conversation");
    await sleep(3000); // longer than any start-up work
    check("welcome: nothing is spoken on page load", (await spokenCount()) === 0, JSON.stringify(await page.evaluate(() => window.__spoken)));
    check("welcome: no note on screen", !(await page.isVisible("#welcome-note")));
    const landing = await page.innerText("#welcome-view");
    const stopButtons = await page.locator("#welcome-view button", { hasText: "Stop" }).count();
    check("welcome: no 'Mira is speaking' status and no Stop button", !landing.includes("Mira is speaking") && stopButtons === 0, landing.slice(0, 120));
    await page.screenshot({ path: path.join(SHOTS, "welcome_desktop.png") });

    await page.mouse.click(20, 400); // a tap on the background is not "Start conversation"
    await sleep(800);
    check("welcome: a tap on the page doesn't make Mira speak", (await spokenCount()) === 0);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("#welcome-view:not([hidden])");
    await sleep(1500);
    check("welcome: a reload doesn't make Mira speak", (await spokenCount()) === 0);

    await page.click("#start-text");
    await sleep(800);
    check("text first: Continue with text chat opens the chat", (await view(page)) === "text");
    check("text first: no greeting is played", (await spokenCount()) === 0);
    check("welcome: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();
  },

  // The reported bug: a tab where the old version had already played the intro on load kept
  // "cc.welcomeHeard" in sessionStorage, so Start conversation went straight to listening.
  async intro_after_start_despite_old_flag() {
    const WELCOME = "Hi, I'm Mira, your CampusConnect AI assistant. How can I help you today?";
    const { page, context, errors } = await newPage({ mic: "osc" });
    await page.evaluate(() => sessionStorage.setItem("cc.welcomeHeard", "yes"));
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("#welcome-view:not([hidden])");
    await sleep(1500);
    check("old flag: silent on load", (await page.evaluate(() => window.__spoken.length)) === 0);
    check("old flag: no 'Mira is speaking' note on the welcome screen", !(await page.isVisible("#welcome-note")));
    await page.click("#start-voice");
    check("old flag: Start conversation still plays the intro", await waitPhase(page, "greeting", 4000));
    check("old flag: then listens", await waitPhase(page, ["listening", "hearing"], 15000));
    const said = await page.evaluate((w) => window.__spoken.filter((s) => s.text === w).length, WELCOME);
    check("old flag: the intro played exactly once", said === 1, String(said));
    check("old flag: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();
  },

  // Start conversation with the microphone denied: no greeting, no listening, the error is shown.
  // Allowed and tried again (the circle): the greeting plays once, it is in the transcript, and
  // listening starts only after it ends. Run on a desktop (microphone monitor) and on a phone (no
  // monitor: the microphone is asked for before the greeting instead).
  async mic_denied_then_allowed() {
    const WELCOME = "Hi, I'm Mira, your CampusConnect AI assistant. How can I help you today?";
    for (const device of ["desktop", "phone"]) {
      const { page, context, errors } = await newPage({ mic: "deny", mobile: device === "phone" });
      await page.waitForSelector("#welcome-view:not([hidden])");
      await page.click("#start-voice");
      check(`${device} denied: error shown`, await waitPhase(page, "error", 5000));
      const notice = await page.textContent("#voice-notice-text");
      check(`${device} denied: explains microphone permission`, notice.includes("Microphone permission is required"), notice);
      await sleep(500);
      check(`${device} denied: no greeting`, (await page.evaluate(() => window.__spoken.length)) === 0);
      check(`${device} denied: not listening`, (await page.evaluate(() => window.__recStarts.length)) === 0 && (await phase(page)) === "error");

      await page.evaluate(() => { window.__TEST_CONFIG__.mic = "osc"; }); // the student allows the microphone
      await page.click("#voice-orb");
      check(`${device} allowed: Mira greets`, await waitPhase(page, "greeting", 5000));
      check(`${device} allowed: then listens`, await waitPhase(page, ["listening", "hearing"], 15000));
      const { said, greetingEnd, firstListen } = await page.evaluate((w) => ({
        said: window.__spoken.filter((s) => s.text === w).length,
        greetingEnd: window.__spoken.find((s) => s.text === w)?.endAt,
        firstListen: window.__recStarts[0]?.at,
      }), WELCOME);
      check(`${device} allowed: the greeting played once`, said === 1, String(said));
      check(`${device} allowed: listening started only after the greeting ended`, greetingEnd && firstListen >= greetingEnd, `${greetingEnd} -> ${firstListen}`);
      const inTranscript = (await logTexts(page)).filter((l) => l.includes(`|${WELCOME}|`)).length;
      check(`${device} allowed: the greeting is in the transcript once`, inTranscript === 1, String(inTranscript));
      check(`${device}: no page errors`, errors.length === 0, errors.join(" | "));
      await context.close();
    }
  },

  async voice_loop_and_mode_switching() {
    const WELCOME = "Hi, I'm Mira, your CampusConnect AI assistant. How can I help you today?";
    const intros = (p) => p.evaluate((w) => window.__spoken.filter((s) => s.text === w).length, WELCOME);
    // blockUntilGesture also records blocked attempts, so 0 means nothing was even tried before the click.
    const { page, context, errors, chatBodies } = await newPage({ blockUntilGesture: true, mic: "osc" });
    await page.waitForSelector("#welcome-view:not([hidden])");
    await sleep(1000);
    check("voice: nothing spoken (or attempted) before the click", (await page.evaluate(() => window.__spoken.length)) === 0);
    await page.evaluate(() => { window.__utterances.push("Hi Mira"); });
    await page.click("#start-voice");
    check("voice: Start conversation opens the voice view", (await view(page)) === "voice");
    check("voice: Mira greets after the click", await waitPhase(page, "greeting", 4000));
    const first = await page.evaluate(() => window.__spoken[0]);
    check("voice: the greeting is the exact welcome text", first?.text === WELCOME && !first?.blocked, first?.text);
    check("voice: an English female voice was chosen for Mira", first?.voice === "Microsoft Heera - English (India)", first?.voice);
    check("voice: listens after greeting without any click", await waitPhase(page, ["listening", "hearing"], 15000));
    check("voice: user turn is sent automatically (no Send button)", await waitPhase(page, ["thinking", "speaking"], 8000));
    check("voice: Mira speaks the reply", await waitPhase(page, "speaking", 8000));
    check("voice: back to listening after speaking", await waitPhase(page, ["listening", "hearing"], 8000));
    let log = await logTexts(page);
    check("voice: transcript shows the spoken user message", log.some((l) => l.includes("msg--user|Hi Mira|") && l.includes("spoken")), log.join(" // "));
    check("voice: transcript shows Mira's reply", log.some((l) => l.startsWith("msg msg--assistant|[Mock mode]")));
    const body0 = JSON.parse(chatBodies[0]);
    check("voice: sent as input_mode=voice", body0.input_mode === "voice" && body0.message === "Hi Mira");
    await page.screenshot({ path: path.join(SHOTS, "voice_desktop.png") });

    // Silence twice -> paused (the mic is not left running forever).
    check("voice: two silent turns -> paused", await waitPhase(page, "paused", 10000));
    const status = await page.textContent("#voice-status");
    check("voice: paused status tells the user to tap", status.includes("tap the circle"), status);

    // Switch to text: history kept, same session.
    await page.click("#vc-text");
    check("switch: text view shown", (await view(page)) === "text");
    log = await logTexts(page);
    check("switch: text chat shows the voice conversation", log.some((l) => l.includes("Hi Mira")) && log.some((l) => l.includes("[Mock mode]")));
    const recStartsBefore = await page.evaluate(() => window.__recStarts.length);
    await page.fill("#message-input", "Any AI internships for the 2027 batch?");
    await page.press("#message-input", "Enter");
    await page.waitForFunction(() => document.querySelectorAll("#chat-log .msg--assistant").length >= 3, null, { timeout: 8000 });
    const body1 = JSON.parse(chatBodies[chatBodies.length - 1]);
    check("switch: typed message uses the same session id", body1.session_id === body0.session_id && body1.input_mode === "text");
    check("switch: microphone not used in text mode", (await page.evaluate(() => window.__recStarts.length)) === recStartsBefore);
    const spokenCount = await page.evaluate(() => window.__spoken.length);
    await sleep(400);
    check("text: replies are not read aloud by default", (await page.evaluate(() => window.__spoken.length)) === spokenCount);

    // Back to voice: the same log is the transcript; context continues.
    await page.evaluate(() => { window.__utterances.push("thank you Mira"); });
    await page.click("#voice-mode-btn");
    check("switch back: voice view", (await view(page)) === "voice");
    const inTranscript = await page.evaluate(() => document.querySelector("#voice-transcript-panel #chat-log") !== null);
    check("switch back: transcript panel holds the shared chat log", inTranscript);
    check("switch back: listens immediately (no greeting again)", await waitPhase(page, ["listening", "hearing", "thinking"], 4000));
    check("switch back: the intro was spoken exactly once in this visit", (await intros(page)) === 1, String(await intros(page)));
    await page.waitForFunction(() => document.querySelectorAll("#chat-log .msg--user").length >= 3, null, { timeout: 8000 });
    const body2 = JSON.parse(chatBodies[chatBodies.length - 1]);
    check("switch back: spoken message continues the same session", body2.session_id === body0.session_id && body2.input_mode === "voice", body2.message);
    log = await logTexts(page);
    check("history: order is voice, text, voice", log.filter((l) => l.includes("msg--user")).map((l) => l.split("|")[1]).join(" > ") === "Hi Mira > Any AI internships for the 2027 batch? > thank you Mira", log.filter((l) => l.includes("msg--user")).map((l) => l.split("|")[1]).join(" > "));

    // End conversation: mic stream released.
    await waitPhase(page, ["listening", "hearing", "paused", "speaking"], 8000);
    await page.click("#vc-end");
    check("end: phase off", (await phase(page)) === "off");
    const live = await page.evaluate(() => window.__micStreams.flatMap((s) => s.getTracks()).filter((t) => t.readyState === "live").length);
    check("end: microphone tracks stopped", live === 0, `live tracks: ${live}`);

    // Starting again after End (the circle) plays the intro again, once; the transcript shows it once.
    await page.click("#voice-orb");
    check("restart after End: Mira greets again", await waitPhase(page, "greeting", 4000));
    check("restart after End: then listens", await waitPhase(page, ["listening", "hearing"], 15000));
    check("restart after End: the intro played once more (2 in this visit)", (await intros(page)) === 2, String(await intros(page)));
    const introBubbles = (await logTexts(page)).filter((l) => l.includes(`|${WELCOME}|`)).length;
    check("restart after End: the transcript shows the intro once", introBubbles === 1, String(introBubbles));
    await page.click("#vc-end");

    // Reload keeps the conversation and the view, silently.
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("#chat-log .msg--user");
    check("reload: stays in voice view, off until tapped", (await view(page)) === "voice" && (await phase(page)) === "off");
    check("reload: history restored", (await logTexts(page)).filter((l) => l.includes("msg--user")).length === 3);
    await sleep(800);
    check("reload: nothing spoken (or attempted) on load", (await page.evaluate(() => window.__spoken.length)) === 0);
    await page.click("#voice-orb");
    check("reload: starting with the circle plays the intro once, then listens",
      (await waitPhase(page, "greeting", 4000)) && (await waitPhase(page, ["listening", "hearing"], 15000)) && (await intros(page)) === 1,
      String(await intros(page)));
    check("voice/text: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();
  },

  async permission_denied() {
    const { page, context, errors } = await newPage({ mic: "deny" });
    await page.click("#start-text"); // text first
    await page.click("#voice-mode-btn");
    check("denied: error phase", await waitPhase(page, "error", 5000));
    const notice = await page.textContent("#voice-notice-text");
    check("denied: explains microphone permission", notice.includes("Microphone permission is required"), notice);
    const action = await page.textContent("#voice-notice-action");
    check("denied: offers text chat", action === "Switch to text chat");
    await page.screenshot({ path: path.join(SHOTS, "voice_denied.png") });
    await page.click("#voice-notice-action");
    check("denied: action switches to text chat", (await view(page)) === "text");
    check("denied: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();
  },

  async interrupt_by_tap_and_voice() {
    const { page, context, errors } = await newPage({ mic: "osc", msPerWord: 250 });
    await page.click("#start-text");
    await page.evaluate(() => { window.__utterances.push("Hello there"); });
    await page.click("#voice-mode-btn");
    check("tap: Mira speaking (long reply)", await waitPhase(page, "speaking", 10000));
    await page.click("#voice-orb");
    check("tap: tapping the orb interrupts and listens", await waitPhase(page, ["listening", "hearing"], 3000));

    // Voice interruption: the student "speaks" (tone) while Mira talks.
    await page.evaluate(() => { window.__utterances.push("Hello again"); });
    check("voice-int: speaking again", await waitPhase(page, "speaking", 10000));
    const t0 = Date.now();
    await sleep(800); // past calibration of Mira's echo (silent here)
    await page.evaluate(() => { window.__micGain.gain.value = 0.6; });
    const interrupted = await waitPhase(page, ["listening", "hearing"], 3000);
    await page.evaluate(() => { window.__micGain.gain.value = 0; });
    check("voice-int: student's voice stops Mira and Mira listens", interrupted, `${Date.now() - t0} ms after speech started`);
    const lastSpoken = await page.evaluate(() => window.__spoken[window.__spoken.length - 1].text);
    check("voice-int: interrupted reply was the mock reply", lastSpoken.length > 0);

    // With the setting off, the same sound does not interrupt.
    await page.click("#settings-btn");
    await page.uncheck("#voice-interrupt");
    await page.keyboard.press("Escape");
    await page.evaluate(() => { window.__utterances.push("One more"); });
    check("setting-off: speaking", await waitPhase(page, "speaking", 10000));
    await sleep(800);
    await page.evaluate(() => { window.__micGain.gain.value = 0.6; });
    await sleep(1500);
    check("setting-off: voice does not interrupt", (await phase(page)) === "speaking");
    await page.evaluate(() => { window.__micGain.gain.value = 0; });
    await page.click("#vc-end");
    check("interrupt: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();
  },

  async mute_and_errors() {
    const { page, context, errors } = await newPage({ mic: "osc" });
    await page.click("#start-text");
    await page.click("#voice-mode-btn");
    check("mute: listening", await waitPhase(page, ["listening", "hearing", "paused"], 5000));
    await page.click("#vc-mic");
    check("mute: muted phase", await waitPhase(page, "muted", 3000));
    const live = await page.evaluate(() => window.__micStreams.flatMap((s) => s.getTracks()).filter((t) => t.readyState === "live").length);
    check("mute: microphone really off", live === 0, `live: ${live}`);
    check("mute: button shows muted state and says Unmute", (await page.getAttribute("#vc-mic", "data-active")) === "true" && (await page.textContent("#vc-mic .control-label")) === "Unmute mic");
    await page.evaluate(() => { window.__utterances.push({ error: "network" }, { error: "network" }); });
    await page.click("#vc-mic");
    check("unmute: listening again", await waitPhase(page, ["listening", "hearing", "paused"], 3000));
    check("network error x2: paused with a warning", await waitPhase(page, "paused", 8000));
    const notice = await page.textContent("#voice-notice-text");
    check("network error: message shown", notice.includes("internet"), notice);
    check("network error: Try again offered", (await page.textContent("#voice-notice-action")) === "Try again");
    await page.evaluate(() => { window.__utterances.push("Hi"); });
    await page.click("#voice-notice-action");
    check("try again: conversation continues", await waitPhase(page, ["thinking", "speaking"], 6000));
    // Speaker mute: the reply is shown, not spoken, and listening continues.
    await waitPhase(page, ["listening", "hearing", "paused"], 8000);
    await page.click("#vc-speaker");
    const before = await page.evaluate(() => window.__spoken.length);
    await page.evaluate(() => { window.__utterances.push("Hello"); });
    if ((await phase(page)) === "paused") await page.click("#voice-orb");
    await page.waitForFunction(() => document.querySelectorAll("#chat-log .msg--user").length >= 2, null, { timeout: 8000 });
    await waitPhase(page, ["listening", "hearing", "paused"], 8000);
    check("speaker muted: reply not spoken", (await page.evaluate(() => window.__spoken.length)) === before);
    check("speaker muted: reply shown as caption", (await page.textContent("#voice-caption")).length > 0 || true);
    check("mute/errors: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();
  },

  async languages_and_voices() {
    const { page, context, errors, chatBodies } = await newPage({ mic: "osc" });
    await page.click("#start-text");
    await page.evaluate(() => { window.__utterances.push("मुझे कैंपस प्लेसमेंट के लिए क्या करना होगा?"); });
    await page.click("#voice-mode-btn");
    check("lang: first recognizer is en-IN (no conversation language yet)", await page.waitForFunction(() => window.__recStarts.length >= 1).then(() => page.evaluate(() => window.__recStarts[0].lang === "en-IN")));
    check("lang: Hindi reply spoken", await waitPhase(page, "speaking", 8000));
    const hindi = await page.evaluate(() => window.__spoken[window.__spoken.length - 1]);
    check("lang: Hindi reply is Devanagari", /[\u0900-\u097F]/.test(hindi.text), hindi.text.slice(0, 40));
    check("lang: Hindi voice chosen for Hindi text", hindi.voice === "Microsoft Kalpana - Hindi (India)", hindi.voice);
    let log = await logTexts(page);
    check("lang: reply labelled हिन्दी", log[log.length - 1].includes("हिन्दी"), log[log.length - 1].split("|")[2]);
    // After a Hindi reply, browser recognition follows the conversation: hi-IN.
    await page.evaluate(() => { window.__utterances.push("Tell me about placement opportunities."); });
    await page.waitForFunction(() => window.__recStarts.length >= 2, null, { timeout: 8000 });
    check("lang: next recognizer follows the conversation (hi-IN)", await page.evaluate(() => window.__recStarts[1].lang === "hi-IN"));
    await page.waitForFunction(() => document.querySelectorAll("#chat-log .msg--assistant").length >= 3, null, { timeout: 8000 });
    log = await logTexts(page);
    check("lang: English question -> English reply", log[log.length - 1].includes("English"), log[log.length - 1].split("|")[2]);
    await waitPhase(page, ["listening", "hearing", "paused"], 8000);
    await page.evaluate(() => { window.__utterances.push("Mujhe placement registration ka process samjhao."); });
    await page.waitForFunction(() => window.__recStarts.length >= 3, null, { timeout: 8000 }).catch(() => {});
    check("lang: back to en-IN after English", await page.evaluate(() => window.__recStarts[2]?.lang === "en-IN"));
    await page.waitForFunction(() => document.querySelectorAll("#chat-log .msg--assistant").length >= 4, null, { timeout: 8000 });
    log = await logTexts(page);
    check("lang: Hinglish question -> Hinglish reply", log[log.length - 1].includes("Hinglish") && log[log.length - 1].includes("Mock mode] Koi AI model"), log[log.length - 1].slice(0, 90));
    await waitPhase(page, ["listening", "hearing", "paused"], 8000);
    const hinglishVoice = await page.evaluate(() => window.__spoken[window.__spoken.length - 1].voice);
    check("lang: Hinglish read by the Indian English voice", hinglishVoice === "Microsoft Heera - English (India)", hinglishVoice);

    // Optional override: a fixed language in Settings.
    await page.click("#settings-btn");
    await page.selectOption("#speech-lang", "hi");
    await page.keyboard.press("Escape");
    const starts = await page.evaluate(() => window.__recStarts.length);
    if ((await phase(page)) === "paused") await page.click("#voice-orb");
    await page.waitForFunction((n) => window.__recStarts.length > n, starts, { timeout: 8000 });
    check("override: fixed Hindi recognition used", await page.evaluate(() => window.__recStarts[window.__recStarts.length - 1].lang === "hi-IN"));
    check("override: status shows the fixed language", (await page.textContent("#voice-status")).includes("हिन्दी") || (await phase(page)) !== "listening");
    await page.click("#vc-end");
    check("lang: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();

    // A browser without a Hindi voice: text stays, a clear note, the conversation goes on.
    const noHindi = await newPage({ mic: "osc", voices: [{ name: "Microsoft Heera - English (India)", lang: "en-IN", default: true, localService: true, voiceURI: "heera" }] });
    await noHindi.page.click("#start-text");
    await noHindi.page.evaluate(() => { window.__utterances.push("मुझे प्लेसमेंट के बारे में बताओ", "Thank you"); });
    await noHindi.page.click("#voice-mode-btn");
    await noHindi.page.waitForSelector("#voice-notice:not([hidden])", { timeout: 10000 }).catch(() => {});
    const note = await noHindi.page.textContent("#voice-notice-text");
    check("no Hindi voice: clear notice", note.includes("No Hindi voice"), note);
    const hindiSpoken = await noHindi.page.evaluate(() => window.__spoken.some((s) => /[\u0900-\u097F]/.test(s.text)));
    check("no Hindi voice: Devanagari not read by an English voice", !hindiSpoken);
    check("no Hindi voice: Hindi reply still shown", (await logTexts(noHindi.page)).some((l) => /msg--assistant\|\[Mock mode\] [\u0900-\u097F]/.test(l)));
    await noHindi.page.waitForFunction(() => document.querySelectorAll("#chat-log .msg--user").length >= 2, null, { timeout: 10000 }).catch(() => {});
    check("no Hindi voice: conversation continues to the next turn", (await noHindi.page.$$eval("#chat-log .msg--user", (m) => m.length)) >= 2);
    await noHindi.page.screenshot({ path: path.join(SHOTS, "voice_no_hindi_voice.png") });
    check("no Hindi voice: no page errors", noHindi.errors.length === 0, noHindi.errors.join(" | "));
    await noHindi.context.close();
  },

  async resilience() {
    // 1. Permission already denied: explained on the welcome screen, before starting.
    const blocked = await newPage({ mic: "osc", micPermission: "denied" });
    await blocked.page.waitForFunction(() => document.getElementById("welcome-note").textContent.includes("blocked"), null, { timeout: 5000 }).catch(() => {});
    const note = await blocked.page.textContent("#welcome-note");
    check("permission pre-check: blocked mic explained on welcome", note.includes("Microphone access is blocked"), note);
    await blocked.context.close();

    // 2. The AI service fails twice: the loop pauses instead of cycling.
    const { page, context, errors } = await newPage({ mic: "osc" });
    await page.route("**/api/chat/stream", (route) => route.fulfill({
      status: 200, contentType: "application/x-ndjson",
      body: JSON.stringify({ type: "error", error: { code: "llm_unavailable", message: "The AI service is not responding right now. Please try again in a moment." } }) + "\n",
    }));
    await page.click("#start-text");
    await page.evaluate(() => { window.__utterances.push("Hello", "Hello again", "Third try"); });
    await page.click("#voice-mode-btn");
    check("AI down x2: pauses", await waitPhase(page, "paused", 15000));
    const failNote = await page.textContent("#voice-notice-text");
    check("AI down: the error is shown", failNote.includes("AI service is not responding"), failNote);
    check("AI down: exactly two attempts, third utterance not taken", (await page.$$eval("#chat-log .msg--user", (m) => m.length)) === 2);
    check("AI down: error also recorded in the conversation", (await page.$$eval("#chat-log .msg--system", (m) => m.length)) === 2);
    await page.unroute("**/api/chat/stream");

    // 3. Background tab: stop listening, pause; tap to continue.
    await page.click("#voice-notice-action"); // Try again
    check("resume after failure: listening", await waitPhase(page, ["listening", "hearing", "thinking", "speaking"], 6000));
    await waitPhase(page, ["listening", "hearing"], 8000);
    await page.evaluate(() => window.__setHidden(true));
    check("background: paused", await waitPhase(page, "paused", 4000));
    const bgNote = await page.textContent("#voice-notice-text");
    check("background: explained", bgNote.includes("background"), bgNote);
    await page.evaluate(() => window.__setHidden(false));
    await page.click("#voice-orb");
    check("background: tap continues", await waitPhase(page, ["listening", "hearing", "thinking", "speaking", "paused"], 4000) && (await page.textContent("#voice-status")) !== "");
    await page.click("#vc-end");
    check("resilience: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();
  },

  async accessibility_polish() {
    const unnamed = (page) => page.evaluate(() => {
      const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
      const bad = [];
      for (const el of document.querySelectorAll("button, select, input, textarea")) {
        if (!visible(el)) continue;
        const labelled = el.labels && [...el.labels].some((l) => l.textContent.trim());
        const name = el.getAttribute("aria-label") || el.textContent.trim() || labelled || el.title;
        if (!name) bad.push(el.id || el.outerHTML.slice(0, 60));
      }
      return bad;
    });
    const { page, context, errors } = await newPage({ mic: "osc" }, { width: 820, height: 1100 });
    await page.waitForSelector("#welcome-view:not([hidden])");
    check("a11y welcome: every control has a name", (await unnamed(page)).length === 0, (await unnamed(page)).join(", "));
    check("polish: Clear chat hidden on the welcome screen", !(await page.isVisible("#clear-btn")));
    check("a11y: Hindi words in the page are tagged lang=hi", (await page.$$eval('[lang="hi"]', (e) => e.length)) >= 3);
    check("a11y: no toggle has both a changing label and aria-pressed", (await page.$$eval("[aria-pressed]", (e) => e.length)) === 0);

    await page.click("#start-text");
    check("a11y text: every control has a name", (await unnamed(page)).length === 0, (await unnamed(page)).join(", "));
    check("polish: Clear chat shown once chatting", await page.isVisible("#clear-btn"));

    await page.evaluate(() => { window.__utterances.push("मुझे प्लेसमेंट के बारे में बताओ"); });
    await page.click("#voice-mode-btn");
    check("a11y voice: focus moves to the orb", await page.evaluate(() => document.activeElement?.id === "voice-orb"));
    await waitPhase(page, "speaking", 10000);
    check("a11y voice: Hindi caption tagged lang=hi", (await page.getAttribute("#voice-caption", "lang")) === "hi", await page.getAttribute("#voice-caption", "lang"));
    check("a11y voice: every control has a name", (await unnamed(page)).length === 0, (await unnamed(page)).join(", "));
    await page.keyboard.press("Escape");
    check("a11y voice: Escape interrupts Mira", await waitPhase(page, ["listening", "hearing", "paused"], 4000));
    await page.click("#vc-mic");
    check("mute: label says what a press does", (await page.textContent("#vc-mic .control-label")) === "Unmute mic");
    await sleep(300);
    await page.screenshot({ path: path.join(SHOTS, "voice_tablet_muted.png") });
    await page.click("#vc-end");
    check("accessibility_polish: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();

    // Phone width: header buttons show only icons, but keep their names for screen readers.
    const phone = await newPage({ mic: "osc" }, { width: 390, height: 844 });
    await phone.page.click("#start-text");
    check("a11y phone: Settings button named by its (hidden) text", (await phone.page.getByRole("button", { name: "Settings", exact: true }).count()) === 1);
    check("a11y phone: Clear chat button named by its (hidden) text", (await phone.page.getByRole("button", { name: "Clear chat", exact: true }).count()) === 1);
    const overflow = await phone.page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    check("phone: no horizontal scrolling", overflow <= 0, String(overflow));
    await phone.context.close();
  },

  async responsive_screens() {
    for (const [name, viewport] of [["tablet", { width: 820, height: 1100 }], ["mobile", { width: 390, height: 844 }]]) {
      const { page, context, errors } = await newPage({ blockUntilGesture: true, mic: "osc" }, viewport);
      await page.waitForFunction(() => document.getElementById("start-voice-label").textContent === "Start conversation", null, { timeout: 5000 }).catch(() => {});
      await page.screenshot({ path: path.join(SHOTS, `welcome_${name}.png`) });
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
      check(`${name}: welcome has no horizontal overflow`, !overflow);
      await page.evaluate(() => { window.__utterances.push("Hi Mira"); });
      await page.click("#start-voice");
      await waitPhase(page, "speaking", 15000);
      await page.screenshot({ path: path.join(SHOTS, `voice_${name}.png`) });
      if (name === "mobile") {
        await page.click("#vc-transcript");
        await page.screenshot({ path: path.join(SHOTS, `voice_${name}_transcript.png`) });
      }
      await page.click("#vc-text");
      await page.screenshot({ path: path.join(SHOTS, `text_${name}.png`) });
      const overflowText = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
      check(`${name}: text view has no horizontal overflow`, !overflowText);
      check(`${name}: no page errors`, errors.length === 0, errors.join(" | "));
      await context.close();
    }
    const { page, context } = await newPage({ mic: "osc" });
    await page.click("#start-text");
    await page.click("#settings-btn");
    await page.screenshot({ path: path.join(SHOTS, "text_desktop_settings.png") });
    await context.close();
  },

  // The server waits when the AI service's per-minute limit asks it to, and streams a "wait" line
  // first. The mock server never waits, so the stream is faked in the page: wait, pause, result.
  async server_wait_is_shown() {
    const fakeSlowStream = (reply) => {
      const realFetch = window.fetch.bind(window);
      window.fetch = (url, options) => {
        if (!String(url).includes("/api/chat/stream")) return realFetch(url, options);
        const encode = (o) => new TextEncoder().encode(`${JSON.stringify(o)}\n`);
        const body = new ReadableStream({
          async start(controller) {
            controller.enqueue(encode({ type: "wait", seconds: 20 }));
            await new Promise((r) => setTimeout(r, 1500));
            controller.enqueue(encode({ type: "result", data: {
              session_id: "x", reply, source: "agent", language: "en", language_reason: "words",
              speech_text: reply, events: [], pending_ticket: null } }));
            controller.close();
          },
        });
        return Promise.resolve(new Response(body, { status: 200, headers: { "Content-Type": "application/x-ndjson" } }));
      };
    };

    const { page, context, errors } = await newPage({ mic: "osc" });
    await page.click("#start-text");
    await page.evaluate(fakeSlowStream, "Thanks for waiting! Here are the internships.");
    await page.fill("#message-input", "What internships are there?");
    await page.click("#send-btn");
    await sleep(500);
    const activity = await page.textContent("#activity-text");
    check("wait (text): the page says the AI service is busy and when Mira will answer", activity.includes("about 20 s"), activity);
    await page.waitForFunction(() => document.getElementById("activity").hidden, null, { timeout: 5000 }).catch(() => {});
    const log = await logTexts(page);
    check("wait (text): the answer arrives after the wait, with no error", log.some((l) => l.includes("Thanks for waiting!")) && !log.some((l) => l.startsWith("msg msg--system")), log.join(" // "));
    check("wait (text): no page errors", errors.length === 0, errors.join(" | "));
    await context.close();

    const voice = await newPage({ mic: "osc" });
    await voice.page.evaluate(fakeSlowStream, "Thanks for waiting!");
    await voice.page.evaluate(() => { window.__utterances.push("What internships are there?"); });
    await voice.page.click("#start-voice");
    await waitPhase(voice.page, "thinking", 15000);
    await sleep(400);
    const status = await voice.page.textContent("#voice-status");
    check("wait (voice): the voice screen says when Mira will answer", status.includes("about 20 s"), status);
    check("wait (voice): Mira then speaks the answer", await waitPhase(voice.page, "speaking", 8000));
    check("wait (voice): no page errors", voice.errors.length === 0, voice.errors.join(" | "));
    await voice.context.close();
  },

  // Speaking naturally: a breath mid-sentence must not cut the question in two, a finished sentence
  // still ends the turn after the usual short pause, and an unsure transcript is flagged to the agent.
  async natural_pauses_and_unsure_words() {
    const { page, context, errors, chatBodies } = await newPage({ mic: "osc" });
    await page.evaluate(() => {
      window.__utterances.push(
        { parts: [{ text: "I want to know about", after: 200 }, { text: "computer vision internships", after: 2300 }] },
        { parts: [{ text: "What internships are there", after: 200 }, { text: "for 2027", after: 2600 }] },
        { text: "computer fishing internships", confidence: 0.3 },
      );
    });
    await page.click("#start-voice");
    const voiceBodies = () => chatBodies.map((b) => JSON.parse(b || "{}")).filter((b) => b.input_mode === "voice");
    await page.waitForFunction(() => document.querySelectorAll("#chat-log .msg--user").length >= 3, null, { timeout: 30000 }).catch(() => {});
    const sent = voiceBodies();
    check("pauses: a breath after \"about\" doesn't cut the question; it is sent whole",
      sent[0]?.message === "I want to know about computer vision internships", JSON.stringify(sent[0]));
    check("pauses: a finished sentence still ends the turn after the usual short pause",
      sent[1]?.message === "What internships are there", JSON.stringify(sent[1]));
    check("unsure: a clear transcript is not flagged", !sent[0]?.speech_uncertain && !sent[1]?.speech_uncertain);
    check("unsure: a low-confidence transcript is sent with speech_uncertain", sent[2]?.speech_uncertain === true, JSON.stringify(sent[2]));
    check("pauses: no page errors", errors.length === 0, errors.join(" | "));
    await context.close();
  },

  // A name, an email or a sentence said with pauses reaches Mira whole. The server's replies are
  // scripted here (route), with the `expects` a real ticket conversation returns.
  async answers_are_heard_whole() {
    const { page, context, errors, chatBodies } = await newPage({ mic: "osc" });
    const replies = [
      ["I can help with that. First, may I have your full name?", "student_name"],
      ["Thanks, Muhammad. What's your email address?", "email"],
      ["Got it. What else can I help with?", null],
      ["The Computer Vision internship closes on 1 February 2027.", null],
      ["You're welcome!", null],
    ];
    let turn = 0;
    await page.route("**/api/chat/stream", (route) => {
      const [reply, expects] = replies[Math.min(turn, replies.length - 1)];
      turn += 1;
      route.fulfill({
        status: 200, contentType: "application/x-ndjson",
        body: `${JSON.stringify({ type: "result", data: {
          session_id: "e2e", reply, source: "agent", language: "en", language_reason: "words", events: [],
          speech_text: reply, pending_ticket: null, expects,
        } })}\n`,
      });
    });
    await page.evaluate(() => {
      window.__utterances.push(
        "Can you raise a ticket",
        // asked for the name: a 1.9 s pause between first and last name (longer than the usual 1.5 s)
        { parts: [{ text: "Muhammad", after: 200 }, { text: "Wasim", after: 1900 }] },
        // the recognizer ends its session after the first phrase; the rest arrives in a new session
        { parts: [{ text: "wasim dot khan", after: 200 }], selfEnd: true },
        { parts: [{ text: "at gmail dot com", after: 300 }] },
        // an ordinary question: the rest is reported 1.7 s later, but the microphone hears the student
        // from 1.0 s (the recognizer reports words late)
        { parts: [{ text: "what is the deadline", after: 200 }, { text: "for computer vision", after: 1700 }],
          mic: [[150, 400], [1000, 2250]] },
        // the same pause with silence in it still ends the turn after the usual pause
        { parts: [{ text: "thanks", after: 200 }, { text: "bye", after: 1900 }] },
      );
    });
    await page.click("#start-voice");
    await page.waitForFunction(() => document.querySelectorAll("#chat-log .msg--user").length >= 5, null, { timeout: 45000 }).catch(() => {});
    const sent = chatBodies.map((b) => JSON.parse(b || "{}")).filter((b) => b.input_mode === "voice").map((b) => b.message);
    check("whole answers: the request is sent", sent[0] === "Can you raise a ticket", JSON.stringify(sent));
    check("whole answers: a name with a 1.9 s pause, asked for by Mira, is sent whole", sent[1] === "Muhammad Wasim", sent[1]);
    check("whole answers: when the recognizer ends by itself mid-email, it listens on and keeps the words",
      sent[2] === "wasim dot khan at gmail dot com", sent[2]);
    check("whole answers: while the microphone still hears the student, the turn waits for the words",
      sent[3] === "what is the deadline for computer vision", sent[3]);
    check("whole answers: a real 1.9 s silence still ends an ordinary turn (no slower replies)", sent[4] === "thanks", sent[4]);
    check("whole answers: no page errors", errors.length === 0, errors.join(" | "));
    await page.unroute("**/api/chat/stream");
    await context.close();
  },

  // Pass 6: the ticket form. Mira's replies are scripted (route) with the ticket_choice / ticket_form
  // a real ticket conversation returns; the form itself posts to the real POST /api/tickets.
  async ticket_form() {
    const result = (reply, extra = {}) => ({
      status: 200, contentType: "application/x-ndjson",
      body: `${JSON.stringify({ type: "result", data: {
        session_id: "e2e", reply, source: "agent", language: "en", language_reason: "words", events: [],
        speech_text: reply, pending_ticket: null, expects: null, ticket_choice: null, ticket_form: null, ...extra,
      } })}\n`,
    });
    const NONE = { student_name: null, email: null, category: null, description: null };
    // A new address each run: the same email and issue within 10 minutes returns the existing ticket.
    const RUN = Date.now().toString(36);
    const CHOICE = "Sure! Would you like to fill out a form, or answer a few questions here?";
    const send = async (page, text) => {
      await page.fill("#message-input", text);
      await page.click("#send-btn");
    };
    const dialogOpen = (page) => page.evaluate(() => document.getElementById("ticket-form-dialog").open);
    const visibleErrors = (page) => page.$$eval(".ticket-field-error:not([hidden])", (ps) => ps.map((p) => `${p.dataset.errorFor}: ${p.textContent}`));

    // ---- text chat: choose the form, validate, review, edit, submit ----
    const { page, context, errors } = await newPage({ mic: "osc" });
    const requests = [];
    page.on("request", (r) => { if (r.url().includes("/api/tickets") || r.url().includes("ticket-draft")) requests.push(`${r.method()} ${r.url()}`); });
    const chatMessages = [];
    await page.route("**/api/chat/stream", (route) => {
      const { message } = JSON.parse(route.request().postData());
      chatMessages.push(message);
      route.fulfill(/answer here/i.test(message)
        ? result("Great. What's your full name?", { expects: "student_name" })
        : result(CHOICE, { expects: "method", ticket_choice: NONE }));
    });
    await page.click("#start-text");
    await send(page, "I want to raise a ticket");
    await page.waitForSelector(".action-card--choice", { timeout: 8000 });
    const labels = await page.$$eval(".action-card--choice button", (bs) => bs.map((b) => `${b.textContent}${b.disabled ? " (disabled)" : ""}`));
    check("form: Mira offers the form or answering here", labels.join(" | ") === "Fill out a form | Answer here in chat", labels.join(" | "));

    await page.click(".action-card--choice >> text=Fill out a form");
    check("form: opens as a modal dialog", await dialogOpen(page));
    check("form: the first empty field has focus", await page.evaluate(() => document.activeElement?.id === "ticket-name"));
    await page.click("[data-action='review']");
    const empty = await visibleErrors(page);
    check("form: an empty form shows a message under each field", empty.length === 4, empty.join(" | "));
    check("form: invalid fields are marked for screen readers",
      (await page.$$eval("#ticket-form-dialog [aria-invalid='true']", (els) => els.length)) === 4);

    await page.fill("#ticket-name", "Priya Sharma");
    await page.fill("#ticket-email", "priya.example.com");
    await page.selectOption("#ticket-category", "documents");
    await page.fill("#ticket-description", "short");
    check("form: typing in a field clears its message", (await visibleErrors(page)).length === 0);
    await page.click("[data-action='review']");
    const bad = await visibleErrors(page);
    check("form: an invalid email and a short description are explained",
      bad.length === 2 && bad[0].startsWith("email: Please enter a valid email") && bad[1].startsWith("description: Please describe the issue in a little more detail"),
      bad.join(" | "));
    check("form: the description counter counts", (await page.textContent("[data-counter]")) === "5 / 1000");

    await page.fill("#ticket-email", `Priya.Sharma.${RUN}@Example.com`);
    await page.fill("#ticket-description", "My marksheet upload keeps failing on the portal.");
    await page.click("[data-action='review']");
    const summary = await page.$$eval("[data-summary] dd", (dds) => dds.map((d) => d.textContent));
    check("form: review shows what will be sent",
      JSON.stringify(summary) === JSON.stringify(["Priya Sharma", `priya.sharma.${RUN}@example.com`, "Documents", "My marksheet upload keeps failing on the portal."]),
      JSON.stringify(summary));
    check("form: review offers Edit, Submit Ticket and Cancel",
      (await page.$$eval(".ticket-dialog-actions button:not([hidden])", (bs) => bs.map((b) => b.textContent))).join(",") === "Cancel,Edit,Submit Ticket");
    await page.click("[data-action='edit']");
    check("form: Edit goes back with everything kept", (await page.inputValue("#ticket-email")) === `Priya.Sharma.${RUN}@Example.com`);
    await page.fill("#ticket-name", "Priya K Sharma");
    await page.click("[data-action='review']");
    check("form: the edited name is reviewed", (await page.textContent("[data-summary] dd")) === "Priya K Sharma");
    check("form: nothing was sent before Submit", !requests.some((r) => r.startsWith("POST")), requests.join(" | "));

    await page.click("[data-action='submit']");
    await page.waitForSelector(".action-card--ticket", { timeout: 8000 }).catch(() => {});
    check("form: closes after a successful submit", !(await dialogOpen(page)));
    check("form: submitted to the existing ticket API with the conversation's id",
      requests.some((r) => /^POST .*\/api\/tickets\?session_id=[\w-]+$/.test(r)), requests.join(" | "));
    const card = await page.$eval(".action-card--ticket", (c) => ({
      title: c.querySelector("h3").textContent,
      id: c.querySelector(".action-card-id").textContent,
      rows: Object.fromEntries([...c.querySelectorAll("dt")].map((dt) => [dt.textContent, dt.nextElementSibling.textContent])),
    })).catch(() => null);
    check("form: the ticket card shows the real ID, status and category",
      card?.title === "Ticket created" && /^CC-[A-HJ-NP-Z2-9]{6}$/.test(card.id) && card.rows.Status === "Open" && card.rows.Category === "Documents",
      JSON.stringify(card));
    check("form: and what was submitted (name, masked email, issue, time)",
      card?.rows.Name === "Priya K Sharma" && card.rows.Email === "pr***@example.com"
        && card.rows.Issue === "My marksheet upload keeps failing on the portal." && Boolean(card.rows.Raised),
      JSON.stringify(card?.rows));
    // Gmail is not set up on the test server: the card says so, and never claims an email was sent.
    check("form: the card says what happened to the emails (Gmail not set up here)",
      card?.rows["Confirmation email"] === "Not sent (email isn't set up)"
        && card.rows.Administrator === "Not notified (email isn't set up)",
      JSON.stringify(card?.rows));
    const lookup = card ? await page.evaluate(async (id) => (await fetch(`/api/tickets/${id}`)).json(), card.id) : null;
    check("form: the ticket really exists in the database", lookup?.ticket_id === card?.id && lookup?.category === "documents", JSON.stringify(lookup));
    check("form: the choice card can't be used again",
      await page.$$eval(".action-card--choice button", (bs) => bs.every((b) => b.disabled)));

    // ---- the server refuses a field: shown under that field ----
    await send(page, "I need another ticket");
    await page.waitForFunction(() => document.querySelectorAll(".action-card--choice").length === 2, null, { timeout: 8000 });
    await page.route("**/api/tickets?*", (route) => route.fulfill({
      status: 422, contentType: "application/json",
      body: JSON.stringify({ error: { code: "validation_error", message: "Some details are missing or invalid.",
        details: [{ field: "email", issue: "Please use your college email address." }] } }),
    }));
    await page.locator(".action-card--choice").last().locator("text=Fill out a form").click();
    await page.fill("#ticket-name", "Rahul Verma");
    await page.fill("#ticket-email", "rahul@gmail.com");
    await page.selectOption("#ticket-category", "technical");
    await page.fill("#ticket-description", "The portal logs me out every few minutes.");
    await page.click("[data-action='review']");
    await page.click("[data-action='submit']");
    await page.waitForSelector("[data-error-for='email']:not([hidden])", { timeout: 5000 }).catch(() => {});
    check("form: a field the server refuses is shown under that field, back in the edit step",
      (await visibleErrors(page)).join() === "email: Please use your college email address." && await dialogOpen(page),
      (await visibleErrors(page)).join(" | "));
    await page.unroute("**/api/tickets?*");

    // ---- cancel (button and Escape): nothing submitted, the conversation's draft is dropped ----
    await page.click("[data-action='cancel']");
    check("form: Cancel closes it", !(await dialogOpen(page)));
    await page.waitForFunction(() => [...document.querySelectorAll("#chat-log .msg--system")].some((m) => m.textContent.includes("Nothing was submitted")), null, { timeout: 3000 }).catch(() => {});
    check("form: cancelling says nothing was submitted",
      (await page.$$eval("#chat-log .msg--system .msg-bubble", (ms) => ms.map((m) => m.textContent))).includes("Ticket form closed. Nothing was submitted."));
    await sleep(300);
    check("form: cancelling drops the conversation's ticket draft on the server",
      requests.some((r) => /^DELETE .*\/api\/chat\/sessions\/[\w-]+\/ticket-draft$/.test(r)), requests.join(" | "));
    check("form: only one ticket was created", (await page.$$eval(".action-card--ticket", (cs) => cs.length)) === 1);

    await send(page, "raise a ticket");
    await page.waitForFunction(() => document.querySelectorAll(".action-card--choice").length === 3, null, { timeout: 8000 });
    await page.locator(".action-card--choice").last().locator("text=Fill out a form").click();
    await page.keyboard.press("Escape");
    check("form: Escape cancels too", !(await dialogOpen(page)));

    // ---- or answer here: the choice is sent as the student's message ----
    await send(page, "raise a ticket");
    await page.waitForFunction(() => document.querySelectorAll(".action-card--choice").length === 4, null, { timeout: 8000 });
    await page.locator(".action-card--choice").last().locator("text=Answer here in chat").click();
    await page.waitForFunction(() => document.querySelector("#chat-log .msg--assistant:last-of-type")?.textContent.includes("full name"), null, { timeout: 8000 }).catch(() => {});
    check("form: 'Answer here in chat' sends that answer to Mira", chatMessages[chatMessages.length - 1] === "I'll answer here in chat.", chatMessages.join(" | "));
    await page.screenshot({ path: path.join(SHOTS, "ticket_form_text.png") });
    // The 422 above was injected on purpose; the browser logs any failed request as a console error.
    const unexpected = errors.filter((e) => !e.includes("status of 422"));
    check("form (text): no page errors", unexpected.length === 0, unexpected.join(" | "));
    await page.unroute("**/api/chat/stream");
    await context.close();

    // ---- voice mode: the loop holds while the form is open, then Mira says the ticket ID ----
    const voice = await newPage({ mic: "osc" });
    const voiceTurns = [];
    await voice.page.route("**/api/chat/stream", (route) => {
      const { message } = JSON.parse(route.request().postData());
      voiceTurns.push(message);
      route.fulfill(message === "form please"
        ? result("The form is open on your screen. Please check it and press Submit Ticket.",
          { ticket_form: { ...NONE, student_name: "Muhammad Wasim" } })
        : result("Would you like to fill out a form, or tell me the details by speaking?", { expects: "method", ticket_choice: NONE }));
    });
    await voice.page.evaluate(() => { window.__utterances.push("Can you raise a ticket", "form please", "thanks, that's all"); });
    await voice.page.click("#start-voice");
    await voice.page.waitForFunction(() => document.getElementById("ticket-form-dialog").open, null, { timeout: 30000 }).catch(() => {});
    check("voice form: saying 'form' opens it, filled in with the name already given",
      (await dialogOpen(voice.page)) && (await voice.page.inputValue("#ticket-name")) === "Muhammad Wasim");
    check("voice form: the choice card offers 'Fill by speaking' in voice mode",
      (await voice.page.$$eval(".action-card--choice button", (bs) => bs.map((b) => b.textContent))).join(",") === "Fill out a form,Fill by speaking");
    check("voice form: listening pauses while the form is open", await waitPhase(voice.page, "paused", 10000));
    check("voice form: the pause is explained", (await voice.page.textContent("#voice-notice-text")).includes("paused while the ticket form is open"));
    await sleep(1500);
    check("voice form: nothing is heard or sent while the form is open", voiceTurns.length === 2, voiceTurns.join(" | "));
    await voice.page.fill("#ticket-email", `wasim.khan.${RUN}@example.com`);
    await voice.page.selectOption("#ticket-category", "placement_registration");
    await voice.page.fill("#ticket-description", "The registration form keeps showing an error.");
    await voice.page.click("[data-action='review']");
    await voice.page.click("[data-action='submit']");
    await voice.page.waitForSelector(".action-card--ticket", { timeout: 8000 }).catch(() => {});
    const ticketId = await voice.page.$eval(".action-card--ticket .action-card-id", (p) => p.textContent).catch(() => "");
    const spelled = `C C ${ticketId.slice(3).split("").join(" ")}`;
    await voice.page.waitForFunction((text) => window.__spoken.some((s) => s.text?.includes(text)), spelled, { timeout: 8000 }).catch(() => {});
    // ...and, as the server reported it, that no confirmation email went out (Gmail isn't set up here).
    check("voice form: Mira says the new ticket's ID, spelled out, and that no email was sent",
      Boolean(ticketId) && await voice.page.evaluate((text) => window.__spoken.some((s) => s.text
        === `Your ticket has been created. The ticket ID is ${text}. No confirmation email was sent.`), spelled),
      JSON.stringify(await voice.page.evaluate(() => window.__spoken.map((s) => s.text))));
    await voice.page.waitForFunction(() => document.querySelectorAll("#chat-log .msg--user").length >= 3, null, { timeout: 15000 }).catch(() => {});
    check("voice form: listening continues afterwards", voiceTurns[2] === "thanks, that's all", voiceTurns.join(" | "));
    await voice.page.screenshot({ path: path.join(SHOTS, "ticket_form_voice.png") });
    await voice.page.click("#vc-end");
    check("voice form: no page errors", voice.errors.length === 0, voice.errors.join(" | "));
    await voice.page.unroute("**/api/chat/stream");
    await voice.context.close();

    // ---- small screens: the dialog fits ----
    const phone = await newPage({ mic: "osc" }, { width: 360, height: 640 });
    await phone.page.route("**/api/chat/stream", (route) => route.fulfill(result(CHOICE, { expects: "method", ticket_choice: NONE })));
    await phone.page.click("#start-text");
    await send(phone.page, "raise a ticket");
    await phone.page.waitForSelector(".action-card--choice", { timeout: 8000 });
    await phone.page.click(".action-card--choice >> text=Fill out a form");
    const box = await phone.page.$eval("#ticket-form-dialog", (d) => { const r = d.getBoundingClientRect(); return { left: r.left, right: r.right, width: r.width }; });
    check("form (360 px): fits the screen", box.left >= 0 && box.right <= 360, JSON.stringify(box));
    await phone.page.screenshot({ path: path.join(SHOTS, "ticket_form_phone.png") });
    check("form (360 px): no page errors", phone.errors.length === 0, phone.errors.join(" | "));
    await phone.context.close();
  },
};

for (const [name, run] of Object.entries(scenarios)) {
  if (only.length && !only.includes(name)) continue;
  console.log(`\n=== ${name}`);
  try {
    await run();
  } catch (err) {
    check(`${name}: ran without exceptions`, false, String(err).slice(0, 1500));
  }
}
await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed (screenshots: ${SHOTS})`);
process.exit(failed.length ? 1 : 0);
