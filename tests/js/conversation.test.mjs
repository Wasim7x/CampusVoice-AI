// Unit tests for the voice conversation loop (frontend/js/conversation.js).
// Run: node --test "tests/js/*.test.mjs"   (Node 21+; also run by pytest through tests/test_frontend_js.py)
//
// The loop has no browser code: speech recognition, speech synthesis, the microphone monitor and
// the chat request are fakes here, so every turn-taking rule can be checked without a browser.

import assert from "node:assert/strict";
import { test } from "node:test";

import { VoiceConversation, heardWarning } from "../../frontend/js/conversation.js";

class FakeVoiceError extends Error {
  constructor(code, message = code) {
    super(message);
    this.code = code;
  }
}

/**
 * Builds a conversation with scripted fakes.
 *   heard: what each listen() returns, in order:
 *     "words"                  the student said this
 *     { text, confidence, cutOffAfter }
 *     { silence: true }        nothing was heard
 *     { error: "code" }        recognition failed with this code
 *     (script exhausted)       keeps listening until cancelled
 *   replies: what each send() returns (or { fail: "message" } to throw)
 */
function setup({ heard = [], replies = [], speakHolds = false, speakError = null, monitor = null, ...deps } = {}) {
  const log = { phases: [], listens: [], sent: [], spoken: [], stops: 0, cancels: 0 };
  const script = [...heard];
  const answers = [...replies];
  let speaking = null;

  const fake = {
    listen(options) {
      log.listens.push(options);
      const step = script.shift();
      let cancel;
      let stop;
      const result = new Promise((resolve, reject) => {
        cancel = () => { log.cancels += 1; reject(new FakeVoiceError("aborted")); };
        stop = () => resolve({ text: "", confidence: "none" });
        if (step === undefined) return; // keep listening until cancelled
        queueMicrotask(() => {
          if (typeof step === "string") {
            options.onSpeech();
            options.onInterim(step);
            resolve({ text: step, confidence: "high", warning: null });
          } else if (step.error) reject(new FakeVoiceError(step.error, `error: ${step.error}`));
          else if (step.silence) resolve({ text: "", confidence: "none" });
          else resolve({ confidence: "high", ...step });
        });
      });
      return { result, stop: () => stop(), cancel: () => cancel() };
    },
    async speak({ text, language, onStart }) {
      log.spoken.push({ text, language });
      if (speakError) throw speakError;
      onStart?.();
      if (!speakHolds) return { status: "done" };
      return new Promise((resolve) => { speaking = () => resolve({ status: "stopped" }); });
    },
    stopSpeaking() {
      log.stops += 1;
      speaking?.();
      speaking = null;
    },
    async send(text, info) {
      log.sent.push({ text, ...info });
      const answer = answers.shift() || { reply: `Reply to ${text}`, speechText: `Reply to ${text}`, language: "en" };
      if (answer.fail) throw new Error(answer.fail);
      return answer;
    },
    openMonitor: async () => monitor,
  };

  const conversation = new VoiceConversation({
    ...fake,
    onChange: (snapshot) => {
      if (log.phases[log.phases.length - 1] !== snapshot.phase) log.phases.push(snapshot.phase);
    },
    ...deps,
  });
  return { conversation, log };
}

/** Wait until the conversation reaches a state (the loop is asynchronous). */
async function waitUntil(predicate, what, timeoutMs = 4000) {
  const started = Date.now();
  while (!predicate()) {
    if (Date.now() - started > timeoutMs) throw new Error(`timed out waiting for ${what}`);
    await new Promise((resolve) => { setTimeout(resolve, 5); });
  }
}
const phaseIs = (conversation, phase) => () => conversation.snapshot().phase === phase;

test("a spoken turn: listen -> thinking -> speaking -> listening again, sent as voice", async () => {
  const { conversation, log } = setup({ heard: ["Any AI internships?"] });
  conversation.start();
  await waitUntil(() => log.listens.length === 2, "the second listen");

  assert.deepEqual(log.sent, [{ text: "Any AI internships?", typed: false, uncertain: false }]);
  assert.deepEqual(log.spoken, [{ text: "Reply to Any AI internships?", language: "en" }]);
  assert.deepEqual(log.phases, ["starting", "listening", "hearing", "thinking", "speaking", "listening"]);
  conversation.end();
  assert.equal(conversation.snapshot().phase, "off");
  assert.equal(log.cancels, 1, "ending voice mode closes the open recognition session");
});

test("Mira's greeting is spoken first, in English, then she listens", async () => {
  const { conversation, log } = setup();
  conversation.start({ greeting: "Hi! I'm Mira." });
  await waitUntil(phaseIs(conversation, "listening"), "listening");
  assert.deepEqual(log.spoken, [{ text: "Hi! I'm Mira.", language: "en" }]);
  assert.deepEqual(log.phases.slice(0, 3), ["starting", "greeting", "listening"]);
  conversation.end();
});

test("the greeting waits for the microphone: it is said only once the monitor is open, then listening starts", async () => {
  const order = [];
  let openMic;
  const { conversation, log } = setup({
    openMonitor: () => new Promise((resolve) => { openMic = () => { order.push("mic ready"); resolve(null); }; }),
    onGreeting: () => order.push("greeting"),
  });
  conversation.start({ greeting: "Hi! I'm Mira." });
  await new Promise((resolve) => { setTimeout(resolve, 30); });
  assert.equal(log.spoken.length, 0, "nothing is said while the microphone permission is pending");
  assert.equal(conversation.snapshot().phase, "starting");
  openMic();
  await waitUntil(phaseIs(conversation, "listening"), "listening");
  assert.deepEqual(order, ["mic ready", "greeting"]);
  assert.deepEqual(log.spoken, [{ text: "Hi! I'm Mira.", language: "en" }]);
  assert.equal(log.listens.length, 1, "listening starts after the greeting, once");
  conversation.end();
});

test("a denied microphone means no greeting and no listening; after it is allowed the greeting plays once", async () => {
  let denied = true;
  let greetings = 0;
  const { conversation, log } = setup({
    openMonitor: async () => {
      if (denied) throw new FakeVoiceError("permission-denied", "Microphone permission is required.");
      return null;
    },
    onGreeting: () => { greetings += 1; },
  });
  conversation.start({ greeting: "Hi! I'm Mira." });
  await waitUntil(phaseIs(conversation, "error"), "error");
  await new Promise((resolve) => { setTimeout(resolve, 30); });
  assert.equal(log.spoken.length, 0, "no greeting");
  assert.equal(log.listens.length, 0, "no listening");
  assert.equal(greetings, 0, "the greeting is not used up");

  denied = false; // the student allows the microphone and taps "Try again"
  conversation.resume();
  await waitUntil(phaseIs(conversation, "listening"), "listening");
  assert.deepEqual(log.spoken, [{ text: "Hi! I'm Mira.", language: "en" }]);
  assert.equal(greetings, 1);
  conversation.end();
});

test("with Mira muted, the greeting is not spoken and listening starts", async () => {
  let greetings = 0;
  const { conversation, log } = setup({ onGreeting: () => { greetings += 1; } });
  conversation.setSpeakerMuted(true);
  conversation.start({ greeting: "Hi! I'm Mira." });
  await waitUntil(phaseIs(conversation, "listening"), "listening");
  assert.equal(log.spoken.length, 0);
  assert.equal(greetings, 0, "not counted as said, so a later session can still greet");
  conversation.end();
});

test("the reply is spoken in the language the agent answered in", async () => {
  const { conversation, log } = setup({
    heard: ["मुझे प्लेसमेंट के बारे में बताओ"],
    replies: [{ reply: "ज़रूर।", speechText: "ज़रूर।", language: "hi" }],
    recognitionLanguage: () => "hi",
  });
  conversation.start();
  await waitUntil(() => log.listens.length === 2, "the second listen");
  assert.deepEqual(log.spoken, [{ text: "ज़रूर।", language: "hi" }]);
  assert.equal(log.listens[0].language, "hi", "recognition language comes from the app");
  conversation.end();
});

test("two silent rounds pause the loop instead of listening forever; a tap resumes", async () => {
  const { conversation, log } = setup({ heard: [{ silence: true }, { silence: true }] });
  conversation.start();
  await waitUntil(phaseIs(conversation, "paused"), "paused");
  assert.equal(log.listens.length, 2);
  assert.equal(log.sent.length, 0, "silence is never sent to the agent");

  conversation.resume();
  await waitUntil(() => log.listens.length === 3, "listening again after resume");
  conversation.end();
});

test("microphone permission denied stops voice mode and offers text chat", async () => {
  const { conversation, log } = setup({ heard: [{ error: "permission-denied" }] });
  conversation.start();
  await waitUntil(phaseIs(conversation, "error"), "error");
  const { notice } = conversation.snapshot();
  assert.equal(notice.kind, "error");
  assert.equal(notice.action, "text");
  await new Promise((resolve) => { setTimeout(resolve, 50); });
  assert.equal(log.listens.length, 1, "it does not keep retrying a microphone it cannot use");
  conversation.end();
});

test("permission denied when the microphone is first opened is reported before listening", async () => {
  const { conversation, log } = setup({
    openMonitor: async () => { throw new FakeVoiceError("permission-denied", "Microphone permission is required."); },
  });
  conversation.start();
  await waitUntil(phaseIs(conversation, "error"), "error");
  assert.equal(conversation.snapshot().notice.text, "Microphone permission is required.");
  assert.equal(log.listens.length, 0);
  conversation.end();
});

test("a level meter that can't open is not fatal: voice works without voice interruption", async () => {
  const { conversation, log } = setup({
    heard: ["Hello"],
    openMonitor: async () => { throw new FakeVoiceError("failed"); },
  });
  conversation.start();
  await waitUntil(() => log.listens.length === 2, "the second listen");
  assert.equal(log.sent.length, 1);
  conversation.end();
});

test("repeated recognition failures pause with the error shown", async () => {
  const { conversation, log } = setup({ heard: [{ error: "network" }, { error: "network" }] });
  conversation.start();
  await waitUntil(phaseIs(conversation, "paused"), "paused");
  assert.equal(conversation.snapshot().notice.text, "error: network");
  assert.equal(log.listens.length, 2);
  conversation.end();
});

test("a tap while Mira speaks stops her and starts listening (interruption)", async () => {
  const { conversation, log } = setup({ heard: ["Tell me about Infosys"], speakHolds: true });
  conversation.start();
  await waitUntil(phaseIs(conversation, "speaking"), "speaking");
  conversation.interrupt();
  await waitUntil(phaseIs(conversation, "listening"), "listening after the interruption");
  assert.equal(log.stops, 1);
  assert.equal(log.listens.length, 2);
  conversation.end();
});

test("the student's voice interrupts Mira when voice interruption is on", async () => {
  const monitor = { armed: null, arm(onVoice) { this.armed = onVoice; }, disarm() { this.armed = null; }, stop() {} };
  const { conversation, log } = setup({ heard: ["Hi"], speakHolds: true, monitor });
  conversation.start();
  await waitUntil(phaseIs(conversation, "speaking"), "speaking");
  assert.equal(typeof monitor.armed, "function", "the monitor is armed once Mira's audio starts");
  monitor.armed(); // the detector heard the student
  await waitUntil(phaseIs(conversation, "listening"), "listening after the voice interruption");
  assert.equal(log.stops, 1);
  assert.equal(monitor.armed, null, "disarmed after she stops");
  conversation.end();
});

test("voice interruption can be switched off (e.g. speakers without headphones)", async () => {
  const monitor = { armed: null, arm(onVoice) { this.armed = onVoice; }, disarm() {}, stop() {} };
  const { conversation } = setup({ heard: ["Hi"], speakHolds: true, monitor, interruptByVoice: () => false });
  conversation.start();
  await waitUntil(phaseIs(conversation, "speaking"), "speaking");
  assert.equal(monitor.armed, null);
  conversation.end();
});

test("a Yes/No button pressed in voice mode is sent as typed, through the same loop", async () => {
  const { conversation, log } = setup();
  conversation.start();
  await waitUntil(phaseIs(conversation, "listening"), "listening");
  assert.equal(conversation.sendText("Yes"), true);
  await waitUntil(() => log.sent.length === 1 && log.listens.length === 2, "the button message to be answered");
  assert.deepEqual(log.sent, [{ text: "Yes", typed: true, uncertain: false }]);
  assert.equal(log.spoken[0].text, "Reply to Yes");
  conversation.end();
});

test("a button message is refused while Mira is still thinking about the last one", async () => {
  let release;
  const { conversation } = setup({
    heard: ["Raise a ticket"],
    send: () => new Promise((resolve) => { release = () => resolve({ reply: "ok", speechText: "", language: "en" }); }),
  });
  conversation.start();
  await waitUntil(phaseIs(conversation, "thinking"), "thinking");
  assert.equal(conversation.sendText("Yes"), false);
  release();
  conversation.end();
});

test("muting the microphone really closes it; unmuting listens again", async () => {
  let monitorStopped = 0;
  const monitor = { arm() {}, disarm() {}, stop() { monitorStopped += 1; } };
  const { conversation, log } = setup({ monitor });
  conversation.start();
  await waitUntil(phaseIs(conversation, "listening"), "listening");
  conversation.setMicMuted(true);
  await waitUntil(phaseIs(conversation, "muted"), "muted");
  assert.equal(log.cancels, 1, "the recognition session is cancelled");
  assert.equal(monitorStopped, 1, "the level monitor releases the microphone");

  conversation.setMicMuted(false);
  await waitUntil(() => log.listens.length === 2, "listening after unmute");
  conversation.end();
});

test("with Mira's voice muted the reply stays on screen and listening continues", async () => {
  const { conversation, log } = setup({ heard: ["Hi"] });
  conversation.setSpeakerMuted(true);
  conversation.start();
  await waitUntil(() => log.listens.length === 2, "the second listen");
  assert.equal(log.spoken.length, 0);
  conversation.end();
});

test("a missing voice (e.g. no Hindi voice installed) is a notice, not a crash", async () => {
  const { conversation, log } = setup({
    heard: ["Hindi mein batao"],
    speakError: new FakeVoiceError("no-hindi-voice", "No Hindi voice is installed in this browser, so this answer is text only."),
  });
  conversation.start();
  await waitUntil(() => log.listens.length === 2, "listening after the failed speech");
  assert.match(conversation.snapshot().notice?.text || "", /No Hindi voice/);
  assert.equal(conversation.snapshot().phase, "listening");
  conversation.end();
});

test("two AI-service failures in a row pause the loop instead of cycling", async () => {
  const { conversation, log } = setup({
    heard: ["one", "two", "three"],
    replies: [{ fail: "The AI service is not responding." }, { fail: "The AI service is not responding." }],
  });
  conversation.start();
  await waitUntil(phaseIs(conversation, "paused"), "paused", 6000);
  assert.equal(log.sent.length, 2);
  assert.equal(log.listens.length, 2, "the third utterance is not taken while paused");
  assert.equal(conversation.snapshot().notice.text, "The AI service is not responding.");

  conversation.resume();
  await waitUntil(() => log.sent.length === 3, "the next turn after resume", 6000);
  conversation.end();
});

test("a failure followed by a success does not pause (the counter resets)", async () => {
  const { conversation, log } = setup({
    heard: ["one", "two", "three"],
    replies: [{ fail: "down" }, { reply: "ok", speechText: "ok", language: "en" }, { fail: "down" }],
  });
  conversation.start();
  await waitUntil(() => log.listens.length === 4, "the fourth listen", 6000);
  assert.notEqual(conversation.snapshot().phase, "paused");
  conversation.end();
});

test("in a background tab the loop pauses instead of listening", async () => {
  let visible = false;
  const { conversation, log } = setup({ canListen: () => visible });
  conversation.start();
  await waitUntil(phaseIs(conversation, "paused"), "paused");
  assert.equal(log.listens.length, 0);
  assert.match(conversation.snapshot().notice.text, /background/);

  visible = true;
  conversation.resume();
  await waitUntil(phaseIs(conversation, "listening"), "listening");
  conversation.pauseForBackground();
  assert.equal(log.cancels, 1, "going to the background cancels an open recognition session");
  conversation.end();
});

test("ending voice mode while Mira is thinking drops the late reply", async () => {
  let release;
  const { conversation, log } = setup({
    heard: ["Hi"],
    send: () => new Promise((resolve) => { release = () => resolve({ reply: "late", speechText: "late", language: "en" }); }),
  });
  conversation.start();
  await waitUntil(phaseIs(conversation, "thinking"), "thinking");
  conversation.end();
  release();
  await new Promise((resolve) => { setTimeout(resolve, 30); });
  assert.equal(conversation.snapshot().phase, "off");
  assert.equal(log.spoken.length, 0);
});

test("the time-limit notice and the low-confidence notice reach the screen", async () => {
  const { conversation } = setup({
    heard: [{ text: "I want to ask about", confidence: "high", cutOffAfter: 60 }],
    speakHolds: true,
  });
  conversation.start();
  await waitUntil(phaseIs(conversation, "speaking"), "speaking");
  assert.match(conversation.snapshot().notice?.text || "", /after 60 seconds/);
  conversation.end();
});

test("heardWarning words: none, low confidence, time limit, both", () => {
  assert.equal(heardWarning({ text: "hi", confidence: "high" }), null);
  assert.match(heardWarning({ text: "hi", confidence: "low" }), /may not have heard that clearly/);
  assert.match(heardWarning({ text: "hi", confidence: "high", cutOffAfter: 45 }), /after 45 seconds/);
  const both = heardWarning({ text: "hi", confidence: "low", cutOffAfter: 45 });
  assert.match(both, /clearly/);
  assert.match(both, /45 seconds/);
  assert.doesNotMatch(both, /edit/i, "the spoken message was already sent: nothing to edit");
});

// ---------- unsure transcripts: the agent is told, so it checks instead of guessing ----------

test("a low-confidence or cut-off transcript is sent marked as uncertain", async () => {
  const { conversation, log } = setup({
    heard: [
      { text: "computer fishing internships", confidence: "low" },
      { text: "and my email is", confidence: "high", cutOffAfter: 60 },
      "Thanks",
    ],
  });
  conversation.start();
  await waitUntil(() => log.sent.length === 3, "three turns");
  assert.deepEqual(log.sent.map((s) => s.uncertain), [true, true, false]);
  conversation.end();
});

test("after the student's voice interrupts Mira, the next turn is marked uncertain and listening starts at once", async () => {
  const monitor = { armed: null, arm(onVoice) { this.armed = onVoice; }, disarm() { this.armed = null; }, stop() {} };
  const { conversation, log } = setup({ heard: ["Hi", "meant computer vision", "ok"], speakHolds: true, monitor });
  conversation.start();
  await waitUntil(phaseIs(conversation, "speaking"), "speaking");
  monitor.armed(); // the student talked over Mira: her first words came before listening started
  await waitUntil(() => log.sent.length === 2, "the turn after the interruption");
  assert.deepEqual(log.sent.map((s) => s.uncertain), [false, true]);
  // A tap is not a voice interruption: the student starts talking afterwards, nothing is lost.
  await waitUntil(phaseIs(conversation, "speaking"), "speaking again");
  conversation.interrupt();
  await waitUntil(() => log.sent.length === 3, "the turn after a tap");
  assert.equal(log.sent[2].uncertain, false);
  conversation.end();
});

test("each listen gets what Mira's last reply asked for, and the monitor's voice activity", async () => {
  const monitor = { arm() {}, disarm() {}, stop() {}, lastVoiceAt: () => 1234 };
  const { conversation, log } = setup({
    heard: ["raise a ticket", "Muhammad Wasim", "yes"],
    replies: [
      { reply: "May I have your full name?", speechText: "May I have your full name?", language: "en", expects: "student_name" },
      { reply: "Would you like me to create this support ticket?", speechText: "Would you…", language: "en", expects: "confirmation" },
      { reply: "Done.", speechText: "Done.", language: "en" },
    ],
    monitor,
  });
  conversation.start();
  await waitUntil(() => log.listens.length === 4, "the fourth listen");
  assert.deepEqual(log.listens.map((l) => l.expects), [null, "student_name", "confirmation", null]);
  assert.equal(log.listens[0].voiceActivity(), 1234, "the monitor's last voice time reaches the recognizer");
  conversation.end();
  // A new session starts without the old expectation.
  conversation.start();
  await waitUntil(() => log.listens.length === 5, "the first listen of the new session");
  assert.equal(log.listens[4].expects, null);
  conversation.end();
});

test("without a monitor (phones) there is no voice activity: the recognizer's words decide", async () => {
  const { conversation, log } = setup({ heard: ["hello"] });
  conversation.start();
  await waitUntil(() => log.listens.length === 2, "the second listen");
  assert.equal(log.listens[0].voiceActivity, null);
  conversation.end();
});

test("a typed Yes/No button answer is never marked uncertain", async () => {
  const { conversation, log } = setup({ heard: [{ text: "hmm", confidence: "low" }] });
  conversation.start();
  await waitUntil(() => log.sent.length === 1, "the spoken turn");
  conversation.sendText("No");
  await waitUntil(() => log.sent.length === 2, "the button answer");
  assert.deepEqual(log.sent[1], { text: "No", typed: true, uncertain: false });
  conversation.end();
});

// ---------- the ticket form holds the loop (pass 6) ----------

test("while the ticket form is open nothing is heard; afterwards Mira says the result, then listens", async () => {
  const { conversation, log } = setup(); // listens until cancelled
  conversation.start();
  await waitUntil(phaseIs(conversation, "listening"), "listening");

  const notice = { kind: "info", text: "Listening is paused while the ticket form is open." };
  conversation.hold(notice);
  await waitUntil(phaseIs(conversation, "paused"), "paused");
  assert.equal(log.cancels, 1, "the open recognition session is cancelled");
  assert.deepEqual(conversation.snapshot().notice, notice);

  conversation.resume(); // a tap on the orb does not end the hold
  await new Promise((resolve) => { setTimeout(resolve, 30); });
  assert.equal(conversation.snapshot().phase, "paused");
  assert.equal(log.listens.length, 1, "no listening while the form is open");

  conversation.release({ say: { text: "Your ticket has been created. The ticket ID is C C 7 K 4 M 2 Q.", language: "en" } });
  await waitUntil(() => log.listens.length === 2, "listening again");
  assert.deepEqual(log.spoken, [{ text: "Your ticket has been created. The ticket ID is C C 7 K 4 M 2 Q.", language: "en" }]);
  assert.equal(conversation.snapshot().notice, null);
  assert.deepEqual(log.sent, [], "nothing was sent to the agent");
  conversation.end();
});

test("a form opened by Mira's reply: she finishes speaking, then the loop waits for the form", async () => {
  let release;
  const { conversation, log } = setup({
    heard: ["form please"],
    send: async (text, info) => {
      log.sent.push({ text, ...info });
      conversation.hold({ kind: "info", text: "Paused for the form." }); // as app.js does when ticket_form arrives
      release = () => conversation.release();
      return { reply: "The form is open.", speechText: "The form is open.", language: "en" };
    },
  });
  conversation.start();
  await waitUntil(phaseIs(conversation, "paused"), "paused after the reply");
  assert.deepEqual(log.spoken, [{ text: "The form is open.", language: "en" }], "the reply was still spoken");
  assert.equal(log.listens.length, 1);
  release();
  await waitUntil(() => log.listens.length === 2, "listening after the form closed");
  conversation.end();
});

test("hold and release do nothing outside voice mode, and ending voice mode forgets a hold", async () => {
  const { conversation, log } = setup();
  conversation.hold({ kind: "info", text: "x" });
  conversation.release({ say: { text: "never said", language: "en" } });
  assert.equal(conversation.held, null);

  conversation.start();
  await waitUntil(phaseIs(conversation, "listening"), "listening");
  conversation.hold(null);
  await waitUntil(phaseIs(conversation, "paused"), "paused");
  conversation.end();
  conversation.start();
  await waitUntil(() => log.listens.length === 2, "listening in the new session");
  assert.deepEqual(log.spoken, []);
  conversation.end();
});
