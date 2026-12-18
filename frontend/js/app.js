// CampusConnect UI controller.
// Responsibilities: render the conversation, send messages, show server status, clear the chat.
// Messages are inserted with textContent (never innerHTML), so text typed by a student cannot
// inject HTML or scripts into the page.

import { clearSession, getHealth, sendChat } from "./api.js";

const STORAGE_KEYS = { session: "cc.sessionId", history: "cc.history" };
const MAX_STORED_MESSAGES = 100;
const HEALTH_INTERVAL_MS = 30000;
const WELCOME_TEXT =
  "Hi! I'm CampusConnect, your campus helpdesk assistant. Ask me about placement opportunities, " +
  "eligibility, or placement FAQs, or tell me about an issue and I'll help you raise a support ticket. " +
  "You can type in English, Hindi or Hinglish.";

const els = {
  log: document.getElementById("chat-log"),
  typing: document.getElementById("typing"),
  form: document.getElementById("composer"),
  input: document.getElementById("message-input"),
  send: document.getElementById("send-btn"),
  clear: document.getElementById("clear-btn"),
  status: document.getElementById("status-pill"),
  statusLabel: document.querySelector("#status-pill .status-label"),
  statusDetail: document.querySelector("#status-pill .status-detail"),
  chips: Array.from(document.querySelectorAll(".chip")),
};

const state = {
  sessionId: null,
  history: [], // [{ role: "user" | "assistant" | "system", text, ts }]
  busy: false,
  maxChars: Number(els.input.maxLength) || 1000,
};

// ---------- storage (sessionStorage can throw in some privacy modes) ----------

function storageGet(key) {
  try { return sessionStorage.getItem(key); } catch { return null; }
}

function storageSet(key, value) {
  try { sessionStorage.setItem(key, value); } catch { /* history just won't survive a refresh */ }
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

function renderMessage({ role, text, ts }) {
  const item = document.createElement("article");
  item.className = `msg msg--${role}`;

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  bubble.textContent = text;

  const meta = document.createElement("div");
  meta.className = "msg-meta";
  const who = { user: "You", assistant: "CampusConnect", system: "Notice" }[role] || role;
  meta.textContent = `${who} · ${formatTime(ts)}`;

  item.append(bubble, meta);
  els.log.append(item);
  els.log.scrollTop = els.log.scrollHeight;
}

function renderAll() {
  els.log.replaceChildren();
  renderMessage({ role: "assistant", text: WELCOME_TEXT, ts: Date.now() });
  state.history.forEach(renderMessage);
}

function addMessage(role, text) {
  const message = { role, text, ts: Date.now() };
  state.history.push(message);
  saveHistory();
  renderMessage(message);
}

function setBusy(busy) {
  state.busy = busy;
  els.send.disabled = busy;
  els.input.disabled = busy;
  els.chips.forEach((chip) => { chip.disabled = busy; });
  els.typing.hidden = !busy;
  els.log.setAttribute("aria-busy", String(busy));
  if (busy) els.log.scrollTop = els.log.scrollHeight;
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
  } catch {
    setStatus("offline", "Server offline");
  }
}

async function submitMessage(rawText) {
  const text = rawText.trim();
  if (state.busy || !text) return; // ignore empty input and double submissions
  if (text.length > state.maxChars) {
    addMessage("system", `Your message is too long. Please keep it under ${state.maxChars} characters.`);
    return;
  }

  addMessage("user", text);
  els.input.value = "";
  autoGrow();
  setBusy(true);

  try {
    const data = await sendChat(state.sessionId, text);
    addMessage("assistant", data.reply);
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
  const hasMessages = state.history.some((m) => m.role === "user");
  if (hasMessages && !window.confirm("Clear this conversation?")) return;

  // Tell the server to forget the old conversation (best effort), then start a fresh session id.
  clearSession(state.sessionId).catch(() => { /* server unreachable: the old session expires on its own */ });
  state.history = [];
  state.sessionId = newSessionId();
  storageSet(STORAGE_KEYS.session, state.sessionId);
  saveHistory();
  renderAll();
  els.input.focus();
}

// ---------- wiring ----------

els.form.addEventListener("submit", (event) => {
  event.preventDefault();
  submitMessage(els.input.value);
});

els.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    submitMessage(els.input.value);
  }
});

els.input.addEventListener("input", autoGrow);
els.clear.addEventListener("click", clearConversation);
els.chips.forEach((chip) => {
  chip.addEventListener("click", () => submitMessage(chip.dataset.example || chip.textContent));
});

loadState();
renderAll();
refreshHealth();
setInterval(refreshHealth, HEALTH_INTERVAL_MS);
