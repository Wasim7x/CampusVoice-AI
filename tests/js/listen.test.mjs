// Unit tests for the end of a spoken turn with the browser recognizer (frontend/js/stt.js, listen()).
// Run: node --test "tests/js/*.test.mjs"   (each test file runs in its own process)
//
// A scripted fake stands in for the Web Speech API: it reports words late, the way Chrome does, and
// can end its session by itself after a phrase. Timings are scaled down (pause 200-300 ms).
//
// The bug these cover: asked for their name, a student said "Muhammad … Wasim" and only "Muhammad"
// was sent. The turn ended when no new WORDS had arrived for the pause, but words arrive late: the
// student was already saying "Wasim" when the turn was cut.

import assert from "node:assert/strict";
import { test } from "node:test";

let starts = 0;
const sessionScripts = [];

/** Each start() plays the next script: [{ at, text, final }] steps, or { at, selfEnd: true }. */
class FakeRecognition {
  constructor() {
    this.onresult = null;
    this.onerror = null;
    this.onend = null;
    this.ended = true;
  }

  start() {
    starts += 1;
    this.ended = false;
    this.results = [];
    const script = sessionScripts.shift() || [];
    for (const step of script) {
      setTimeout(() => {
        if (this.ended) return;
        if (step.selfEnd) {
          this.end();
          return;
        }
        const res = [{ transcript: step.text, confidence: 0.9 }];
        res.isFinal = Boolean(step.final);
        this.results[step.index ?? 0] = res;
        this.onresult?.({ resultIndex: step.index ?? 0, results: this.results.slice() });
      }, step.at);
    }
  }

  stop() { setTimeout(() => this.end(), 5); }

  abort() {
    this.onerror?.({ error: "aborted" });
    setTimeout(() => this.end(), 5);
  }

  end() {
    if (this.ended) return;
    this.ended = true;
    this.onend?.({});
  }
}

globalThis.window = { isSecureContext: true, SpeechRecognition: FakeRecognition };
const { DETAIL_TIMING, CONVERSATION_TIMING, MAX_SOUND_WITHOUT_WORDS_MS, conversationTiming, holdTurnMs, listen } =
  await import("../../frontend/js/stt.js");

function reset(...scripts) {
  starts = 0;
  sessionScripts.length = 0;
  sessionScripts.push(...scripts);
}

/** "Muhammad" (final at 60 ms), a pause, then "Wasim" reported at 460 ms although said from 240 ms. */
const NAME_WITH_A_PAUSE = [
  { at: 20, text: "Muhammad" },
  { at: 60, text: "Muhammad", final: true },
  { at: 460, index: 1, text: "Wasim" },
  { at: 500, index: 1, text: "Wasim", final: true },
];

/** The microphone hears the student from 0-60 ms and again from 240-500 ms. */
function studentTalking(startedAt) {
  return () => {
    const t = performance.now() - startedAt;
    if (t <= 60) return startedAt + t;
    if (t < 240) return startedAt + 60;
    return startedAt + Math.min(t, 500);
  };
}

test("without a level meter, the turn ends while the recognizer is still catching up (the old behaviour)", async () => {
  reset(NAME_WITH_A_PAUSE);
  const result = await listen({ engine: "browser", language: "en", pauseMs: 200, noSpeechMs: 5000 }).result;
  assert.equal(result.text, "Muhammad", "only the first name: the student was already saying the second");
});

test("with the microphone still hearing the student, the pause doesn't end the turn: the whole name is sent", async () => {
  reset(NAME_WITH_A_PAUSE);
  const startedAt = performance.now();
  const result = await listen({
    engine: "browser", language: "en", pauseMs: 200, noSpeechMs: 5000, voiceActivity: studentTalking(startedAt),
  }).result;
  assert.equal(result.text, "Muhammad Wasim");
  assert.equal(starts, 1);
});

test("a recognizer that ends its session by itself mid-turn is started again, and the words are kept", async () => {
  reset(
    [{ at: 20, text: "Muhammad" }, { at: 60, text: "Muhammad", final: true }, { at: 90, selfEnd: true }],
    [{ at: 80, text: "Wasim" }, { at: 120, text: "Wasim", final: true }],
  );
  const result = await listen({ engine: "browser", language: "en", pauseMs: 300, noSpeechMs: 5000 }).result;
  assert.equal(result.text, "Muhammad Wasim");
  assert.equal(starts, 2, "one restart; the normal end after the pause does not restart it");
});

test("an unfinished phrase is kept when the recognizer ends by itself before finalising it", async () => {
  reset(
    [{ at: 20, text: "my email is wasim" }, { at: 60, selfEnd: true }],
    [{ at: 60, text: "dot khan at gmail dot com", final: true }],
  );
  const result = await listen({ engine: "browser", language: "en", pauseMs: 250, noSpeechMs: 5000 }).result;
  assert.equal(result.text, "my email is wasim dot khan at gmail dot com");
});

test("a recognizer that ends before any words is not restarted: nothing was said", async () => {
  reset([{ at: 30, selfEnd: true }]);
  const result = await listen({ engine: "browser", language: "en", pauseMs: 200, noSpeechMs: 5000 }).result;
  assert.equal(result.confidence, "none");
  assert.equal(starts, 1);
});

test("a cancelled turn is still cancelled, never restarted", async () => {
  reset([{ at: 20, text: "hello" }]);
  const session = listen({ engine: "browser", language: "en", pauseMs: 2000, noSpeechMs: 5000 });
  setTimeout(() => session.cancel(), 50);
  await assert.rejects(session.result, (err) => err.code === "aborted");
  assert.equal(starts, 1);
});

// ---------- the pure rules ----------

test("holdTurnMs: only real silence ends a turn; sound without new words can't hold it for ever", () => {
  assert.equal(holdTurnMs({ sinceWordsMs: 1500, sinceVoiceMs: null, pauseMs: 1500 }), 0, "no level meter: words decide");
  assert.equal(holdTurnMs({ sinceWordsMs: 1500, sinceVoiceMs: 1600, pauseMs: 1500 }), 0, "quiet for the whole pause");
  assert.equal(holdTurnMs({ sinceWordsMs: 1500, sinceVoiceMs: 100, pauseMs: 1500 }), 1400, "still talking: wait");
  assert.equal(holdTurnMs({ sinceWordsMs: MAX_SOUND_WITHOUT_WORDS_MS, sinceVoiceMs: 0, pauseMs: 1500 }), 0,
    "a fan or a TV: no new word for 4 s ends it anyway");
  assert.equal(holdTurnMs({ sinceWordsMs: 3800, sinceVoiceMs: 0, pauseMs: 1500 }), 200, "never past that limit");
});

test("conversationTiming: a name, an email or a description gets a longer pause than other answers", () => {
  for (const expects of ["student_name", "email", "description"]) assert.deepEqual(conversationTiming(expects), DETAIL_TIMING, expects);
  for (const expects of [null, undefined, "category", "confirmation"]) {
    assert.deepEqual(conversationTiming(expects), CONVERSATION_TIMING, String(expects));
  }
  assert.ok(DETAIL_TIMING.pauseMs > CONVERSATION_TIMING.pauseMs);
  assert.ok(DETAIL_TIMING.noSpeechMs > CONVERSATION_TIMING.noSpeechMs);
});
