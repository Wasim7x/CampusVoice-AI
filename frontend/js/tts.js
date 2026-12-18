// Spoken replies with the browser's built-in speech synthesis (Web Speech API).
// No key, no server and no cost. The server sends a "speech_text" copy of every reply that is
// already prepared for reading aloud (no markdown, links, JSON or emoji; ticket IDs spelled out),
// so this module only picks a voice, splits the text into short pieces and plays them.
//
// Browser realities handled here:
// - Voices load asynchronously and depend on the browser and operating system. Hindi voices are
//   not installed everywhere, and Devanagari read by an English voice is silence or nonsense, so
//   Hindi text without a Hindi voice is reported instead of being spoken badly.
// - Chrome can cut off a long utterance after about 15 seconds, so text is spoken in short chunks.
// - A speech engine can fail without any event, so playback that never starts counts as a failure.
// - Some browsers keep talking after a page reload, so speech is cancelled on load and on leaving.

const synth = window.speechSynthesis;
export const ttsSupported = Boolean(synth && window.SpeechSynthesisUtterance);

export const SPEEDS = { slow: 0.85, normal: 1, fast: 1.2 };
const CHUNK_CHARS = 180; // about 10–12 seconds of speech per piece
const START_TIMEOUT_MS = 8000; // online voices can take a moment to start
const RESTART_DELAY_MS = 60; // Chrome may ignore speak() called in the same tick as cancel()

// Preferred voice languages, best first. Roman-script Hinglish is read by an Indian English voice
// (closest to how it is pronounced), then a Hindi voice, then any English voice.
const VOICE_PREFERENCES = {
  hi: ["hi-in", "hi"],
  hinglish: ["en-in", "hi-in", "hi", "en"],
  en: ["en-in", "en-gb", "en-us", "en"],
};
const QUALITY_HINT = /natural|neural|online|google|premium|enhanced/i;

export class SpeechError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

const MESSAGES = {
  unsupported: "This browser can't read answers aloud. The answer is shown above.",
  "no-hindi-voice":
    "No Hindi voice is installed in this browser, so this answer is text only. Microsoft Edge includes Hindi voices; on Windows you can also add the Hindi speech pack.",
  "no-voice": "No voice for this language is available in this browser, so this answer is text only.",
  "not-allowed": "The browser blocked audio. Press Listen on the answer to hear it.",
  network: "The voice needs an internet connection. The answer is shown above.",
  failed: "Couldn't play the spoken answer. The answer is shown above.",
};
const BROWSER_ERRORS = {
  "not-allowed": "not-allowed",
  network: "network",
  "language-unavailable": "no-voice",
  "voice-unavailable": "no-voice",
};

const speechError = (code) => new SpeechError(code, MESSAGES[code] || MESSAGES.failed);

// ---------- voices ----------

let voices = [];
function refreshVoices() {
  voices = (synth.getVoices && synth.getVoices()) || [];
}

if (ttsSupported) {
  refreshVoices();
  if (synth.addEventListener) synth.addEventListener("voiceschanged", refreshVoices);
  else synth.onvoiceschanged = refreshVoices;
  synth.cancel(); // stop anything still playing from before a reload
  window.addEventListener("pagehide", () => synth.cancel());
}

/** Which kind of voice the text needs: "hi" for Devanagari, otherwise English or Hinglish. */
export function speechLanguage(text, language) {
  const devanagari = (text.match(/[\u0900-\u097F]/g) || []).length;
  const latin = (text.match(/[A-Za-z]/g) || []).length;
  if (devanagari > latin) return "hi";
  return language === "en" ? "en" : "hinglish"; // Roman script: Hinglish, or Hindi typed in Roman
}

/** Best installed voice for "hi" | "en" | "hinglish", or null when none fits. */
export function pickVoice(voiceList, kind) {
  const preferences = VOICE_PREFERENCES[kind] || VOICE_PREFERENCES.en;
  let best = null;
  let bestScore = Infinity;
  for (const voice of voiceList) {
    const tag = String(voice.lang || "").replace("_", "-").toLowerCase(); // Android reports "hi_IN"
    // "en-in" must match exactly; a bare "en" matches any English voice.
    const rank = preferences.findIndex((p) => tag === p || (!p.includes("-") && tag.startsWith(`${p}-`)));
    if (rank === -1) continue;
    const score = rank * 10 - (QUALITY_HINT.test(voice.name) ? 2 : 0) - (voice.default ? 1 : 0);
    if (score < bestScore) {
      best = voice;
      bestScore = score;
    }
  }
  return best;
}

// ---------- text ----------

/** Split text into pieces of at most `max` characters, at sentence ends, then commas, then spaces. */
export function splitIntoChunks(text, max = CHUNK_CHARS) {
  const pieces = [];
  for (const sentence of text.split(/(?<=[.!?।])\s+/)) {
    if (!sentence.trim()) continue;
    if (sentence.length <= max) pieces.push(sentence);
    else pieces.push(...splitLong(sentence, max));
  }
  const chunks = [];
  for (const piece of pieces) {
    const last = chunks[chunks.length - 1];
    if (last && last.length + 1 + piece.length <= max) chunks[chunks.length - 1] = `${last} ${piece}`;
    else chunks.push(piece);
  }
  return chunks;
}

function splitLong(sentence, max) {
  const out = [];
  for (const part of sentence.split(/(?<=[,;:])\s+/)) {
    let rest = part;
    while (rest.length > max) {
      let cut = rest.lastIndexOf(" ", max);
      if (cut <= 0) cut = max;
      out.push(rest.slice(0, cut));
      rest = rest.slice(cut).trimStart();
    }
    if (rest) out.push(rest);
  }
  return out;
}

// ---------- playback ----------

let current = null; // the playback in progress: { id, finish(outcome, error) }

/** True while something is being spoken (or, with an id, while that item is). */
export function isSpeaking(id) {
  return current !== null && (id === undefined || current.id === id);
}

export function stopSpeaking() {
  if (current) current.finish({ status: "stopped" });
  else if (ttsSupported && (synth.speaking || synth.pending)) synth.cancel();
}

/**
 * Speak `text`, replacing anything already playing.
 * Resolves { status: "done" | "stopped" | "empty" }; rejects with a SpeechError when it can't play.
 * `onStart` runs when audio actually begins.
 */
export function speak({ id, text, language = "en", rate = SPEEDS.normal, onStart } = {}) {
  const wasPlaying = current !== null || (ttsSupported && (synth.speaking || synth.pending));
  stopSpeaking();
  if (!ttsSupported) return Promise.reject(speechError("unsupported"));
  const clean = String(text || "").trim();
  if (!clean) return Promise.resolve({ status: "empty" });

  refreshVoices();
  const kind = speechLanguage(clean, language);
  const voice = pickVoice(voices, kind);
  // With no voice list at all the browser may still have a default voice, so let it try.
  if (!voice && kind === "hi" && voices.length) return Promise.reject(speechError("no-hindi-voice"));
  const chunks = splitIntoChunks(clean);

  return new Promise((resolve, reject) => {
    const utterances = []; // keep references: Chrome can drop events of garbage-collected utterances
    let index = 0;
    let started = false;
    let timer = null;
    let done = false;

    const playback = {
      id,
      finish(outcome, error) {
        if (done) return;
        done = true;
        clearTimeout(timer);
        if (current === playback) current = null;
        if (outcome?.status !== "done") synth.cancel();
        if (error) reject(error);
        else resolve(outcome);
      },
    };
    current = playback;

    const markStarted = () => {
      if (started) return;
      started = true;
      onStart?.();
    };

    const next = () => {
      if (done) return;
      if (index >= chunks.length) {
        playback.finish({ status: "done" });
        return;
      }
      const utterance = new SpeechSynthesisUtterance(chunks[index++]);
      if (voice) utterance.voice = voice;
      utterance.lang = voice?.lang || (kind === "hi" ? "hi-IN" : "en-IN");
      utterance.rate = rate;
      utterance.onstart = () => {
        clearTimeout(timer);
        markStarted();
      };
      utterance.onend = () => {
        clearTimeout(timer);
        markStarted(); // some engines skip the start event
        next();
      };
      utterance.onerror = (event) => {
        if (event.error === "interrupted" || event.error === "canceled") playback.finish({ status: "stopped" });
        else playback.finish(null, speechError(BROWSER_ERRORS[event.error] || "failed"));
      };
      utterances.push(utterance);
      clearTimeout(timer);
      timer = setTimeout(() => playback.finish(null, speechError("failed")), START_TIMEOUT_MS);
      synth.speak(utterance);
    };

    if (wasPlaying) setTimeout(next, RESTART_DELAY_MS);
    else next();
  });
}
