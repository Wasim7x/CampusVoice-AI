// Browser stubs for tests/browser/e2e_mira.mjs, injected before the page loads (page.addInitScript).
// Not part of the app: they stand in for speech recognition, speech synthesis and the microphone.
// Configure with window.__TEST_CONFIG__ = { blockUntilGesture, voices, mic: "deny" | "osc" | "silent", msPerWord, mobile }.
(() => {
  const cfg = window.__TEST_CONFIG__ || {};

  // ---------- speech synthesis (silent, records what is said) ----------
  const spoken = [];
  window.__spoken = spoken;
  const voices = cfg.voices || [
    { name: "Microsoft Ravi - English (India)", lang: "en-IN", default: false, localService: true, voiceURI: "ravi" },
    { name: "Microsoft Heera - English (India)", lang: "en-IN", default: true, localService: true, voiceURI: "heera" },
    { name: "Microsoft Kalpana - Hindi (India)", lang: "hi-IN", default: false, localService: true, voiceURI: "kalpana" },
  ];
  let queue = [];
  let current = null;
  let timer = null;
  const synth = {
    speaking: false,
    pending: false,
    paused: false,
    getVoices: () => voices,
    addEventListener() {},
    removeEventListener() {},
    speak(u) {
      if (cfg.blockUntilGesture && !navigator.userActivation.hasBeenActive) {
        spoken.push({ blocked: true, text: u.text });
        setTimeout(() => u.onerror && u.onerror({ error: "not-allowed" }), 10);
        return;
      }
      queue.push(u);
      if (!current) next();
    },
    cancel() {
      const all = [current, ...queue].filter(Boolean);
      queue = [];
      clearTimeout(timer);
      current = null;
      synth.speaking = false;
      all.forEach((u, i) => u.onerror && u.onerror({ error: i === 0 ? "interrupted" : "canceled" }));
    },
    pause() {},
    resume() {},
  };
  function next() {
    current = queue.shift();
    if (!current) { synth.speaking = false; return; }
    synth.speaking = true;
    const u = current;
    const entry = { text: u.text, lang: u.lang, voice: u.voice && u.voice.name, at: Date.now() };
    spoken.push(entry);
    setTimeout(() => {
      if (current !== u) return;
      u.onstart && u.onstart({});
      const words = u.text.split(/\s+/);
      const per = cfg.msPerWord || 60;
      words.forEach((w, i) => setTimeout(() => { if (current === u && u.onboundary) u.onboundary({ name: "word", charIndex: i }); }, i * per));
      timer = setTimeout(() => {
        if (current !== u) return;
        current = null;
        entry.endAt = Date.now();
        u.onend && u.onend({});
        if (!current) next(); // the end handler may already have started the next chunk
      }, Math.max(200, per * words.length));
    }, 30);
  }
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  // Chrome's real utterance only accepts real SpeechSynthesisVoice objects, so it is replaced too.
  window.SpeechSynthesisUtterance = class FakeUtterance {
    constructor(text) { this.text = text; this.lang = ""; this.voice = null; this.rate = 1; this.pitch = 1; this.volume = 1; }
  };

  // ---------- speech recognition (scripted by the test) ----------
  // Each queued step is one listening session: "words", { error }, { text, confidence }, or
  // { parts: [{ text, after }], confidence }: phrases said with pauses (after = ms of silence before
  // each phrase), reported like Chrome does (interim words, then a final result per phrase).
  // With parts, also: selfEnd: true = the recognizer ends its session by itself after the last
  // phrase (as Chrome may); mic: [[fromMs, toMs], ...] = when the microphone hears the student
  // (the level monitor), counted from the start of this session.
  window.__utterances = [];
  window.__recStarts = [];
  class FakeRecognition {
    constructor() { this.lang = ""; this._ended = true; }
    start() {
      window.__recStarts.push({ lang: this.lang, at: Date.now() });
      this._ended = false;
      const step = window.__utterances.shift();
      if (step && step.parts) {
        const results = [];
        const emit = (index, text, isFinal) => {
          if (this._ended) return;
          const res = [{ transcript: text, confidence: step.confidence ?? 0.92 }];
          res.isFinal = isFinal;
          results[index] = res;
          this.onresult && this.onresult({ resultIndex: index, results: results.slice() });
        };
        let at = 0;
        step.parts.forEach((part, index) => {
          at += part.after ?? 200;
          setTimeout(() => emit(index, part.text.split(" ").slice(0, 2).join(" "), false), at);
          at += 150;
          setTimeout(() => emit(index, part.text, true), at);
        });
        (step.mic || []).forEach(([from, to]) => {
          setTimeout(() => { if (window.__micGain) window.__micGain.gain.value = 0.6; }, from);
          setTimeout(() => { if (window.__micGain) window.__micGain.gain.value = 0; }, to);
        });
        if (step.selfEnd) setTimeout(() => this._end(), at + 100);
        return;
      }
      setTimeout(() => {
        if (this._ended) return;
        if (step === undefined || step === null) { this._error("no-speech"); this._end(); return; }
        if (typeof step === "object" && step.error) { this._error(step.error); this._end(); return; }
        const text = typeof step === "string" ? step : step.text;
        this._result(text.split(" ").slice(0, 2).join(" "), false);
        setTimeout(() => { if (!this._ended) this._result(text, true, step && step.confidence); }, 150);
      }, (step && step.delay) || 200);
    }
    stop() { setTimeout(() => this._end(), 30); }
    abort() { this._error("aborted"); setTimeout(() => this._end(), 10); }
    _result(text, isFinal, confidence) {
      const res = [{ transcript: text, confidence: confidence ?? 0.92 }];
      res.isFinal = isFinal;
      this.onresult && this.onresult({ resultIndex: 0, results: [res] });
    }
    _error(code) { this.onerror && this.onerror({ error: code }); }
    _end() { if (this._ended) return; this._ended = true; this.onend && this.onend({}); }
  }
  window.SpeechRecognition = FakeRecognition;
  window.webkitSpeechRecognition = FakeRecognition;

  // ---------- microphone permission (Permissions API) ----------
  if (cfg.micPermission && navigator.permissions) {
    const original = navigator.permissions.query.bind(navigator.permissions);
    navigator.permissions.query = async (desc) => (desc && desc.name === "microphone"
      ? { state: cfg.micPermission, addEventListener() {} } : original(desc));
  }
  // Lets a test pretend the tab went to the background.
  window.__setHidden = (hidden) => {
    Object.defineProperty(document, "hidden", { value: hidden, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  };

  // ---------- microphone ----------
  // cfg.mobile: the page sees a phone (no microphone level monitor). cfg.mic is read on every call,
  // so a test can switch it (e.g. "deny" -> "osc" when the student allows the microphone).
  if (cfg.mobile) Object.defineProperty(navigator, "userAgentData", { value: { mobile: true }, configurable: true });
  window.__micStreams = [];
  if (navigator.mediaDevices) {
    navigator.mediaDevices.getUserMedia = async () => {
      if (cfg.mic === "deny") throw new DOMException("Permission denied", "NotAllowedError");
      const ctx = new AudioContext();
      await ctx.resume().catch(() => {});
      const osc = ctx.createOscillator();
      osc.frequency.value = 220;
      const gain = ctx.createGain();
      gain.gain.value = 0;
      const dest = ctx.createMediaStreamDestination();
      osc.connect(gain).connect(dest);
      osc.start();
      window.__micGain = gain; // the test raises this to simulate the student speaking
      window.__micStreams.push(dest.stream);
      return dest.stream;
    };
  }
})();
