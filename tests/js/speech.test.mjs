// Unit tests for the language-aware speech helpers (frontend/js/stt.js and frontend/js/tts.js):
// which recognition language to listen with, and which voice reads which reply.

import assert from "node:assert/strict";
import { test } from "node:test";

import { CONVERSATION_TIMING, VOICE_LANGUAGES, resolveRecognitionLanguage, voiceError } from "../../frontend/js/stt.js";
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
