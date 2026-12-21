// Mira (CampusConnect) UI controller.
//
// Three views share ONE conversation: the same session id, the same history and the same chat log
// element (it is moved between the text view and the voice transcript). That is how switching
// between voice and text never loses context: there is only one conversation to begin with, and
// the server-side agent behind it is the same for both.
//
//   welcome  silent; "Start conversation" opens voice mode, where Mira introduces herself first.
//   voice    hands-free conversation: listen -> think -> speak -> listen (conversation.js).
//   text     the chat: typing, optional dictation, cards, sources, ticket lookup.
//
// Every message, typed or spoken, goes through runTurn() -> POST /api/chat/stream -> the agent.
//
// Text is inserted with textContent or safe DOM building (format.js), never innerHTML, so text from
// a student or the AI cannot inject HTML or scripts into the page. Cards and sources are built from
// the server's structured data (pending_ticket, tool events), never from the AI's wording.

import { clearSession, createTicket, discardTicketDraft, getHealth, getTicketStatus, sendChat } from "./api.js";
import { choiceCard, collectSources, confirmCard, sourcesBlock, statusCard, ticketCard } from "./cards.js";
import { VoiceConversation } from "./conversation.js";
import { renderRichText } from "./format.js";
import { monitorAllowed, openMicMonitor, requestMicAccess } from "./mic-monitor.js";
import { VOICE_LANGUAGES, chooseEngine, conversationTiming, listen, resolveRecognitionLanguage } from "./stt.js";
import { TicketFormDialog } from "./ticket-form.js";
import { SPEEDS, isSpeaking, speak, stopSpeaking, ttsSupported } from "./tts.js";

const STORAGE_KEYS = {
  // per tab (sessionStorage)
  session: "cc.sessionId",
  history: "cc.history",
  view: "cc.view",
  // preferences (localStorage)
  speechLang: "cc.speechLang",
  speakReplies: "cc.speakReplies",
  speechSpeed: "cc.speechSpeed",
  voiceInterrupt: "cc.voiceInterrupt",
};
const MAX_STORED_MESSAGES = 100;
const HEALTH_INTERVAL_MS = 30000;
// Mira's spoken introduction: short and natural. What she can do is on screen (the skill list),
// so she doesn't recite it; she says more only if the student asks. She says it only after the
// student presses "Start conversation" (startFromWelcome), never on page load.
const WELCOME_TEXT = "Hi, I'm Mira, your CampusConnect AI assistant. How can I help you today?";
// The welcome screen already shows "CampusConnect AI assistant" and "Hi, I'm Mira" as headings.
const WELCOME_SCREEN_TEXT = "How can I help you today?";
const LANGUAGE_LABELS = { en: "English", hi: "हिन्दी", hinglish: "Hinglish" };
// HTML lang values, so screen readers read Hindi with a Hindi voice (Hinglish is Hindi in Roman letters).
const HTML_LANG = { en: "en", hi: "hi", hinglish: "hi-Latn" };

const $ = (id) => document.getElementById(id);
const els = {
  // shared
  status: $("status-pill"),
  statusLabel: document.querySelector("#status-pill .status-label"),
  statusDetail: document.querySelector("#status-pill .status-detail"),
  clear: $("clear-btn"),
  settingsButton: $("settings-btn"),
  settingsPanel: $("settings-panel"),
  speechLang: $("speech-lang"),
  speechSpeed: $("speech-speed"),
  speakReplies: $("speak-replies"),
  voiceInterrupt: $("voice-interrupt"),
  // welcome
  welcomeView: $("welcome-view"),
  welcomeText: $("welcome-text"),
  welcomeNote: $("welcome-note"),
  startVoice: $("start-voice"),
  startText: $("start-text"),
  // voice
  voiceView: $("voice-view"),
  voiceOrb: $("voice-orb"),
  voiceStatus: $("voice-status"),
  voiceCaption: $("voice-caption"),
  voiceNotice: $("voice-notice"),
  voiceNoticeText: $("voice-notice-text"),
  voiceNoticeAction: $("voice-notice-action"),
  vcMic: $("vc-mic"),
  vcSpeaker: $("vc-speaker"),
  vcText: $("vc-text"),
  vcEnd: $("vc-end"),
  vcTranscript: $("vc-transcript"),
  transcriptPanel: $("voice-transcript-panel"),
  // text
  chatView: $("chat-view"),
  chatPanel: document.querySelector(".chat-panel"),
  log: $("chat-log"),
  activity: $("activity"),
  activityText: $("activity-text"),
  activityStop: $("activity-stop"),
  form: $("composer"),
  input: $("message-input"),
  send: $("send-btn"),
  voiceModeButton: $("voice-mode-btn"),
  chips: Array.from(document.querySelectorAll(".chip[data-example]")),
  lookupChip: $("lookup-chip"),
  lookupCard: $("ticket-lookup"),
  lookupForm: $("lookup-form"),
  lookupInput: $("lookup-id"),
  lookupButton: $("lookup-btn"),
  lookupMessage: $("lookup-message"),
  mic: $("mic-btn"),
  voicePanel: $("voice-panel"),
  voiceState: $("voice-state"),
  voiceTranscript: $("voice-transcript"),
  voiceStop: $("voice-stop"),
  voiceCancel: $("voice-cancel"),
};

// What the Yes / No buttons send. Kept in the conversation's language so the reply stays in it too.
const CONFIRM_REPLIES = {
  en: { yes: "Yes, create the ticket", no: "No, cancel the ticket" },
  hi: { yes: "हाँ, टिकट बना दो", no: "नहीं, टिकट मत बनाओ" },
  hinglish: { yes: "Haan, ticket bana do", no: "Nahi, ticket mat banao" },
};
// The two ways to raise a ticket (the server's ticket_choice). "Fill by speaking" sends `voiceReply`
// as the student's answer; in text chat the same choice is "answer here", sent as `textReply`.
// The server recognises these answers in code (services/ticket_fields.py, match_method).
const TICKET_CHOICE = {
  en: {
    title: "How would you like to raise the ticket?", form: "Fill out a form", voice: "Fill by speaking",
    text: "Answer here in chat", voiceReply: "I'll answer by speaking.", textReply: "I'll answer here in chat.",
  },
  hi: {
    title: "आप टिकट कैसे बनाना चाहेंगे?", form: "फ़ॉर्म भरें", voice: "बोलकर बताएँ",
    text: "चैट में बताएँ", voiceReply: "बोलकर बताना है।", textReply: "चैट में बताना है।",
  },
  hinglish: {
    title: "Ticket kaise banana chahenge?", form: "Form bharein", voice: "Bolkar batayein",
    text: "Chat mein batayein", voiceReply: "Bolkar batana hai.", textReply: "Chat mein batana hai.",
  },
};
// What Mira says in voice mode when the ticket form closes (built from the server's reply, never guessed).
const FORM_SPEECH = {
  created: {
    en: (id) => `Your ticket has been created. The ticket ID is ${id}.`,
    hi: (id) => `आपका टिकट बन गया है। टिकट आईडी है ${id}।`,
    hinglish: (id) => `Aapka ticket ban gaya hai. Ticket ID hai ${id}.`,
  },
  duplicate: {
    en: (id) => `A ticket for this issue was already created a few minutes ago. Its ID is ${id}.`,
    hi: (id) => `इस समस्या का टिकट कुछ मिनट पहले ही बन चुका है। उसका आईडी है ${id}।`,
    hinglish: (id) => `Is issue ka ticket kuch minute pehle hi ban chuka hai. Uska ID hai ${id}.`,
  },
  cancelled: {
    en: "Okay, I've closed the form. Nothing was submitted.",
    hi: "ठीक है, मैंने फ़ॉर्म बंद कर दिया। कुछ भी सबमिट नहीं हुआ।",
    hinglish: "Theek hai, maine form band kar diya. Kuch bhi submit nahi hua.",
  },
};
// Said after a form ticket's ID, only as the server reported the confirmation email: "sent" means
// Gmail confirmed it. Nothing is said when it is unconfirmed (the card shows that).
const FORM_EMAIL_SPEECH = {
  sent: {
    en: "A confirmation email has been sent to you.",
    hi: "पुष्टि का ईमेल आपको भेज दिया गया है।",
    hinglish: "Confirmation email aapko bhej diya gaya hai.",
  },
  not_configured: {
    en: "No confirmation email was sent.",
    hi: "पुष्टि का ईमेल नहीं भेजा गया।",
    hinglish: "Confirmation email nahi bheja gaya.",
  },
  failed: {
    en: "The confirmation email couldn't be sent.",
    hi: "पुष्टि का ईमेल नहीं भेजा जा सका।",
    hinglish: "Confirmation email nahi bheja ja saka.",
  },
};
const FORM_HOLD_NOTICE = { kind: "info", text: "Listening is paused while the ticket form is open." };
// What Mira is doing while a tool runs (reported live by the server, not guessed).
const TOOL_STATUS = {
  search_placement_records: "Searching placement records…",
  get_company_details: "Looking up company details…",
  search_faqs: "Searching the placement FAQs…",
  prepare_support_ticket: "Saving your ticket details…",
  create_support_ticket: "Creating your support ticket…",
  cancel_support_ticket: "Cancelling the ticket draft…",
  get_ticket_status: "Checking your ticket status…",
};
const PROCESSING_TEXT = "Mira is thinking…";
// The AI service's free plan limits how much it answers per minute; after a busy minute the server
// waits as long as the service asks and then retries by itself.
const waitText = (seconds) => `The AI service is busy for a moment. Mira will answer in about ${seconds} s…`;

// Voice view wording for each conversation phase.
const VOICE_STATUS = {
  off: "Tap the circle to start talking",
  starting: "Getting the microphone ready…",
  greeting: "Mira is saying hello",
  listening: "Listening…",
  hearing: "Listening…",
  thinking: "Thinking…",
  speaking: "Mira is speaking",
  paused: "Paused: tap the circle when you want to talk",
  muted: "Your microphone is muted",
  error: "Voice isn't available right now",
};
const ORB_LABELS = {
  off: "Start talking",
  starting: "Getting the microphone ready",
  greeting: "Skip Mira's greeting and start talking",
  listening: "Stop listening and send what I said",
  hearing: "Stop listening and send what I said",
  thinking: "Mira is thinking",
  speaking: "Interrupt Mira",
  paused: "Resume listening",
  muted: "Unmute the microphone",
  error: "Try voice again",
};

const state = {
  sessionId: null,
  // [{ role: "user" | "assistant" | "system", text, ts, via?, speech?, lang?, sources? }]
  // or [{ role: "card", kind: "confirm" | "choice" | "ticket" | "status", data, ts, lookup? }]
  history: [],
  view: null, // "welcome" | "voice" | "text"
  busy: false,
  activityText: PROCESSING_TEXT,
  maxChars: Number(els.input.maxLength) || 1000,
  inputMode: "text", // becomes "voice" when the message box holds a dictated transcript
  stt: null, // { provider, ready } from /api/health
  maxRecordingSeconds: 60,
  dictation: { phase: "idle", session: null, cancelled: false }, // text-chat dictation: idle | listening | processing
  // Spoken replies in text chat (off by default; voice mode always speaks unless Mira is muted).
  speech: { enabled: false, speed: "normal", item: null, warned: new Set() },
  speechLang: "auto", // optional Settings override for speech recognition
  voiceInterrupt: true,
  welcome: { heard: false, unavailableShown: false }, // heard: the intro was played in this conversation
  voice: { level: 0, levelTimer: null },
  micBlocked: false, // the browser reports microphone permission as denied for this site
};

// ---------- storage (sessionStorage / localStorage can throw in some privacy modes) ----------

function storageGet(key) {
  try { return sessionStorage.getItem(key); } catch { return null; }
}

function storageSet(key, value) {
  try { sessionStorage.setItem(key, value); } catch { /* history just won't survive a refresh */ }
}

function prefGet(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function prefSet(key, value) {
  try { localStorage.setItem(key, value); } catch { /* preference just isn't remembered */ }
}

function newSessionId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function loadState() {
  state.sessionId = storageGet(STORAGE_KEYS.session) || newSessionId();
  storageSet(STORAGE_KEYS.session, state.sessionId);
  try {
    const saved = JSON.parse(storageGet(STORAGE_KEYS.history) || "[]");
    state.history = Array.isArray(saved) ? saved.slice(-MAX_STORED_MESSAGES) : [];
  } catch {
    state.history = [];
  }
  state.speech.enabled = prefGet(STORAGE_KEYS.speakReplies) === "on";
  state.speech.speed = SPEEDS[prefGet(STORAGE_KEYS.speechSpeed)] ? prefGet(STORAGE_KEYS.speechSpeed) : "normal";
  state.speechLang = VOICE_LANGUAGES[prefGet(STORAGE_KEYS.speechLang)] ? prefGet(STORAGE_KEYS.speechLang) : "auto";
  state.voiceInterrupt = prefGet(STORAGE_KEYS.voiceInterrupt) !== "off";
}

function saveHistory() {
  storageSet(STORAGE_KEYS.history, JSON.stringify(state.history.slice(-MAX_STORED_MESSAGES)));
}

/** The language of Mira's latest reply: what the conversation is currently in. */
function conversationLanguage() {
  for (let i = state.history.length - 1; i >= 0; i -= 1) {
    const item = state.history[i];
    if (item.role === "assistant" && item.lang) return item.lang;
  }
  return null;
}

// ---------- rendering ----------

function formatTime(ts) {
  return new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function renderMessage(message) {
  if (message.role === "card") {
    renderCard(message);
    return null;
  }
  const { role, text, ts } = message;
  const item = document.createElement("article");
  item.className = `msg msg--${role}`;
  if (message.lang) item.lang = HTML_LANG[message.lang] || "en";

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  // The assistant's light formatting (bold, lists, links) is rendered safely; everything else is plain text.
  if (role === "assistant") bubble.append(renderRichText(text));
  else bubble.textContent = text;

  const meta = document.createElement("div");
  meta.className = "msg-meta";
  const who = { user: "You", assistant: "Mira", system: "Notice" }[role] || role;
  const parts = [who, formatTime(ts)];
  if (role === "user" && message.via === "voice") parts.push("spoken");
  if (role === "assistant" && message.lang && !message.welcome) parts.push(LANGUAGE_LABELS[message.lang] || message.lang);
  const label = document.createElement("span");
  label.textContent = parts.join(" · ");
  meta.append(label);
  // Only the assistant's answers can be read aloud, never notices or error messages.
  if (role === "assistant" && message.speech && ttsSupported) meta.append(speakButton(item, message));

  item.append(bubble);
  const sources = role === "assistant" ? sourcesBlock(message.sources) : null;
  if (sources) item.append(sources);
  item.append(meta);
  els.log.append(item);
  scrollLog();
  return item;
}

function renderCard({ kind, data }) {
  let card;
  if (kind === "confirm") {
    card = confirmCard(data, CONFIRM_REPLIES[data.language] || CONFIRM_REPLIES.en, answerFromCard);
  } else if (kind === "choice") {
    const words = TICKET_CHOICE[data.language] || TICKET_CHOICE.en;
    const voice = state.view === "voice";
    card = choiceCard(
      { title: words.title, form: words.form, answer: voice ? words.voice : words.text },
      () => openTicketForm(data.prefill, { clicked: true }),
      () => answerFromCard(voice ? words.voiceReply : words.textReply),
    );
  } else if (kind === "status") {
    card = statusCard(data);
  } else {
    card = ticketCard(data);
  }
  els.log.append(card);
  scrollLog();
  return card;
}

function scrollLog() {
  els.log.scrollTop = els.log.scrollHeight;
}

// Only the newest confirmation (or form-or-speaking choice) card can be answered, and only while
// nothing is being sent. Status cards from the "Check a ticket" form are not part of the
// conversation with the agent (they don't change the draft waiting for a yes/no), so they are skipped.
function updateConfirmButtons() {
  const cards = els.log.querySelectorAll(".action-card--confirm, .action-card--choice");
  const conversation = state.history.filter((item) => !item.lookup);
  const last = conversation[conversation.length - 1];
  const answerable = !state.busy && !dictationActive() && last?.role === "card" && ["confirm", "choice"].includes(last.kind);
  cards.forEach((card, index) => {
    const active = answerable && index === cards.length - 1;
    card.querySelectorAll("button").forEach((b) => { b.disabled = !active; });
    card.classList.toggle("action-card--inactive", !active);
  });
}

function renderAll() {
  els.log.replaceChildren();
  renderMessage({ role: "assistant", text: WELCOME_TEXT, speech: WELCOME_TEXT, lang: "en", welcome: true, ts: Date.now() });
  state.history.forEach(renderMessage);
  updateConfirmButtons();
}

function addMessage(role, text, extra = {}) {
  const message = { role, text, ...extra, ts: Date.now() };
  state.history.push(message);
  saveHistory();
  const item = renderMessage(message);
  updateConfirmButtons();
  return { item, message };
}

function addCard(kind, data, extra = {}) {
  const card = { role: "card", kind, data, ...extra, ts: Date.now() };
  state.history.push(card);
  saveHistory();
  const element = renderCard(card);
  updateConfirmButtons();
  return element;
}

function showResult(data) {
  const { item, message } = addMessage("assistant", data.reply, {
    speech: data.speech_text || "",
    lang: data.language,
    sources: collectSources(data.events),
  });
  for (const event of data.events || []) {
    if (event.tool === "create_support_ticket" && event.ok && event.data?.ticket_id) {
      const { ticket_id, status, category, duplicate, user_email_status, admin_email_status } = event.data;
      addCard("ticket", { ticket_id, status, category, duplicate, user_email_status, admin_email_status });
    } else if (event.tool === "get_ticket_status" && event.ok && event.data?.ticket) {
      addCard("status", event.data.ticket);
    }
  }
  if (data.pending_ticket) addCard("confirm", { ...data.pending_ticket, language: data.language });
  if (data.ticket_choice) addCard("choice", { prefill: data.ticket_choice, language: data.language });
  if (data.ticket_form) openTicketForm(data.ticket_form); // the student chose the form
  return { item, message };
}

// ---------- the ticket form ----------

const ticketForm = new TicketFormDialog($("ticket-form-dialog"), {
  submit: (values) => createTicket(state.sessionId, values),
});

/**
 * Open the ticket form, filled in with what the conversation already collected. In voice mode the
 * microphone stops listening until the form closes (a modal form has the student's attention).
 * `clicked`: opened with the "Fill out a form" button, so Mira stops talking.
 */
function openTicketForm(prefill = {}, { clicked = false } = {}) {
  if (ticketForm.isOpen) return;
  if (conversation.active) {
    conversation.hold(FORM_HOLD_NOTICE);
    if (clicked) conversation.interrupt();
  } else if (clicked) {
    stopSpeaking();
  }
  ticketForm.open({ prefill, onDone: ticketFormClosed });
}

function ticketFormClosed({ status, ticket }) {
  const language = conversationLanguage() || "en";
  let say = null;
  if (status === "created") {
    const {
      ticket_id, status: ticketStatus, category, duplicate, student_name, email_masked, description, created_at,
      user_email_status, admin_email_status,
    } = ticket;
    addCard("ticket", {
      ticket_id, status: ticketStatus, category, duplicate, student_name, email_masked, description, created_at,
      user_email_status, admin_email_status, via: "form",
    });
    const words = FORM_SPEECH[duplicate ? "duplicate" : "created"];
    const email = FORM_EMAIL_SPEECH[user_email_status];
    say = {
      text: [(words[language] || words.en)(spellTicketId(ticket_id)), email ? email[language] || email.en : ""]
        .filter(Boolean).join(" "),
      language,
    };
  } else {
    addMessage("system", "Ticket form closed. Nothing was submitted.");
    say = { text: FORM_SPEECH.cancelled[language] || FORM_SPEECH.cancelled.en, language };
    // The server forgets the details collected for it, so Mira doesn't carry on asking for them.
    discardTicketDraft(state.sessionId).catch(() => {});
  }
  if (conversation.active) conversation.release({ say });
  else if (state.view === "text") els.input.focus();
}

/** "CC-7K4M2Q" -> "C C 7 K 4 M 2 Q", the way the server's spoken copy reads ticket IDs. */
function spellTicketId(ticketId) {
  return String(ticketId).replace(/[^A-Z0-9]/gi, "").toUpperCase().split("").join(" ");
}

// ---------- one conversation turn (text and voice) ----------

/**
 * Send one student message to the agent and show the reply. Used by text chat AND voice mode, so
 * both have the same history, cards, sources and safety rules. Resolves { data, item, message };
 * rejects (after showing the error in the conversation) when the turn failed.
 */
async function runTurn(text, inputMode, { onTool, onWait, speechUncertain = false } = {}) {
  stopSpeaking(); // a new question makes the previous answer's audio irrelevant
  addMessage("user", text, inputMode === "voice" ? { via: "voice" } : {});
  setBusy(true);
  try {
    const data = await sendChat(state.sessionId, text, inputMode, {
      speechUncertain,
      onTool: (tool) => {
        showToolActivity(tool);
        onTool?.(tool);
      },
      onWait: (seconds) => {
        state.activityText = waitText(seconds);
        updateActivity();
        onWait?.(seconds);
      },
    });
    return { data, ...showResult(data) };
  } catch (err) {
    addMessage("system", err.message || "Something went wrong. Please try again.");
    if (err.code === "network_error" || err.code === "timeout") refreshHealth();
    throw err;
  } finally {
    setBusy(false);
  }
}

/** Text chat: send what is in the message box (or a chip / card answer). */
async function submitMessage(rawText, inputMode = "text") {
  const text = rawText.trim();
  if (state.busy || dictationActive() || !text) return; // ignore empty input, double submissions, and sends mid-recording
  if (text.length > state.maxChars) {
    addMessage("system", `Your message is too long. Please keep it under ${state.maxChars} characters.`);
    return;
  }
  els.input.value = "";
  state.inputMode = "text";
  hideDictationPanel();
  autoGrow();
  try {
    const { item, message } = await runTurn(text, inputMode);
    if (state.speech.enabled) speakMessage(item, message, { auto: true });
  } catch {
    // already shown in the conversation
  } finally {
    if (state.view === "text") els.input.focus();
  }
}

/** A Yes / No answer on a ticket confirmation card: in voice mode it goes through the voice loop. */
function answerFromCard(answer) {
  if (state.view === "voice" && conversation.active && conversation.sendText(answer)) return;
  submitMessage(answer);
}

function dictationActive() {
  return state.dictation.phase !== "idle";
}

// One place decides what is clickable in text chat: nothing can be sent while a reply is pending
// or the microphone is in use.
function refreshControls() {
  const locked = state.busy || dictationActive();
  els.send.disabled = locked;
  els.input.disabled = state.busy;
  els.chips.forEach((chip) => { chip.disabled = locked; });
  els.clear.disabled = state.busy; // clearing mid-reply would drop the answer that is on its way
  els.voiceModeButton.disabled = state.busy || dictationActive();
  updateMicButton();
  updateConfirmButtons();
}

function setBusy(busy) {
  state.busy = busy;
  state.activityText = PROCESSING_TEXT;
  els.log.setAttribute("aria-busy", String(busy));
  if (busy) scrollLog();
  updateActivity();
  refreshControls();
}

// The activity bar (text chat) says what is happening right now: Mira thinking (with the tool the
// server reports), or reading an answer aloud (with a Stop button). Hidden when idle.
function updateActivity() {
  const speaking = !state.busy && state.speech.item !== null && state.view === "text";
  const kind = state.busy ? "working" : speaking ? "speaking" : null;
  els.activity.hidden = !kind;
  if (!kind) return;
  els.activity.className = `activity activity--${kind}`;
  els.activityText.textContent = kind === "working" ? state.activityText : "Mira is reading the answer aloud…";
  els.activityStop.hidden = kind !== "speaking";
}

function showToolActivity(tool) {
  state.activityText = TOOL_STATUS[tool] || "Working on it…";
  updateActivity();
}

function setStatus(kind, label, detail = "") {
  els.status.className = `status-pill status-pill--${kind}`;
  els.statusLabel.textContent = label;
  els.statusDetail.textContent = detail ? ` · ${detail}` : ""; // detail is hidden on small screens
}

function autoGrow() {
  els.input.style.height = "auto";
  els.input.style.height = `${Math.min(els.input.scrollHeight, 160)}px`;
}

async function refreshHealth() {
  try {
    const health = await getHealth();
    if (health.llm.provider === "mock") {
      setStatus("online", "Online", "mock mode");
    } else if (!health.llm.ready) {
      setStatus("warning", "Online", "AI not configured");
    } else {
      setStatus("online", "Online", `AI: ${health.llm.provider}`);
    }
    if (health.limits?.max_message_chars) {
      state.maxChars = health.limits.max_message_chars;
      els.input.maxLength = state.maxChars;
    }
    if (health.limits?.max_recording_seconds) state.maxRecordingSeconds = health.limits.max_recording_seconds;
    state.stt = health.stt || null;
  } catch {
    setStatus("offline", "Server offline");
  }
  updateMicButton();
  updateVoiceAvailability();
}

function clearConversation() {
  if (state.busy) return;
  if (dictationActive()) cancelDictation();
  const hasMessages = state.history.some((m) => m.role === "user");
  if (hasMessages && !window.confirm("Clear this conversation?")) return;
  if (conversation.active) conversation.end();
  stopSpeaking();

  // Tell the server to forget the old conversation (best effort), then start a fresh session id.
  clearSession(state.sessionId).catch(() => { /* server unreachable: the old session expires on its own */ });
  state.history = [];
  state.sessionId = newSessionId();
  storageSet(STORAGE_KEYS.session, state.sessionId);
  saveHistory();
  renderAll();
  if (state.view === "text") els.input.focus();
}

// ---------- views ----------

function setView(view, { focus = true } = {}) {
  if (state.view === view) return;
  state.view = view;
  document.body.dataset.view = view;
  els.welcomeView.hidden = view !== "welcome";
  els.voiceView.hidden = view !== "voice";
  els.chatView.hidden = view !== "text";
  storageSet(STORAGE_KEYS.view, view);

  if (view !== "voice" && conversation.active) conversation.end();
  if (view !== "text" && dictationActive()) cancelDictation();
  if (view !== "text") stopTextSpeech();

  // One conversation log, shown wherever the conversation is.
  if (view === "voice") els.transcriptPanel.append(els.log);
  else if (els.log.parentElement !== els.chatPanel) els.chatPanel.prepend(els.log);
  scrollLog();
  updateActivity();
  renderVoice(conversation.snapshot());

  if (!focus) return;
  if (view === "text") els.input.focus();
  else if (view === "voice") els.voiceOrb.focus();
  else els.startVoice.focus();
}

function stopTextSpeech() {
  if (state.speech.item) stopSpeaking();
}

// ---------- welcome ----------

function showWelcomeNote(text) {
  els.welcomeNote.textContent = text || "";
  els.welcomeNote.hidden = !text;
}

function markWelcomeHeard() {
  state.welcome.heard = true;
}

/**
 * Start a voice session: the only place Mira's introduction is triggered. Called by "Start
 * conversation" and by the circle after End (or after an error). The welcome screen itself is
 * silent: nothing plays on page load. The conversation loop (conversation.js) first gets the
 * microphone; if it is denied she says nothing and the error is shown. Once it is ready she says
 * the intro (shown as the first message of the transcript), then listens. The intro counts as said
 * only when it starts (onGreeting), so a denied microphone doesn't use it up; End resets it for
 * the next session; switching between voice and text never plays it.
 */
function startVoiceSession() {
  startVoiceMode({ greeting: state.welcome.heard || !ttsSupported ? null : WELCOME_TEXT });
}

function startFromWelcome() {
  if (!voiceAvailable()) return;
  startVoiceSession();
}

// ---------- voice mode ----------

function voiceEngine() {
  return chooseEngine(state.stt);
}

function voiceAvailable() {
  return window.isSecureContext && voiceEngine() !== null;
}

function voiceUnavailableReason() {
  if (!window.isSecureContext) return "Voice needs https:// or http://localhost.";
  return "Voice conversation needs speech recognition, which this browser doesn't have. Please use Chrome or Edge, or continue with text chat.";
}

const MIC_BLOCKED_TEXT =
  "Microphone access is blocked for this site, so Mira can't hear you. Allow it from the icon in the " +
  "address bar (then reload), or continue with text chat.";

function updateVoiceAvailability() {
  const available = voiceAvailable();
  els.startVoice.disabled = !available;
  els.startVoice.title = available ? "" : voiceUnavailableReason();
  els.voiceModeButton.hidden = !available;
  const problem = !available ? voiceUnavailableReason() : state.micBlocked ? MIC_BLOCKED_TEXT : null;
  if (problem && state.view === "welcome") {
    showWelcomeNote(problem);
    state.welcome.unavailableShown = true;
  } else if (!problem && state.welcome.unavailableShown) {
    showWelcomeNote(""); // e.g. permission granted, or the server offers Whisper recognition
    state.welcome.unavailableShown = false;
  }
}

function startVoiceMode({ greeting = null } = {}) {
  setView("voice");
  if (!voiceAvailable()) {
    renderVoice({ ...conversation.snapshot(), phase: "error", notice: { kind: "error", text: voiceUnavailableReason(), action: "text" } });
    return;
  }
  stopSpeaking();
  conversation.start({ greeting });
}

function recognitionLanguage() {
  return resolveRecognitionLanguage({
    override: state.speechLang,
    conversationLanguage: conversationLanguage(),
    engine: voiceEngine(),
  });
}

/** The conversation loop's send(): the same runTurn() as text chat, marked as spoken. */
async function sendVoiceTurn(text, { typed = false, uncertain = false } = {}) {
  const clipped = text.length > state.maxChars ? text.slice(0, state.maxChars) : text;
  // A Yes / No button pressed during voice mode was typed, not spoken.
  const { data, item } = await runTurn(clipped, typed ? "text" : "voice", {
    speechUncertain: !typed && uncertain,
    onTool: (tool) => conversation.setDetail(TOOL_STATUS[tool] || "Working on it…"),
    onWait: (seconds) => conversation.setDetail(waitText(seconds)),
  });
  return {
    reply: data.reply, speechText: data.speech_text || "", language: data.language, expects: data.expects || null, meta: { item },
  };
}

/** The conversation loop's speak(): Mira's voice, with the reply highlighted in the transcript. */
async function speakVoiceTurn({ text, language, meta, onStart }) {
  const item = meta?.item || null;
  if (item) setSpeaking(item, true);
  try {
    return await speak({
      id: item || "voice",
      text,
      language,
      rate: SPEEDS[state.speech.speed] || SPEEDS.normal,
      onStart,
      onBoundary: pulseOrb,
    });
  } finally {
    if (item) setSpeaking(item, false);
  }
}

async function openVoiceMonitor() {
  // Phones have no monitor, but the microphone is still asked for (and released) here, so it is
  // ready, or its error shown, before Mira says anything.
  if (!monitorAllowed()) return requestMicAccess().then(() => null);
  return openMicMonitor({ onLevel: setMicLevel });
}

const conversation = new VoiceConversation({
  listen: (options) => listen({
    engine: voiceEngine(),
    sessionId: state.sessionId,
    maxSeconds: state.maxRecordingSeconds,
    ...conversationTiming(options.expects), // longer pauses while a name, email or description is given
    ...options,
  }),
  speak: speakVoiceTurn,
  stopSpeaking,
  send: sendVoiceTurn,
  recognitionLanguage,
  openMonitor: openVoiceMonitor,
  interruptByVoice: () => state.voiceInterrupt,
  canListen: () => !document.hidden,
  onChange: renderVoice,
  onGreeting: markWelcomeHeard,
});

// Never leave an open microphone on a page nobody is looking at.
document.addEventListener("visibilitychange", () => {
  if (document.hidden && conversation.active) conversation.pauseForBackground();
});

/**
 * Microphone permission, checked without asking (Permissions API, where the browser has it), so a
 * blocked microphone is explained before the student starts talking, not after.
 */
async function watchMicPermission() {
  try {
    const status = await navigator.permissions.query({ name: "microphone" });
    const apply = () => {
      state.micBlocked = status.state === "denied";
      updateVoiceAvailability();
    };
    apply();
    status.addEventListener?.("change", apply);
  } catch {
    // Not supported (e.g. some Firefox/Safari versions): the browser will ask when voice starts.
  }
}

// The orb follows the real microphone level while listening, and pulses on Mira's words while speaking.
function setMicLevel(level) {
  const phase = conversation.snapshot().phase;
  if (phase !== "listening" && phase !== "hearing") return;
  state.voice.level = state.voice.level * 0.6 + level * 0.4;
  els.voiceOrb.style.setProperty("--level", state.voice.level.toFixed(3));
}

function pulseOrb() {
  const orb = els.voiceOrb;
  orb.style.setProperty("--level", "0.55");
  clearTimeout(state.voice.levelTimer);
  state.voice.levelTimer = setTimeout(() => orb.style.setProperty("--level", "0"), 140);
}

function renderVoice(snapshot) {
  const { phase, caption, captionRole, detail, notice, micMuted, speakerMuted } = snapshot;
  els.voiceOrb.dataset.state = phase;
  els.voiceOrb.setAttribute("aria-label", ORB_LABELS[phase] || "Start talking");
  // aria-disabled rather than disabled: a disabled button would drop keyboard focus mid-conversation.
  els.voiceOrb.setAttribute("aria-disabled", String(phase === "thinking" || phase === "starting"));
  if (phase !== "listening" && phase !== "hearing" && phase !== "speaking" && phase !== "greeting") {
    els.voiceOrb.style.setProperty("--level", "0");
  }

  let status = VOICE_STATUS[phase] || "";
  if (phase === "thinking" && detail) status = detail;
  if (phase === "speaking" || phase === "greeting") status += " · tap the circle to interrupt";
  if (phase === "listening") status = recognitionHint();
  els.voiceStatus.textContent = status;

  els.voiceCaption.textContent = caption || "";
  const captionLang = captionRole === "assistant" ? HTML_LANG[conversationLanguage()] : null;
  if (captionLang) els.voiceCaption.lang = captionLang;
  else els.voiceCaption.removeAttribute("lang");
  els.voiceCaption.classList.toggle("voice-caption--user", captionRole === "user");

  els.voiceNotice.hidden = !notice;
  if (notice) {
    els.voiceNotice.classList.toggle("voice-notice--error", notice.kind === "error");
    els.voiceNoticeText.textContent = notice.text;
    const action = notice.action === "text" ? "Switch to text chat" : phase === "paused" ? "Try again" : null;
    els.voiceNoticeAction.hidden = !action;
    els.voiceNoticeAction.textContent = action || "";
    els.voiceNoticeAction.dataset.action = notice.action === "text" ? "text" : "resume";
  }

  // The label says what a press will do, so no aria-pressed as well ("Unmute mic, pressed" is confusing).
  els.vcMic.dataset.active = String(micMuted);
  els.vcMic.querySelector(".control-label").textContent = micMuted ? "Unmute mic" : "Mute mic";
  els.vcSpeaker.dataset.active = String(speakerMuted);
  els.vcSpeaker.querySelector(".control-label").textContent = speakerMuted ? "Unmute Mira" : "Mute Mira";
  els.vcSpeaker.disabled = !ttsSupported;
  els.vcEnd.disabled = phase === "off";
}

function recognitionHint() {
  if (state.speechLang !== "auto") return `Listening… (${VOICE_LANGUAGES[state.speechLang].label})`;
  return "Listening… speak in English, हिन्दी or Hinglish";
}

function onOrbClick() {
  const { phase } = conversation.snapshot();
  if (phase === "off" || phase === "error") {
    if (phase === "error") conversation.end();
    startVoiceSession(); // the intro plays if this session hasn't had it yet (e.g. after End)
  } else if (phase === "speaking" || phase === "greeting") conversation.interrupt();
  else if (phase === "listening" || phase === "hearing") conversation.finishTurn();
  else if (phase === "paused") conversation.resume();
  else if (phase === "muted") conversation.setMicMuted(false);
}

function onNoticeAction() {
  if (els.voiceNoticeAction.dataset.action === "text") setView("text");
  else conversation.resume();
}

function toggleTranscript() {
  const open = !els.voiceView.classList.contains("voice-view--transcript-open");
  els.voiceView.classList.toggle("voice-view--transcript-open", open);
  els.vcTranscript.setAttribute("aria-expanded", String(open));
  els.vcTranscript.textContent = open ? "Hide transcript" : "Show transcript";
  if (open) scrollLog();
}

// ---------- dictation (text chat: speak into the message box, check, then send) ----------

function updateMicButton() {
  const engine = voiceEngine();
  const listening = state.dictation.phase === "listening";
  els.mic.classList.toggle("mic-btn--active", listening);
  els.mic.dataset.active = String(listening);
  els.mic.setAttribute("aria-label", listening ? "Stop dictation" : "Dictate a message");

  if (!window.isSecureContext) {
    els.mic.disabled = true;
    els.mic.title = "Voice input only works on https:// or http://localhost.";
  } else if (!engine) {
    els.mic.disabled = true;
    els.mic.title = "Voice input isn't supported in this browser. Please use Chrome or Edge, or type.";
  } else {
    els.mic.disabled = state.busy || state.dictation.phase === "processing";
    els.mic.title = listening ? "Stop and keep what you said" : "Dictate into the message box (check it, then send)";
  }
}

function showDictationPanel({ kind, stateText, transcript = "" }) {
  els.voicePanel.hidden = false;
  els.voicePanel.className = `voice-panel voice-panel--${kind}`; // listening | processing | info | warning | error
  els.voiceState.textContent = stateText;
  els.voiceTranscript.textContent = transcript;
  els.voiceTranscript.hidden = !transcript;
  els.voiceStop.hidden = kind !== "listening";
  els.voiceCancel.textContent = kind === "listening" || kind === "processing" ? "Cancel" : "Close";
}

function hideDictationPanel() {
  els.voicePanel.hidden = true;
}

async function startDictation() {
  const engine = voiceEngine();
  if (!engine || state.busy || dictationActive()) return;
  stopSpeaking(); // otherwise the microphone would hear the answer being read out

  state.dictation = { phase: "listening", session: null, cancelled: false };
  refreshControls();
  showDictationPanel({ kind: "listening", stateText: "Listening… I'll stop when you pause." });

  const session = listen({
    engine,
    sessionId: state.sessionId,
    language: recognitionLanguage(),
    maxSeconds: state.maxRecordingSeconds,
    onInterim: (text) => {
      els.voiceTranscript.hidden = !text;
      els.voiceTranscript.textContent = text;
    },
    onSpeech: () => els.voicePanel.classList.add("voice-panel--hearing"),
    onProcessing: () => {
      state.dictation.phase = "processing";
      refreshControls();
      showDictationPanel({ kind: "processing", stateText: "Transcribing what you said…" });
    },
  });
  state.dictation.session = session;

  try {
    const result = await session.result;
    if (!state.dictation.cancelled) useTranscript(result);
  } catch (err) {
    if (err.code === "aborted" || state.dictation.cancelled) hideDictationPanel();
    else showDictationPanel({ kind: "error", stateText: err.message });
  } finally {
    state.dictation = { phase: "idle", session: null, cancelled: false };
    refreshControls();
  }
}

function useTranscript({ text, confidence, warning }) {
  if (confidence === "none" || !text) {
    showDictationPanel({ kind: "warning", stateText: warning || "I didn't hear anything. Please try again, or type your question." });
    return;
  }
  const existing = els.input.value.trim();
  let combined = existing ? `${existing} ${text}` : text;
  let note = warning;
  if (combined.length > state.maxChars) {
    combined = combined.slice(0, state.maxChars);
    note = `Your message was long, so it was cut to ${state.maxChars} characters. Please check it.`;
  }
  els.input.value = combined;
  state.inputMode = "voice";
  autoGrow();
  els.input.focus();
  els.input.setSelectionRange(combined.length, combined.length);

  if (confidence === "low") {
    showDictationPanel({ kind: "warning", stateText: warning || "I may not have heard that correctly. Please check the text, edit it, or try again." });
  } else {
    showDictationPanel({ kind: "info", stateText: note || "Check the text in the message box, edit it if needed, then press Send." });
  }
}

function stopDictation() {
  state.dictation.session?.stop();
}

function cancelDictation() {
  if (!dictationActive()) return;
  state.dictation.cancelled = true;
  state.dictation.session?.cancel();
  hideDictationPanel();
}

// ---------- spoken replies in text chat ----------

function speakButton(item, message) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "speak-btn";
  button.dataset.active = "false";
  button.title = "Read this answer aloud";
  button.innerHTML =
    '<svg aria-hidden="true" viewBox="0 0 24 24" width="14" height="14"><path d="M11 5 6 9H3v6h3l5 4V5zM15.5 8.5a5 5 0 0 1 0 7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  const label = document.createElement("span");
  label.textContent = "Listen";
  button.append(label);
  button.addEventListener("click", () => {
    if (isSpeaking(item)) stopSpeaking();
    else speakMessage(item, message);
  });
  return button;
}

function setSpeaking(item, speaking) {
  item.classList.toggle("msg--speaking", speaking);
  const button = item.querySelector(".speak-btn");
  if (!button) return;
  button.dataset.active = String(speaking);
  button.querySelector("span").textContent = speaking ? "Stop" : "Listen";
  button.title = speaking ? "Stop reading this answer" : "Read this answer aloud";
}

function showSpeechNote(item, text) {
  let note = item.querySelector(".msg-note");
  if (!note) {
    note = document.createElement("p");
    note.className = "msg-note";
    note.setAttribute("role", "status");
    item.insertBefore(note, item.querySelector(".msg-meta"));
  }
  note.textContent = text;
}

function speakMessage(item, message, { auto = false } = {}) {
  if (!ttsSupported || !item || !message.speech) return;
  if (conversation.active) return; // voice mode owns the speaker
  if (state.speech.item && state.speech.item !== item) setSpeaking(state.speech.item, false);
  state.speech.item = item;
  item.querySelector(".msg-note")?.remove();
  setSpeaking(item, true);
  updateActivity();

  speak({ id: item, text: message.speech, language: message.lang, rate: SPEEDS[state.speech.speed] || SPEEDS.normal })
    .catch((err) => {
      // Automatic playback mentions each kind of problem once; a click on Listen always explains.
      if (auto && state.speech.warned.has(err.code)) return;
      state.speech.warned.add(err.code);
      showSpeechNote(item, err.message);
    })
    .finally(() => {
      if (state.speech.item === item && !isSpeaking(item)) {
        state.speech.item = null;
        setSpeaking(item, false);
        updateActivity();
      }
    });
}

// ---------- settings ----------

function openSettings(open) {
  els.settingsPanel.hidden = !open;
  els.settingsButton.setAttribute("aria-expanded", String(open));
  if (open) els.speechLang.focus();
}

function initSettings() {
  els.speechLang.value = state.speechLang;
  els.speechSpeed.value = state.speech.speed;
  els.speakReplies.checked = state.speech.enabled && ttsSupported;
  els.speakReplies.disabled = !ttsSupported;
  els.voiceInterrupt.checked = state.voiceInterrupt;
  els.speechSpeed.disabled = !ttsSupported;
  if (!ttsSupported) els.speakReplies.closest("label").title = "This browser can't read answers aloud.";

  els.settingsButton.addEventListener("click", () => openSettings(els.settingsPanel.hidden));
  document.addEventListener("click", (event) => {
    if (!els.settingsPanel.hidden && !event.target.closest(".settings")) openSettings(false);
  });
  els.speechLang.addEventListener("change", () => {
    state.speechLang = els.speechLang.value;
    prefSet(STORAGE_KEYS.speechLang, state.speechLang);
    renderVoice(conversation.snapshot());
  });
  els.speechSpeed.addEventListener("change", () => {
    state.speech.speed = els.speechSpeed.value;
    prefSet(STORAGE_KEYS.speechSpeed, state.speech.speed);
  });
  els.speakReplies.addEventListener("change", () => {
    state.speech.enabled = els.speakReplies.checked;
    prefSet(STORAGE_KEYS.speakReplies, state.speech.enabled ? "on" : "off");
    if (!state.speech.enabled) stopTextSpeech();
  });
  els.voiceInterrupt.addEventListener("change", () => {
    state.voiceInterrupt = els.voiceInterrupt.checked;
    prefSet(STORAGE_KEYS.voiceInterrupt, state.voiceInterrupt ? "on" : "off");
  });
}

// ---------- ticket status lookup (direct, no AI) ----------

function narrowScreen() {
  return window.matchMedia("(max-width: 900px)").matches;
}

function openLookup() {
  // On small screens the card is hidden until asked for; on wide screens it is always visible.
  if (narrowScreen()) {
    const open = !els.lookupCard.classList.contains("card-lookup--open");
    els.lookupCard.classList.toggle("card-lookup--open", open);
    els.lookupChip.setAttribute("aria-expanded", String(open));
    if (!open) return;
  }
  els.lookupInput.focus();
}

function showLookupMessage(text) {
  els.lookupMessage.textContent = text;
  els.lookupMessage.hidden = !text;
}

async function lookupTicket(event) {
  event.preventDefault();
  const ticketId = els.lookupInput.value.trim();
  if (!ticketId) {
    showLookupMessage("Enter a ticket ID, for example CC-7K4M2Q.");
    els.lookupInput.focus();
    return;
  }
  els.lookupButton.disabled = true;
  showLookupMessage("Checking…");
  try {
    const ticket = await getTicketStatus(ticketId);
    showLookupMessage("");
    els.lookupInput.value = "";
    const card = addCard("status", ticket, { lookup: true });
    if (narrowScreen()) {
      els.lookupCard.classList.remove("card-lookup--open");
      els.lookupChip.setAttribute("aria-expanded", "false");
    }
    card.scrollIntoView({ block: "nearest" });
  } catch (err) {
    showLookupMessage(err.message || "Couldn't check that ticket. Please try again.");
  } finally {
    els.lookupButton.disabled = false;
  }
}

// ---------- wiring ----------

// Welcome
els.welcomeText.textContent = WELCOME_SCREEN_TEXT;
els.startVoice.addEventListener("click", startFromWelcome);
els.startText.addEventListener("click", () => setView("text"));

// Voice
els.voiceOrb.addEventListener("click", onOrbClick);
els.vcMic.addEventListener("click", () => {
  const muted = !conversation.snapshot().micMuted;
  conversation.setMicMuted(muted);
  if (!muted && !conversation.active) startVoiceMode();
});
els.vcSpeaker.addEventListener("click", () => conversation.setSpeakerMuted(!conversation.snapshot().speakerMuted));
els.vcText.addEventListener("click", () => setView("text"));
els.vcEnd.addEventListener("click", () => {
  conversation.end();
  state.welcome.heard = false; // the next start plays the intro again
});
els.vcTranscript.addEventListener("click", toggleTranscript);
els.voiceNoticeAction.addEventListener("click", onNoticeAction);

// Text chat
els.form.addEventListener("submit", (event) => {
  event.preventDefault();
  submitMessage(els.input.value, state.inputMode);
});
els.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    submitMessage(els.input.value, state.inputMode);
  }
});
els.input.addEventListener("input", () => {
  autoGrow();
  if (!els.input.value.trim()) state.inputMode = "text"; // the transcript was deleted: it's typed text now
});
els.voiceModeButton.addEventListener("click", () => startVoiceMode());
els.mic.addEventListener("click", () => {
  if (state.dictation.phase === "listening") stopDictation();
  else startDictation();
});
els.voiceStop.addEventListener("click", stopDictation);
els.voiceCancel.addEventListener("click", () => (dictationActive() ? cancelDictation() : hideDictationPanel()));
els.activityStop.addEventListener("click", stopSpeaking);
els.lookupForm.addEventListener("submit", lookupTicket);
els.lookupChip.addEventListener("click", openLookup);
els.chips.forEach((chip) => {
  chip.addEventListener("click", () => submitMessage(chip.dataset.example || chip.textContent));
});

// Shared
els.clear.addEventListener("click", clearConversation);
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (!els.settingsPanel.hidden) {
    openSettings(false);
    els.settingsButton.focus();
  } else if (state.view === "voice") {
    conversation.interrupt();
  } else if (dictationActive()) {
    cancelDictation();
  } else if (isSpeaking()) {
    stopSpeaking();
  }
});

// The full placeholder doesn't fit a phone's one-line message box.
if (window.matchMedia("(max-width: 560px)").matches) els.input.placeholder = "Message Mira…";

loadState();
watchMicPermission();
initSettings();
renderAll();
updateMicButton();
updateVoiceAvailability();
renderVoice(conversation.snapshot());

// Start where the student was in this tab; a new visit starts on the (silent) welcome screen.
const savedView = storageGet(STORAGE_KEYS.view);
const hasConversation = state.history.some((m) => m.role === "user");
setView(savedView === "voice" || savedView === "text" ? savedView : hasConversation ? "text" : "welcome", { focus: false });

refreshHealth();
setInterval(refreshHealth, HEALTH_INTERVAL_MS);
