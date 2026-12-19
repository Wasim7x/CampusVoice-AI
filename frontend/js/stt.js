// Speech-to-text for CampusConnect.
//
// Two engines, one interface: `listen()` returns a VoiceSession whose `result` promise resolves to
// { text, confidence: "high" | "low" | "none", warning } or rejects with a VoiceError.
//
//   "browser": the browser's Web Speech API (Chrome / Edge). No key and no upload to our server.
//              In Chrome the audio is processed by Google's speech service, so it needs internet.
//   "server":  record with MediaRecorder, then upload to POST /api/stt (Groq Whisper on the server).
//              Works in any modern browser with a microphone, when the server has STT enabled.
//
// Two ways the transcript is used, both ending in the same chat pipeline:
//   - text chat (dictation): the transcript goes into the message box to be checked, then sent;
//   - voice mode (conversation.js): the turn ends after a short pause and is sent automatically.
//
// Language: Web Speech must be told a language before listening and can't detect it from audio, so
// "auto" follows the conversation (resolveRecognitionLanguage). Whisper on the server can detect the
// spoken language itself, so "auto" is passed through to it.
//
// Keeping the whole sentence:
//   - the turn ends after a pause, but a longer one when the words so far end mid-sentence
//     ("I want to know about…", "2027 batch ke…"): a breath there is not the end of a question;
//   - a turn that ends before the recognizer has finalised its last words keeps them (the
//     unfinished tail is joined on, never dropped);
//   - with Whisper, "silence" is measured against the room's own noise level, so a fan or traffic
//     doesn't keep the recording open until the time limit.

import { transcribeAudio } from "./api.js";

export const VOICE_LANGUAGES = {
  auto: { label: "Auto-detect", bcp47: "en-IN" },
  en: { label: "English", bcp47: "en-IN" },
  hi: { label: "हिन्दी", bcp47: "hi-IN" },
  // Best effort: Hinglish has no recognizer of its own. en-IN keeps Roman letters; mixed speech
  // may come out partly wrong, which is why the transcript is editable.
  hinglish: { label: "Hinglish", bcp47: "en-IN" },
};

// Dictation waits longer for a pause (the student is composing a message to check before sending);
// voice mode uses the shorter CONVERSATION_TIMING so replies feel like a conversation.
const BROWSER_PAUSE_MS = 3500; // stop after this long without new words, once the student has spoken
const BROWSER_NO_SPEECH_MS = 10000; // stop if the recognizer has reported nothing at all by then
const SERVER_PAUSE_MS = 2500;
const SERVER_NO_SPEECH_MS = 8000; // give up if nothing louder than background noise is heard
export const CONVERSATION_TIMING = { pauseMs: 1500, noSpeechMs: 9000 };
const LEVEL_THRESHOLD = 0.02; // RMS level that counts as speech rather than silence, in a quiet room
const MAX_LEVEL_THRESHOLD = 0.05; // in a noisy room the threshold follows the noise, but never above this
const NOISE_FLOOR_RISE = 0.0005; // per 100 ms: how fast the noise estimate may rise between quiet moments
export const UNFINISHED_EXTRA_MS = 1500; // extra wait when the words so far end mid-sentence
const MIN_VOICED_FRAMES = 3; // ~0.3 s of sound before an upload is worth it
const LOW_CONFIDENCE = 0.5; // Web Speech confidence below this (when reported) is treated as "low"

export class VoiceError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "VoiceError";
    this.code = code;
  }
}

const MESSAGES = {
  "permission-denied":
    "Microphone permission is required. Allow the microphone for this site in your browser's address bar or settings, or type your question.",
  "no-microphone": "No microphone was found. Please connect one, or type your question.",
  "mic-busy": "The microphone is being used by another app. Close it and try again, or type your question.",
  network: "Speech recognition couldn't reach its service (it needs an internet connection). Please type your question.",
  "insecure-context": "Voice input only works on https:// or http://localhost. Please type your question.",
  "language-not-supported": "This browser can't recognise speech in that language. Choose another speech language in Settings, or type your question.",
  unsupported: "Voice input isn't supported in this browser. Please use Chrome or Edge, or type your question.",
  failed: "Speech recognition failed. Please try again, or type your question.",
};

export const voiceError = (code) => new VoiceError(code, MESSAGES[code] || MESSAGES.failed);

// ---------- turn-taking helpers (pure, unit-tested in tests/js/speech.test.mjs) ----------

// Words after which a spoken sentence is rarely finished, in English, Hinglish and Hindi.
const UNFINISHED_ENDINGS = new Set([
  "a", "an", "the", "and", "or", "but", "so", "because", "to", "of", "for", "about", "with", "from", "by",
  "my", "your", "our", "is", "are", "was", "were", "am", "i", "i'm", "um", "umm", "uh", "uhh", "er", "hmm",
  "ke", "ki", "ka", "ko", "se", "mein", "aur", "ya", "liye", "matlab", "jo",
  "के", "की", "का", "को", "से", "में", "और", "या", "लिए", "जो",
]);

/** True when the words so far stop mid-sentence ("…about", "…ke liye"), so a pause is probably a breath. */
export function looksUnfinished(text) {
  const clean = String(text || "").trim();
  if (!clean || /[.!?।]$/u.test(clean)) return false;
  const words = clean.toLowerCase().split(/\s+/);
  return UNFINISHED_ENDINGS.has(words[words.length - 1].replace(/[,;:]+$/u, ""));
}

/** How long a pause ends the student's turn, given what they have said so far. */
export function turnPauseMs(text, pauseMs) {
  return looksUnfinished(text) ? pauseMs + UNFINISHED_EXTRA_MS : pauseMs;
}

/** The transcript so far: finalised words plus the words still being recognised (never dropped). */
export function joinTranscript(finalText, interim) {
  return `${finalText || ""} ${interim || ""}`.replace(/\s+/g, " ").trim();
}

/** Room noise estimate: follows the quietest moments (the gaps between words), rises only slowly. */
export function nextNoiseFloor(floor, rms) {
  return floor === null || floor === undefined ? rms : Math.min(rms, floor + NOISE_FLOOR_RISE);
}

/** The level that counts as speech: 0.02 in a quiet room, up to 0.05 over steady background noise. */
export function speechThreshold(floor) {
  return Math.min(MAX_LEVEL_THRESHOLD, Math.max(LEVEL_THRESHOLD, (floor || 0) * 2));
}

const NO_SPEECH = {
  text: "",
  confidence: "none",
  warning: "I didn't hear anything. Please try again closer to the microphone, or type your question.",
};

// ---------- capability checks ----------

// Guarded so this module can also be imported by the Node unit tests (no window there).
const hasWindow = typeof window !== "undefined";
const SpeechRecognitionImpl = hasWindow ? window.SpeechRecognition || window.webkitSpeechRecognition : undefined;

export function availableEngines() {
  return {
    browser: Boolean(SpeechRecognitionImpl),
    server: Boolean(hasWindow && navigator.mediaDevices?.getUserMedia && window.MediaRecorder),
  };
}

/** Pick the engine: the server's Whisper when it is enabled and ready, otherwise the browser's. */
export function chooseEngine(sttStatus) {
  const engines = availableEngines();
  if (sttStatus?.provider === "groq_whisper" && sttStatus.ready && engines.server) return "server";
  if (engines.browser) return "browser";
  return null;
}

/**
 * Which language to listen for next.
 *   override: the optional Settings choice ("auto" or missing = automatic)
 *   conversationLanguage: the language of Mira's latest reply ("en" | "hi" | "hinglish" | null)
 * Returns "en" | "hi" | "hinglish" | "auto". Only the server engine (Whisper) can take "auto";
 * the browser engine follows the conversation: Hindi -> hi-IN, otherwise en-IN, because Hinglish
 * is Hindi spoken with English words and en-IN writes it in Roman letters, as students type it.
 */
export function resolveRecognitionLanguage({ override = "auto", conversationLanguage = null, engine = "browser" } = {}) {
  if (override && override !== "auto" && VOICE_LANGUAGES[override]) return override;
  if (engine === "server") return "auto";
  if (conversationLanguage === "hi") return "hi";
  if (conversationLanguage === "hinglish") return "hinglish";
  return "en";
}

// ---------- public entry point ----------

export function listen({
  engine, language, maxSeconds = 60, pauseMs, noSpeechMs, sessionId = null,
  onInterim = () => {}, onSpeech = () => {}, onProcessing = () => {},
}) {
  if (!window.isSecureContext) return failedSession(voiceError("insecure-context"));
  if (engine === "browser") {
    return browserSession({
      language, maxSeconds, onInterim, onSpeech,
      pauseMs: pauseMs ?? BROWSER_PAUSE_MS, noSpeechMs: noSpeechMs ?? BROWSER_NO_SPEECH_MS,
    });
  }
  if (engine === "server") {
    return serverSession({
      language, maxSeconds, onSpeech, onProcessing, sessionId,
      pauseMs: pauseMs ?? SERVER_PAUSE_MS, noSpeechMs: noSpeechMs ?? SERVER_NO_SPEECH_MS,
    });
  }
  return failedSession(voiceError("unsupported"));
}

function failedSession(error) {
  return { result: Promise.reject(error), stop() {}, cancel() {} };
}

// ---------- engine 1: Web Speech API ----------

function browserSession({ language, maxSeconds, onInterim, onSpeech, pauseMs, noSpeechMs }) {
  const recognition = new SpeechRecognitionImpl();
  recognition.lang = VOICE_LANGUAGES[language]?.bcp47 || "en-IN";
  recognition.continuous = true; // keep listening through short pauses; we stop it ourselves
  recognition.interimResults = true; // show words while the student is speaking
  recognition.maxAlternatives = 1;

  let finalText = "";
  let latestInterim = "";
  const confidences = [];
  let cancelled = false;
  let hitTimeLimit = false;
  let heardSomething = false;
  let error = null;
  let pauseTimer = null;
  let settle = () => {};
  const timers = [];

  // Ask the recognizer to finish. If it never fires "end" (it has happened), settle anyway.
  const end = () => {
    try { recognition.stop(); } catch { /* already stopped */ }
    timers.push(setTimeout(() => settle(), 2000));
  };
  timers.push(setTimeout(() => { hitTimeLimit = true; end(); }, maxSeconds * 1000));
  // Watchdog: if the recognizer reports nothing at all, don't sit on "Listening…" for a minute.
  timers.push(setTimeout(() => { if (!heardSomething) { error = error || "no-speech"; end(); } }, noSpeechMs));

  const result = new Promise((resolve, reject) => {
    let settled = false;
    settle = () => {
      if (settled) return;
      settled = true;
      clearTimeout(pauseTimer);
      timers.forEach(clearTimeout);
      if (cancelled || error === "aborted") return reject(new VoiceError("aborted", "Cancelled."));
      const text = joinTranscript(finalText, latestInterim);
      if (error && error !== "no-speech" && !text) return reject(voiceError(error));
      if (!text) return resolve(NO_SPEECH);
      const average = confidences.length ? confidences.reduce((a, b) => a + b, 0) / confidences.length : null;
      const low = average !== null && average < LOW_CONFIDENCE;
      return resolve({
        text,
        confidence: low ? "low" : "high",
        warning: low
          ? "I may not have heard that correctly. Please check the text, edit it, or try again."
          : hitTimeLimit ? `Recording stopped after ${maxSeconds} seconds. Please check the text.` : null,
        cutOffAfter: hitTimeLimit ? maxSeconds : null, // the student may not have finished
      });
    };

    recognition.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const res = event.results[i];
        if (res.isFinal) {
          finalText += `${res[0].transcript} `;
          // Chrome sometimes reports 0, meaning "unknown"; only real values count.
          if (typeof res[0].confidence === "number" && res[0].confidence > 0) confidences.push(res[0].confidence);
        } else {
          interim += res[0].transcript;
        }
      }
      latestInterim = interim;
      heardSomething = true;
      onSpeech();
      const soFar = joinTranscript(finalText, interim);
      onInterim(soFar);
      clearTimeout(pauseTimer);
      pauseTimer = setTimeout(end, turnPauseMs(soFar, pauseMs));
    };

    recognition.onerror = (event) => {
      const map = {
        "not-allowed": "permission-denied",
        "service-not-allowed": "permission-denied",
        "audio-capture": "no-microphone",
        network: "network",
        "language-not-supported": "language-not-supported",
        "no-speech": "no-speech",
        aborted: "aborted",
      };
      error = map[event.error] || "failed";
    };

    recognition.onend = () => settle();
  });

  try {
    recognition.start();
  } catch {
    timers.forEach(clearTimeout);
    return failedSession(voiceError("failed"));
  }
  return {
    result,
    stop: end, // finish and keep what was heard
    cancel: () => {
      cancelled = true;
      try { recognition.abort(); } catch { /* already stopped */ }
      timers.push(setTimeout(() => settle(), 1000));
    },
  };
}

// ---------- engine 2: record + upload to the server (Whisper) ----------

const RECORDER_TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];

function serverSession({ language, maxSeconds, onSpeech, onProcessing, pauseMs, noSpeechMs, sessionId }) {
  let stopRequested = false;
  let cancelled = false;
  let finish = () => { stopRequested = true; };

  const result = (async () => {
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (err) {
      const map = { NotAllowedError: "permission-denied", SecurityError: "permission-denied", NotFoundError: "no-microphone", OverconstrainedError: "no-microphone", NotReadableError: "mic-busy" };
      throw voiceError(map[err?.name] || "failed");
    }

    const mimeType = RECORDER_TYPES.find((t) => MediaRecorder.isTypeSupported?.(t)) || "";
    const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    const chunks = [];
    recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };

    // Watch the input level: detect silence (no upload, no wasted API call, no Whisper
    // "hallucination" on silence) and stop automatically after the student pauses.
    const audioContext = new AudioContext();
    const analyser = audioContext.createAnalyser();
    analyser.fftSize = 1024;
    audioContext.createMediaStreamSource(stream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    let voicedFrames = 0;
    let lastVoiceAt = 0;
    let noiseFloor = null;
    let hitTimeLimit = false;
    const startedAt = performance.now();

    const stopped = new Promise((resolve) => { recorder.onstop = resolve; });
    recorder.start(250);
    finish = () => { if (recorder.state === "recording") recorder.stop(); };
    if (stopRequested) finish();

    const meter = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      const rms = Math.sqrt(samples.reduce((sum, v) => sum + v * v, 0) / samples.length);
      const now = performance.now();
      noiseFloor = nextNoiseFloor(noiseFloor, rms);
      if (rms > speechThreshold(noiseFloor)) { voicedFrames += 1; lastVoiceAt = now; onSpeech(); }
      const heardSpeech = voicedFrames >= MIN_VOICED_FRAMES;
      if (now - startedAt > maxSeconds * 1000) hitTimeLimit = true;
      if ((heardSpeech && now - lastVoiceAt > pauseMs)
          || (!heardSpeech && now - startedAt > noSpeechMs)
          || hitTimeLimit) finish();
    }, 100);

    await stopped;
    clearInterval(meter);
    stream.getTracks().forEach((t) => t.stop());
    audioContext.close().catch(() => {});
    if (cancelled) throw new VoiceError("aborted", "Cancelled.");
    if (voicedFrames < MIN_VOICED_FRAMES) return NO_SPEECH;

    const blob = new Blob(chunks, { type: (recorder.mimeType || mimeType || "audio/webm").split(";")[0] });
    onProcessing();
    try {
      const transcript = await transcribeAudio(blob, language, sessionId);
      if (!hitTimeLimit) return transcript;
      return {
        ...transcript,
        warning: transcript.warning || `Recording stopped after ${maxSeconds} seconds. Please check the text.`,
        cutOffAfter: maxSeconds,
      };
    } catch (err) {
      throw new VoiceError("service", err.message || MESSAGES.failed);
    }
  })();

  return {
    result,
    stop: () => finish(),
    cancel: () => { cancelled = true; finish(); },
  };
}
