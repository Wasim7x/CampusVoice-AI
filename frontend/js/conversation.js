// Mira's hands-free voice conversation: listen -> think -> speak -> listen again.
//
// This module is the "turn-taking brain" only. It has no DOM code and no browser APIs: speech
// recognition, speech synthesis, the microphone monitor and the chat request are all passed in.
// That keeps one clear responsibility here and lets the logic be unit-tested with fakes
// (tests/js/conversation.test.mjs).
//
// Phases (snapshot().phase):
//   off        voice mode is not running
//   starting   getting the microphone ready (the browser may be asking for permission)
//   greeting   Mira is speaking her welcome
//   listening  waiting for the student to speak
//   hearing    the student is speaking (words or sound detected)
//   thinking   the student's words were sent; waiting for the shared agent's reply
//   speaking   Mira is reading her reply aloud
//   paused     nothing was heard for a while, the AI service kept failing, or the page went to the
//              background: waiting for a tap, so the mic is never left running unattended
//   muted      the student muted their microphone
//   error      voice can't work (e.g. microphone permission denied): text chat is offered
//
// Turn detection: the recognizer ends a turn after a short pause (passed in as listen options), so
// the student never presses Send. Each listen also gets what Mira's last reply asked for (`expects`,
// from the server: a ticket detail or a confirmation), so a name or an email said slowly, in parts,
// gets a longer pause, and the microphone monitor's voice activity, so a student who is still
// talking isn't cut off while the recognizer catches up. Interruption: while Mira speaks, a tap or (optionally) the
// student's voice, detected by the microphone monitor, stops her and starts listening.
// There is no separate voice agent: send() goes through the same chat request as typed text.
//
// Unsure transcripts: a turn is sent with `uncertain: true` when the recognizer reported low
// confidence, the recording hit its time limit, or the student interrupted Mira by voice (their
// first words were spoken before listening could start). The agent then checks names, emails and
// other key details with the student instead of answering on a guess.

/** Errors after which listening again would fail the same way: stop and explain instead. */
export const FATAL_LISTEN_ERRORS = new Set([
  "permission-denied", "no-microphone", "mic-busy", "insecure-context", "unsupported", "language-not-supported",
]);

const RETRY_DELAY_MS = 700;
const AFTER_SPEECH_DELAY_MS = 150; // let the speaker go quiet before the recognizer starts

const delay = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

/**
 * What the student should know about how they were heard. Worded for a spoken conversation: the
 * message has already been sent, so there is no text to "check and edit" as in dictation.
 */
export function heardWarning(result) {
  const notes = [];
  if (result.confidence === "low") {
    notes.push("I may not have heard that clearly. If my answer doesn't fit, please say it again.");
  }
  if (result.cutOffAfter) {
    notes.push(`I stop listening after ${result.cutOffAfter} seconds, so the end of what you said may be missing. Tell me the rest after my reply.`);
  }
  return notes.length ? notes.join(" ") : null;
}

export class VoiceConversation {
  /**
   * @param {object} deps
   * @param {(opts: object) => {result: Promise, stop: Function, cancel: Function}} deps.listen
   * @param {(opts: object) => Promise<{status: string}>} deps.speak  rejects with {code, message}
   * @param {() => void} deps.stopSpeaking
   * @param {(text: string, info: {typed: boolean}) => Promise<{reply: string, speechText: string, language: string, expects?: string|null, meta?: any}>} deps.send
   * @param {() => string} [deps.recognitionLanguage]  language for the next listen ("en" | "hi" | "hinglish" | "auto")
   * @param {() => Promise<object|null>} [deps.openMonitor]  microphone monitor {arm(onVoice), disarm(), lastVoiceAt(), stop()};
   *   it also gets microphone permission, and rejects with {code} when the microphone can't be used
   * @param {() => boolean} [deps.interruptByVoice]
   * @param {() => boolean} [deps.canListen]  false while the page is in the background
   * @param {(snapshot: object) => void} [deps.onChange]
   * @param {() => void} [deps.onGreeting]  the greeting is starting (the microphone is ready by then)
   */
  constructor(deps) {
    this.deps = {
      recognitionLanguage: () => "en",
      openMonitor: async () => null,
      interruptByVoice: () => true,
      canListen: () => true,
      onChange: () => {},
      onGreeting: () => {},
      maxSilentRounds: 2,
      maxErrorRounds: 2,
      maxSendFailures: 2,
      ...deps,
    };
    this.state = {
      phase: "off",
      caption: "", // what is being said right now
      captionRole: null, // "user" | "assistant"
      detail: "", // e.g. "Searching placement records…" while thinking
      notice: null, // { kind: "warning" | "error", text, action?: "text" | "retry" }
      micMuted: false,
      speakerMuted: false,
    };
    this.run = 0; // bumped on start/end, so async work from an old run stops quietly
    this.listenSession = null;
    this.monitor = null;
    this.wake = null;
    this.pendingText = null;
    this.sendFailures = 0;
    this.voiceInterrupted = false; // the student's voice stopped Mira: their first words may be missing
    this.expects = null; // what Mira's last reply asked for (server's `expects`), for the next listen
    this.held = null; // { notice } while something else on the page has the student's attention (the ticket form)
    this.pendingSpeech = null; // { text, language }: said once the hold ends (e.g. the new ticket's ID)
  }

  snapshot() {
    return { ...this.state };
  }

  get active() {
    return this.state.phase !== "off";
  }

  set(patch) {
    Object.assign(this.state, patch);
    this.deps.onChange(this.snapshot());
  }

  // ---------- controls ----------

  /** Start voice mode. With `greeting`, Mira says it first (interruptible), then listens. */
  start({ greeting = null } = {}) {
    if (this.active) return;
    const run = ++this.run;
    this.expects = null;
    this.held = null;
    this.pendingSpeech = null;
    this.set({ phase: "starting", caption: "", captionRole: null, detail: "", notice: null });
    this.loop(run, greeting).catch((err) => {
      if (run !== this.run) return;
      this.set({ phase: "error", notice: { kind: "error", text: err?.message || "Voice mode stopped unexpectedly.", action: "text" } });
    });
  }

  /** Stop everything: microphone, speech, pending work. History is untouched. */
  end() {
    this.run += 1;
    this.pendingText = null;
    this.held = null;
    this.pendingSpeech = null;
    this.cancelListening();
    this.closeMonitor();
    this.deps.stopSpeaking();
    this.wakeUp();
    this.set({ phase: "off", caption: "", captionRole: null, detail: "", notice: null });
  }

  /** Stop Mira mid-sentence and listen to the student instead. */
  interrupt() {
    if (this.state.phase === "speaking" || this.state.phase === "greeting") this.deps.stopSpeaking();
  }

  /** End the student's turn now (instead of waiting for a pause) and send what was heard. */
  finishTurn() {
    if (this.state.phase === "listening" || this.state.phase === "hearing") this.listenSession?.stop();
  }

  /** Continue after a pause or an error. */
  resume() {
    if (this.state.phase === "paused" || this.state.phase === "error") {
      this.sendFailures = 0;
      this.set({ notice: null });
      this.wakeUp();
    }
  }

  setMicMuted(muted) {
    if (this.state.micMuted === muted) return;
    this.set({ micMuted: muted });
    if (!this.active) return;
    if (muted) {
      this.cancelListening();
      this.closeMonitor(); // muted means the microphone is really off, not just ignored
    } else if (this.state.phase === "muted") {
      this.wakeUp();
    }
  }

  setSpeakerMuted(muted) {
    if (this.state.speakerMuted === muted) return;
    this.set({ speakerMuted: muted });
    if (muted) this.interrupt();
  }

  /** The page went to the background: stop listening (Mira may finish her sentence), then pause. */
  pauseForBackground() {
    if (this.state.phase === "listening" || this.state.phase === "hearing") this.cancelListening();
  }

  /**
   * Stop listening while the student uses something else on the page (the ticket form): the
   * microphone must not pick up what they say to someone nearby, or the keyboard, as an answer.
   * Mira may finish her sentence. Nothing is heard or sent until release().
   */
  hold(notice = null) {
    if (!this.active) return;
    this.held = { notice };
    if (this.state.phase === "listening" || this.state.phase === "hearing") this.cancelListening();
    else if (this.state.phase === "paused") this.set({ notice });
  }

  /** End a hold. `say` ({ text, language }) is spoken first, e.g. "Your ticket has been created…". */
  release({ say = null, notice = null } = {}) {
    if (!this.held) return;
    this.held = null;
    this.pendingSpeech = say;
    this.set({ notice });
    this.wakeUp();
  }

  /** Show what the agent is doing while thinking ("Searching placement records…"). */
  setDetail(detail) {
    if (this.state.phase === "thinking") this.set({ detail });
  }

  /**
   * Send a message that was not spoken, e.g. the Yes / No button of a ticket confirmation card.
   * It goes through the same loop, so the reply is spoken and listening continues afterwards.
   * Returns false when it can't be sent right now (Mira is still thinking about the last message).
   */
  sendText(text) {
    if (!this.active || this.state.phase === "thinking" || !String(text || "").trim()) return false;
    this.pendingText = { text: String(text).trim(), typed: true };
    if (this.state.phase === "speaking" || this.state.phase === "greeting") this.deps.stopSpeaking();
    else if (this.state.phase === "listening" || this.state.phase === "hearing") this.cancelListening();
    else this.wakeUp();
    return true;
  }

  // ---------- the loop ----------

  async loop(run, greeting) {
    // The microphone first: until it is allowed and ready Mira says nothing (a denied microphone
    // shows the error instead). Then the greeting, then listening.
    if (!(await this.ensureMonitor(run))) return;
    if (greeting && !this.state.speakerMuted && run === this.run) {
      this.deps.onGreeting();
      await this.say(run, { text: greeting, language: "en", phase: "greeting" });
    }

    let silentRounds = 0;
    let errorRounds = 0;
    while (run === this.run) {
      if (this.pendingText) {
        const { text, typed } = this.pendingText;
        this.pendingText = null;
        await this.respond(run, text, null, typed);
        continue;
      }
      if (this.held) {
        this.set({ phase: "paused", caption: "", captionRole: null, detail: "", notice: this.held.notice });
        await this.waitForWake();
        continue;
      }
      if (this.pendingSpeech) {
        const { text, language } = this.pendingSpeech;
        this.pendingSpeech = null;
        this.set({ caption: text, captionRole: "assistant", detail: "" });
        if (!this.state.speakerMuted) await this.say(run, { text, language, phase: "speaking" });
        continue;
      }
      if (this.state.micMuted) {
        this.set({ phase: "muted", caption: "", captionRole: null });
        await this.waitForWake();
        if (run === this.run && !this.state.micMuted && !(await this.ensureMonitor(run))) return;
        continue;
      }

      if (!this.deps.canListen()) {
        this.set({ phase: "paused", notice: { kind: "warning", text: "Paused while the page was in the background. Tap the circle to continue." } });
        await this.waitForWake();
        continue;
      }
      if (this.sendFailures >= this.deps.maxSendFailures) {
        this.sendFailures = 0;
        this.set({ phase: "paused" }); // the notice from the last failure stays visible
        await this.waitForWake();
        continue;
      }

      this.set({ phase: "listening", caption: "", captionRole: null, detail: "" });
      const heard = await this.hear(run);
      if (run !== this.run) return;
      if (heard.aborted) continue; // muted, or a button message arrived: the loop decides what's next

      if (heard.error) {
        if (heard.fatal) {
          this.set({ phase: "error", notice: { kind: "error", text: heard.message, action: "text" } });
          await this.waitForWake();
          if (run === this.run && !(await this.ensureMonitor(run))) return;
          continue;
        }
        errorRounds += 1;
        this.set({ notice: { kind: "warning", text: heard.message } });
        if (errorRounds >= this.deps.maxErrorRounds) {
          errorRounds = 0;
          this.set({ phase: "paused" });
          await this.waitForWake();
        } else {
          await delay(RETRY_DELAY_MS);
        }
        continue;
      }
      errorRounds = 0;

      if (heard.silent) {
        silentRounds += 1;
        if (silentRounds >= this.deps.maxSilentRounds) {
          silentRounds = 0;
          this.set({ phase: "paused", caption: "", captionRole: null });
          await this.waitForWake();
        }
        continue;
      }
      silentRounds = 0;
      await this.respond(run, heard.text, heard.warning, false, heard.uncertain);
    }
  }

  hear(run) {
    const afterInterruption = this.voiceInterrupted;
    this.voiceInterrupted = false;
    const monitor = this.monitor;
    const session = this.deps.listen({
      language: this.deps.recognitionLanguage(),
      expects: this.expects,
      voiceActivity: monitor?.lastVoiceAt ? () => monitor.lastVoiceAt() : null,
      onInterim: (text) => {
        if (run === this.run && text) this.set({ phase: "hearing", caption: text, captionRole: "user" });
      },
      onSpeech: () => {
        if (run === this.run && this.state.phase === "listening") this.set({ phase: "hearing" });
      },
      onProcessing: () => {
        if (run === this.run) this.set({ phase: "thinking", detail: "Transcribing what you said…" });
      },
    });
    this.listenSession = session;
    return session.result.then(
      (result) => (!result || result.confidence === "none" || !result.text
        ? { silent: true }
        : {
          text: result.text,
          warning: heardWarning(result),
          uncertain: result.confidence === "low" || Boolean(result.cutOffAfter) || afterInterruption,
        }),
      (err) => (err?.code === "aborted"
        ? { aborted: true }
        : { error: true, fatal: FATAL_LISTEN_ERRORS.has(err?.code), message: err?.message || "Speech recognition failed." }),
    ).finally(() => {
      if (this.listenSession === session) this.listenSession = null;
    });
  }

  async respond(run, text, warning = null, typed = false, uncertain = false) {
    this.set({
      phase: "thinking", caption: text, captionRole: "user", detail: "",
      notice: warning ? { kind: "warning", text: warning } : null,
    });
    let reply;
    try {
      reply = await this.deps.send(text, { typed, uncertain: !typed && uncertain });
    } catch (err) {
      if (run !== this.run) return;
      // After repeated failures (AI service down, server offline) the loop pauses instead of
      // asking the student to keep talking into a conversation that can't answer.
      this.sendFailures += 1;
      this.set({ notice: { kind: "error", text: err?.message || "Mira couldn't answer just now. Please try again." } });
      await delay(RETRY_DELAY_MS);
      return;
    }
    if (run !== this.run || !reply) return;
    this.sendFailures = 0;
    this.expects = reply.expects || null;
    this.set({ caption: reply.reply, captionRole: "assistant", detail: "" });
    if (!reply.speechText || this.state.speakerMuted) return;
    await this.say(run, { text: reply.speechText, language: reply.language, phase: "speaking", meta: reply.meta });
  }

  async say(run, { text, language, phase, meta }) {
    if (run !== this.run) return;
    this.voiceInterrupted = false;
    this.set({ phase });
    const canInterrupt = this.deps.interruptByVoice();
    let armed = false;
    // Voice interruption is armed when Mira's audio actually starts (online voices can take a
    // moment), so the monitor calibrates on her real echo rather than on silence.
    const onStart = () => {
      if (!canInterrupt || armed || !this.monitor || run !== this.run) return;
      armed = true;
      this.monitor.arm(() => {
        if (run !== this.run) return;
        this.voiceInterrupted = true;
        this.interrupt();
      });
    };
    try {
      await this.deps.speak({ text, language, meta, onStart });
    } catch (err) {
      // No voice for this language, audio blocked, engine failure: the text is on screen, keep going.
      if (run === this.run) this.set({ notice: { kind: "warning", text: err?.message || "Couldn't play Mira's voice. Her reply is on screen." } });
    } finally {
      if (armed) this.monitor?.disarm();
    }
    // After a voice interruption the student is already talking: listen at once.
    if (!this.voiceInterrupted) await delay(AFTER_SPEECH_DELAY_MS);
  }

  // ---------- helpers ----------

  /** Open the microphone monitor once per run (it also asks for microphone permission up front).
   *  Returns false when the run ended or voice can't work at all. */
  async ensureMonitor(run) {
    if (this.monitor || this.state.micMuted) return run === this.run;
    let monitor = null;
    try {
      monitor = await this.deps.openMonitor();
    } catch (err) {
      if (run !== this.run) return false;
      if (FATAL_LISTEN_ERRORS.has(err?.code)) {
        this.set({ phase: "error", notice: { kind: "error", text: err.message, action: "text" } });
        await this.waitForWake();
        return run === this.run && this.ensureMonitor(run);
      }
      monitor = null; // level meter unavailable: voice still works, only without voice interruption
    }
    if (run !== this.run) {
      monitor?.stop();
      return false;
    }
    this.monitor = monitor;
    return true;
  }

  closeMonitor() {
    this.monitor?.stop();
    this.monitor = null;
  }

  cancelListening() {
    this.listenSession?.cancel();
  }

  waitForWake() {
    return new Promise((resolve) => { this.wake = resolve; });
  }

  wakeUp() {
    const wake = this.wake;
    this.wake = null;
    wake?.();
  }
}
