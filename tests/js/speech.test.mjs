// Unit tests for the language-aware speech helpers (frontend/js/stt.js and frontend/js/tts.js):
// which recognition language to listen with, and which voice reads which reply.

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  CONVERSATION_TIMING, UNFINISHED_EXTRA_MS, VOICE_LANGUAGES, joinTranscript, looksUnfinished, nextNoiseFloor,
  resolveRecognitionLanguage, speechThreshold, turnPauseMs, voiceError,
} from "../../frontend/js/stt.js";
import { pickVoice, speechLanguage, splitIntoChunks } from "../../frontend/js/tts.js";

// ---------- recognition language ----------

test("auto mode: the browser recognizer follows the conversation language", () => {
  assert.equal(resolveRecognitionLanguage({ conversationLanguage: null }), "en", "a new conversation starts in en-IN");
  assert.equal(resolveRecognitionLanguage({ conversationLanguage: "en" }), "en");
  assert.equal(resolveRecognitionLanguage({ conversationLanguage: "hi" }), "hi", "after Hindi, listen in hi-IN");
  assert.equal(resolveRecognitionLanguage({ conversationLanguage: "hinglish" }), "hinglish");
});

test("auto mode with server recognition (Whisper) detects the language from the audio", () => {
  assert.equal(resolveRecognitionLanguage({ engine: "server", conversationLanguage: "hi" }), "auto");
  assert.equal(resolveRecognitionLanguage({ engine: "server" }), "auto");
});

test("the optional Settings override always wins", () => {
  assert.equal(resolveRecognitionLanguage({ override: "hi", conversationLanguage: "en" }), "hi");
  assert.equal(resolveRecognitionLanguage({ override: "en", conversationLanguage: "hi", engine: "server" }), "en");
  assert.equal(resolveRecognitionLanguage({ override: "nonsense", conversationLanguage: "hi" }), "hi", "unknown values fall back to auto");
});

test("recognizer tags: Hindi uses hi-IN; English and Hinglish use en-IN (Roman letters)", () => {
  assert.equal(VOICE_LANGUAGES.hi.bcp47, "hi-IN");
  assert.equal(VOICE_LANGUAGES.en.bcp47, "en-IN");
  assert.equal(VOICE_LANGUAGES.hinglish.bcp47, "en-IN");
  assert.ok(VOICE_LANGUAGES.auto);
});

test("conversation timing is shorter than dictation, so replies feel like a conversation", () => {
  assert.ok(CONVERSATION_TIMING.pauseMs <= 2000);
  assert.ok(CONVERSATION_TIMING.noSpeechMs > CONVERSATION_TIMING.pauseMs);
});

test("microphone errors carry a code and a message a student can act on", () => {
  const denied = voiceError("permission-denied");
  assert.equal(denied.code, "permission-denied");
  assert.match(denied.message, /Allow the microphone/);
  assert.match(voiceError("something-new").message, /try again/i, "unknown codes get the generic message");
});

// ---------- which voice reads the reply ----------

const VOICES = [
  { name: "Microsoft David - English (United States)", lang: "en-US" },
  { name: "Microsoft Ravi - English (India)", lang: "en-IN" },
  { name: "Microsoft Heera - English (India)", lang: "en-IN" },
  { name: "Microsoft Kalpana - Hindi (India)", lang: "hi-IN" },
  { name: "Microsoft Hemant - Hindi (India)", lang: "hi-IN" },
];

test("speechLanguage: Devanagari needs a Hindi voice; Roman text an English/Hinglish one", () => {
  assert.equal(speechLanguage("आपका टिकट बन गया है।", "hi"), "hi");
  assert.equal(speechLanguage("Your ticket is created.", "en"), "en");
  assert.equal(speechLanguage("Aapka ticket ban gaya hai.", "hinglish"), "hinglish");
  assert.equal(speechLanguage("Aapka ticket ban gaya hai.", "hi"), "hinglish", "Hindi typed in Roman letters");
  assert.equal(speechLanguage("Ticket CC-7K4M2Q बन गया है और जल्द ही अपडेट मिलेगा।", "hi"), "hi");
});

test("pickVoice: an Indian voice first, and Mira keeps a female voice in each language", () => {
  assert.equal(pickVoice(VOICES, "en").name, "Microsoft Heera - English (India)");
  assert.equal(pickVoice(VOICES, "hi").name, "Microsoft Kalpana - Hindi (India)");
  assert.equal(pickVoice(VOICES, "hinglish").name, "Microsoft Heera - English (India)", "Hinglish is read by an Indian English voice");
});

test("pickVoice: language beats persona and quality", () => {
  const voices = [
    { name: "Google US English Female Natural", lang: "en-US" },
    { name: "Microsoft Ravi - English (India)", lang: "en-IN" },
  ];
  assert.equal(pickVoice(voices, "en").name, "Microsoft Ravi - English (India)");
});

test("pickVoice: no Hindi voice installed -> null (the app shows a notice instead of reading Hindi badly)", () => {
  const englishOnly = VOICES.filter((v) => !v.lang.startsWith("hi"));
  assert.equal(pickVoice(englishOnly, "hi"), null);
  assert.equal(pickVoice([], "en"), null);
});

test("pickVoice: Android-style language tags (hi_IN) are understood", () => {
  assert.equal(pickVoice([{ name: "Hindi", lang: "hi_IN" }], "hi").name, "Hindi");
});

test("long replies are spoken in short pieces, split at sentence ends (including the Hindi danda)", () => {
  const hindi = "पहला वाक्य है। दूसरा वाक्य है। तीसरा वाक्य है।";
  assert.deepEqual(splitIntoChunks(hindi, 20), ["पहला वाक्य है।", "दूसरा वाक्य है।", "तीसरा वाक्य है।"]);
  const long = `${"word ".repeat(100)}end.`;
  for (const chunk of splitIntoChunks(long, 60)) assert.ok(chunk.length <= 60);
  assert.equal(splitIntoChunks(long, 60).join(" ").replace(/\s+/g, " "), long.trim().replace(/\s+/g, " "), "nothing is lost");
});

// ---------- keeping the whole sentence ----------

test("a pause after a word that leaves the sentence open waits longer before the turn is sent", () => {
  for (const text of ["I want to know about", "Mujhe 2027 batch ke", "my email is", "internships for the", "um", "मुझे इंटर्नशिप के"]) {
    assert.equal(looksUnfinished(text), true, text);
    assert.equal(turnPauseMs(text, 1500), 1500 + UNFINISHED_EXTRA_MS, text);
  }
  for (const text of ["I want to know about computer vision internships", "yes", "the first one", "I can't log in",
    "haan bana do", "what is the deadline?", "Tell me about it.", ""]) {
    assert.equal(looksUnfinished(text), false, text);
    assert.equal(turnPauseMs(text, 1500), 1500, text);
  }
});

test("words still being recognised when the turn ends are kept, not dropped", () => {
  assert.equal(joinTranscript("I want to know about ", "computer vision internships"),
    "I want to know about computer vision internships");
  assert.equal(joinTranscript("", "hello"), "hello");
  assert.equal(joinTranscript("hello there ", ""), "hello there");
});

test("silence is measured against the room's noise: steady noise doesn't keep the recording open", () => {
  // Quiet room: the threshold stays at the original 0.02.
  let floor = null;
  for (const rms of [0.004, 0.2, 0.003, 0.15, 0.004]) floor = nextNoiseFloor(floor, rms);
  assert.ok(floor < 0.01);
  assert.equal(speechThreshold(floor), 0.02);
  // A fan at ~0.03: the threshold rises above the noise (capped), so a pause is still a pause.
  floor = null;
  for (let i = 0; i < 30; i += 1) floor = nextNoiseFloor(floor, i % 3 === 0 ? 0.12 : 0.03);
  assert.ok(floor >= 0.03 && floor < 0.035, String(floor));
  assert.ok(speechThreshold(floor) > 0.03 && speechThreshold(floor) <= 0.05);
  // Starting mid-sentence doesn't fix the estimate at speech level: it falls to the gaps between words.
  floor = nextNoiseFloor(null, 0.2);
  floor = nextNoiseFloor(floor, 0.005);
  assert.equal(floor, 0.005);
});
