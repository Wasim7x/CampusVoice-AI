// CampusConnect UI controller.
// Responsibilities: render the conversation, send messages, show what is happening (activity bar),
// show server status, clear the chat, action cards (ticket confirmation, created ticket, ticket
// status), sources under answers, the "Check a ticket" form, voice input and spoken replies.
// Text is inserted with textContent or safe DOM building (format.js), never innerHTML, so text from
// a student or the AI cannot inject HTML or scripts into the page.
//
// Cards and sources are built from the server's structured data (pending_ticket, tool events), never
// from the AI's wording: a "Ticket created" card only appears when the database returned a ticket.

import { clearSession, getHealth, getTicketStatus, sendChat } from "./api.js";
import { collectSources, confirmCard, sourcesBlock, statusCard, ticketCard } from "./cards.js";
import { renderRichText } from "./format.js";
import { VOICE_LANGUAGES, chooseEngine, listen } from "./stt.js";
import { SPEEDS, isSpeaking, speak, stopSpeaking, ttsSupported } from "./tts.js";

const STORAGE_KEYS = {
  session: "cc.sessionId",
  history: "cc.history",
  voiceLang: "cc.voiceLang",
  speakReplies: "cc.speakReplies",
  speechSpeed: "cc.speechSpeed",
};
const MAX_STORED_MESSAGES = 100;
const HEALTH_INTERVAL_MS = 30000;
const WELCOME_TEXT =
  "Hi! I'm CampusConnect, your campus helpdesk assistant. Ask me about placement opportunities, " +
  "eligibility, or placement FAQs, or tell me about an issue and I'll help you raise a support ticket. " +
  "You can type or speak in English, Hindi or Hinglish.";

const els = {
  log: document.getElementById("chat-log"),
  activity: document.getElementById("activity"),
  activityText: document.getElementById("activity-text"),
  activityStop: document.getElementById("activity-stop"),
  form: document.getElementById("composer"),
  input: document.getElementById("message-input"),
  send: document.getElementById("send-btn"),
  clear: document.getElementById("clear-btn"),
  status: document.getElementById("status-pill"),
  statusLabel: document.querySelector("#status-pill .status-label"),
  statusDetail: document.querySelector("#status-pill .status-detail"),
  chips: Array.from(document.querySelectorAll(".chip[data-example]")),
  lookupChip: document.getElementById("lookup-chip"),
  lookupCard: document.getElementById("ticket-lookup"),
  lookupForm: document.getElementById("lookup-form"),
  lookupInput: document.getElementById("lookup-id"),
  lookupButton: document.getElementById("lookup-btn"),
  lookupMessage: document.getElementById("lookup-message"),
  mic: document.getElementById("mic-btn"),
  voiceLang: document.getElementById("voice-lang"),
  voicePanel: document.getElementById("voice-panel"),
  voiceState: document.getElementById("voice-state"),
  voiceTranscript: document.getElementById("voice-transcript"),
  voiceStop: document.getElementById("voice-stop"),
  voiceCancel: document.getElementById("voice-cancel"),
  speakToggle: document.getElementById("speak-toggle"),
  speakToggleLabel: document.getElementById("speak-toggle-label"),
  speechSpeed: document.getElementById("speech-speed"),
};

// What the Yes / No buttons send. Kept in the conversation's language so the reply stays in it too.
const CONFIRM_REPLIES = {
  en: { yes: "Yes, create the ticket", no: "No, cancel the ticket" },
  hi: { yes: "हाँ, टिकट बना दो", no: "नहीं, टिकट मत बनाओ" },
  hinglish: { yes: "Haan, ticket bana do", no: "Nahi, ticket mat banao" },
};
// What the activity bar says while a tool runs (reported live by the server, not guessed).
const TOOL_STATUS = {
  search_placement_records: "Searching placement records…",
  get_company_details: "Looking up company details…",
  search_faqs: "Searching the placement FAQs…",
  prepare_support_ticket: "Preparing your ticket details…",
  create_support_ticket: "Creating your support ticket…",
  cancel_support_ticket: "Cancelling the ticket draft…",
  get_ticket_status: "Checking your ticket status…",
};
const PROCESSING_TEXT = "Processing your question…";

const state = {
  sessionId: null,
  // [{ role: "user" | "assistant" | "system", text, ts, speech?, lang?, sources? }]
  // or [{ role: "card", kind: "confirm" | "ticket" | "status", data, ts }]
  busy: false,
  activityText: PROCESSING_TEXT,
  maxChars: Number(els.input.maxLength) || 1000,
  inputMode: "text", // becomes "voice" when the message box holds a speech transcript
  stt: null, // { provider, ready } from /api/health
  maxRecordingSeconds: 60,
  voice: { phase: "idle", session: null, cancelled: false }, // phase: idle | listening | processing
  // Spoken replies: on by default; `item` is the message element being read aloud.
  speech: { enabled: true, speed: "normal", item: null, warned: new Set() },
};

// ---------- storage (sessionStorage can throw in some privacy modes) ----------

function storageGet(key) {
  try { return sessionStorage.getItem(key); } catch { return null; }
}

function storageSet(key, value) {
  try { sessionStorage.setItem(key, value); } catch { /* history just won't survive a refresh */ }
}

// Preferences (voice language, spoken replies) last across visits, so they use localStorage.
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
}

function saveHistory() {
  storageSet(STORAGE_KEYS.history, JSON.stringify(state.history.slice(-MAX_STORED_MESSAGES)));
}

// ---------- rendering ----------

function formatTime(ts) {
  return new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function renderMessage(message) {
  if (message.role === "card") {
    renderCard(message);
    return;
  }
  const { role, text, ts } = message;
  const item = document.createElement("article");
  item.className = `msg msg--${role}`;
  if (message.lang) item.lang = { en: "en", hi: "hi", hinglish: "hi-Latn" }[message.lang] || "en";

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  // The assistant's light formatting (bold, lists, links) is rendered safely; everything else is plain text.
  if (role === "assistant") bubble.append(renderRichText(text));
  else bubble.textContent = text;

  const meta = document.createElement("div");
  meta.className = "msg-meta";
  const who = { user: "You", assistant: "CampusConnect", system: "Notice" }[role] || role;
  const label = document.createElement("span");
  label.textContent = `${who} · ${formatTime(ts)}`;
  meta.append(label);
  // Only the assistant's answers can be read aloud, never notices or error messages.
  if (role === "assistant" && message.speech && ttsSupported) meta.append(speakButton(item, message));

  item.append(bubble);
  const sources = role === "assistant" ? sourcesBlock(message.sources) : null;
  if (sources) item.append(sources);
  item.append(meta);
  els.log.append(item);
  els.log.scrollTop = els.log.scrollHeight;
  return item;
}

function renderCard({ kind, data }) {
  let card;
  if (kind === "confirm") {
    card = confirmCard(data, CONFIRM_REPLIES[data.language] || CONFIRM_REPLIES.en, (answer) => submitMessage(answer));
  } else if (kind === "status") {
    card = statusCard(data);
  } else {
    card = ticketCard(data);
  }
  els.log.append(card);
  els.log.scrollTop = els.log.scrollHeight;
  return card;
}

// Only the newest confirmation card can be answered, and only while nothing is being sent.
// Status cards from the "Check a ticket" form are not part of the conversation with the agent
// (they don't change the draft waiting for a yes/no), so they are skipped here.
function updateConfirmButtons() {
  const cards = els.log.querySelectorAll(".action-card--confirm");
  const conversation = state.history.filter((item) => !item.lookup);
  const last = conversation[conversation.length - 1];
  const answerable = !state.busy && !voiceActive() && last?.role === "card" && last.kind === "confirm";
  cards.forEach((card, index) => {
    const active = answerable && index === cards.length - 1;
    card.querySelectorAll("button").forEach((b) => { b.disabled = !active; });
    card.classList.toggle("action-card--inactive", !active);
  });
}

function renderAll() {
  els.log.replaceChildren();
  renderMessage({ role: "assistant", text: WELCOME_TEXT, speech: WELCOME_TEXT, lang: "en", ts: Date.now() });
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
  // The text is always shown first; speaking it is an extra that may or may not work.
  const { item, message } = addMessage("assistant", data.reply, {
    speech: data.speech_text || "",
    lang: data.language,
    sources: collectSources(data.events),
  });
  for (const event of data.events || []) {
    if (event.tool === "create_support_ticket" && event.ok && event.data?.ticket_id) {
      const { ticket_id, status, category, duplicate } = event.data;
      addCard("ticket", { ticket_id, status, category, duplicate });
    } else if (event.tool === "get_ticket_status" && event.ok && event.data?.ticket) {
      addCard("status", event.data.ticket);
    }
  }
  if (data.pending_ticket) addCard("confirm", { ...data.pending_ticket, language: data.language });
  if (state.speech.enabled) speakMessage(item, message, { auto: true });
}

function voiceActive() {
  return state.voice.phase !== "idle";
}

// One place decides what is clickable: nothing can be sent while a reply is pending or the
// microphone is in use.
function refreshControls() {
  const locked = state.busy || voiceActive();
  els.send.disabled = locked;
  els.input.disabled = state.busy;
  els.chips.forEach((chip) => { chip.disabled = locked; });
  els.clear.disabled = state.busy; // clearing mid-reply would drop the answer that is on its way
  updateMicButton();
  updateConfirmButtons();
}

function setBusy(busy) {
  state.busy = busy;
  state.activityText = PROCESSING_TEXT;
  els.log.setAttribute("aria-busy", String(busy));
  if (busy) els.log.scrollTop = els.log.scrollHeight;
  updateActivity();
  refreshControls();
}

// The activity bar says what is happening right now: working on an answer (with the tool the
// server reports), or reading an answer aloud (with a Stop button). Hidden when idle.
function updateActivity() {
  const speaking = !state.busy && state.speech.item !== null;
  const kind = state.busy ? "working" : speaking ? "speaking" : null;
  els.activity.hidden = !kind;
  if (!kind) return;
  els.activity.className = `activity activity--${kind}`;
  els.activityText.textContent = kind === "working" ? state.activityText : "Speaking the answer…";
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

// ---------- actions ----------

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
}

async function submitMessage(rawText, inputMode = "text") {
  const text = rawText.trim();
  if (state.busy || voiceActive() || !text) return; // ignore empty input, double submissions, and sends mid-recording
  if (text.length > state.maxChars) {
    addMessage("system", `Your message is too long. Please keep it under ${state.maxChars} characters.`);
    return;
  }

  stopSpeaking(); // a new question makes the previous answer's audio irrelevant
  addMessage("user", text);
  els.input.value = "";
  state.inputMode = "text";
  hideVoicePanel();
  autoGrow();
  setBusy(true);

  try {
    const data = await sendChat(state.sessionId, text, inputMode, { onTool: showToolActivity });
    showResult(data);
  } catch (err) {
    addMessage("system", err.message || "Something went wrong. Please try again.");
    if (err.code === "network_error" || err.code === "timeout") refreshHealth();
  } finally {
    setBusy(false);
    els.input.focus();
  }
}

function clearConversation() {
  if (state.busy) return;
  if (voiceActive()) cancelVoice();
  const hasMessages = state.history.some((m) => m.role === "user");
  if (hasMessages && !window.confirm("Clear this conversation?")) return;
  stopSpeaking();

  // Tell the server to forget the old conversation (best effort), then start a fresh session id.
  clearSession(state.sessionId).catch(() => { /* server unreachable: the old session expires on its own */ });
  state.history = [];
  state.sessionId = newSessionId();
  storageSet(STORAGE_KEYS.session, state.sessionId);
  saveHistory();
  renderAll();
  els.input.focus();
}

// ---------- voice input ----------

function currentEngine() {
  return chooseEngine(state.stt);
}

function updateMicButton() {
  const engine = currentEngine();
  const listening = state.voice.phase === "listening";
  els.mic.classList.toggle("mic-btn--active", listening);
  els.mic.setAttribute("aria-pressed", String(listening));
  els.mic.setAttribute("aria-label", listening ? "Stop voice input" : "Start voice input");

  if (!window.isSecureContext) {
    els.mic.disabled = true;
    els.mic.title = "Voice input only works on https:// or http://localhost.";
  } else if (!engine) {
    els.mic.disabled = true;
    els.mic.title = "Voice input isn't supported in this browser. Please use Chrome or Edge, or type.";
  } else {
    els.mic.disabled = state.busy || state.voice.phase === "processing";
    els.mic.title = listening ? "Stop and keep what you said" : "Speak your question";
  }
}

function showVoicePanel({ kind, stateText, transcript = "" }) {
  els.voicePanel.hidden = false;
  els.voicePanel.className = `voice-panel voice-panel--${kind}`; // listening | processing | info | warning | error
  els.voiceState.textContent = stateText;
  els.voiceTranscript.textContent = transcript;
  els.voiceTranscript.hidden = !transcript;
  els.voiceStop.hidden = kind !== "listening";
  els.voiceCancel.textContent = kind === "listening" || kind === "processing" ? "Cancel" : "Close";
}

function hideVoicePanel() {
  els.voicePanel.hidden = true;
}

async function startVoice() {
  const engine = currentEngine();
  if (!engine || state.busy || voiceActive()) return;
  stopSpeaking(); // otherwise the microphone would hear the answer being read out
  const language = els.voiceLang.value;
  const label = VOICE_LANGUAGES[language]?.label || "English";

  state.voice = { phase: "listening", session: null, cancelled: false };
  refreshControls();
  showVoicePanel({ kind: "listening", stateText: `Listening… speak in ${label}. I'll stop when you pause.` });

  const session = listen({
    engine,
    language,
    maxSeconds: state.maxRecordingSeconds,
    onInterim: (text) => {
      els.voiceTranscript.hidden = !text;
      els.voiceTranscript.textContent = text;
    },
    onSpeech: () => els.voicePanel.classList.add("voice-panel--hearing"),
    onProcessing: () => {
      state.voice.phase = "processing";
      refreshControls();
      showVoicePanel({ kind: "processing", stateText: "Transcribing what you said…" });
    },
  });
  state.voice.session = session;

  try {
    const result = await session.result;
    if (!state.voice.cancelled) useTranscript(result);
  } catch (err) {
    if (err.code === "aborted" || state.voice.cancelled) hideVoicePanel();
    else showVoicePanel({ kind: "error", stateText: err.message });
  } finally {
    state.voice = { phase: "idle", session: null, cancelled: false };
    refreshControls();
  }
}

function useTranscript({ text, confidence, warning }) {
  if (confidence === "none" || !text) {
    showVoicePanel({ kind: "warning", stateText: warning || "I didn't hear anything. Please try again, or type your question." });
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
    showVoicePanel({ kind: "warning", stateText: warning || "I may not have heard that correctly. Please check the text, edit it, or try again." });
  } else {
    showVoicePanel({ kind: "info", stateText: note || "Check the text in the message box, edit it if needed, then press Send." });
  }
}

function stopVoice() {
  state.voice.session?.stop();
}

function cancelVoice() {
  if (!voiceActive()) return;
  state.voice.cancelled = true;
  state.voice.session?.cancel();
  hideVoicePanel();
}

// ---------- spoken replies ----------

function speakButton(item, message) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "speak-btn";
  button.setAttribute("aria-pressed", "false");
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
  button.setAttribute("aria-pressed", String(speaking));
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

function updateSpeakToggle() {
  const on = ttsSupported && state.speech.enabled;
  els.speakToggle.disabled = !ttsSupported;
  els.speakToggle.setAttribute("aria-pressed", String(on));
  els.speakToggleLabel.textContent = on ? "Voice replies on" : "Voice replies off";
  els.speakToggle.title = !ttsSupported
    ? "This browser can't read answers aloud. Answers are still shown as text."
    : on ? "Answers are read aloud. Click to turn this off." : "Click to have answers read aloud.";
  els.speechSpeed.disabled = !ttsSupported;
}

function toggleSpokenReplies() {
  state.speech.enabled = !state.speech.enabled;
  prefSet(STORAGE_KEYS.speakReplies, state.speech.enabled ? "on" : "off");
  if (!state.speech.enabled) stopSpeaking();
  updateSpeakToggle();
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

els.mic.addEventListener("click", () => {
  if (state.voice.phase === "listening") stopVoice();
  else startVoice();
});
els.voiceStop.addEventListener("click", stopVoice);
els.voiceCancel.addEventListener("click", () => (voiceActive() ? cancelVoice() : hideVoicePanel()));
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (voiceActive()) cancelVoice();
  else if (isSpeaking()) stopSpeaking();
});
els.voiceLang.value = VOICE_LANGUAGES[prefGet(STORAGE_KEYS.voiceLang)] ? prefGet(STORAGE_KEYS.voiceLang) : "en";
els.voiceLang.addEventListener("change", () => prefSet(STORAGE_KEYS.voiceLang, els.voiceLang.value));
state.speech.enabled = prefGet(STORAGE_KEYS.speakReplies) !== "off";
state.speech.speed = SPEEDS[prefGet(STORAGE_KEYS.speechSpeed)] ? prefGet(STORAGE_KEYS.speechSpeed) : "normal";
els.speechSpeed.value = state.speech.speed;
els.speechSpeed.addEventListener("change", () => {
  state.speech.speed = els.speechSpeed.value;
  prefSet(STORAGE_KEYS.speechSpeed, state.speech.speed);
});
els.speakToggle.addEventListener("click", toggleSpokenReplies);
els.activityStop.addEventListener("click", stopSpeaking);
els.lookupForm.addEventListener("submit", lookupTicket);
els.lookupChip.addEventListener("click", openLookup);
els.clear.addEventListener("click", clearConversation);
els.chips.forEach((chip) => {
  chip.addEventListener("click", () => submitMessage(chip.dataset.example || chip.textContent));
});

// The full placeholder doesn't fit a phone's one-line message box.
if (window.matchMedia("(max-width: 560px)").matches) els.input.placeholder = "Type or tap the mic…";

loadState();
renderAll();
updateMicButton();
updateSpeakToggle();
refreshHealth();
setInterval(refreshHealth, HEALTH_INTERVAL_MS);
