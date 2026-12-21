// Microphone level monitor for voice mode (Web Audio API; no recording, nothing is uploaded).
//
// Three jobs:
//  1. Voice activity animation: Mira's orb grows with the real microphone level while she listens.
//  2. Voice interruption: while Mira speaks, sustained speech from the student stops her.
//  3. End of turn: lastVoiceAt() says when the student was last heard (sound above the room's own
//     noise level), so a pause between words doesn't end their turn while the recognizer is still
//     catching up with what they said (stt.js, holdTurnMs).
//
// The echo problem: on speakers (not headphones) the microphone also hears Mira. Browser echo
// cancellation helps, but it doesn't cover every speech engine, so interruption is adaptive:
//   - while nobody is speaking, it learns the quiet-room level;
//   - when Mira's audio starts, it measures her echo for a moment (calibration);
//   - after that, only sound clearly louder than both, lasting long enough to be speech, counts.
// A tap on the orb always interrupts too, and the setting can switch voice interruption off.

import { VoiceError, nextNoiseFloor, speechThreshold, voiceError } from "./stt.js";

export const MONITOR_DEFAULTS = {
  intervalMs: 50,
  calibrateMs: 600, // measure Mira's echo + room noise right after her audio starts
  sustainMs: 320, // the student must keep talking at least this long
  minRms: 0.03, // never interrupt below this level
  echoRatio: 2.2, // must be this many times louder than the measured echo...
  floorRatio: 4, // ...and than the quiet room
};

/** RMS (0..1) -> a 0..1 value for animation. The square root lifts quiet speech so it is visible. */
export function levelFromRms(rms) {
  return Math.min(1, Math.sqrt(Math.max(0, rms) / 0.2));
}

/** The interruption decision, kept free of browser APIs so it can be unit-tested. */
export class InterruptDetector {
  constructor(options = {}) {
    this.options = { ...MONITOR_DEFAULTS, ...options };
    this.floor = null; // quiet-room level, learned while nobody is speaking
    this.disarm();
  }

  /** Mira's audio just started: calibrate, then watch for the student's voice. */
  arm(now) {
    this.armedAt = now;
    this.calibration = [];
    this.echo = null;
    this.voicedSince = null;
    this.fired = false;
  }

  disarm() {
    this.armedAt = null;
    this.calibration = [];
    this.echo = null;
    this.voicedSince = null;
    this.fired = false;
  }

  get threshold() {
    const { minRms, echoRatio, floorRatio } = this.options;
    return Math.max(minRms, (this.echo || 0) * echoRatio, (this.floor || 0) * floorRatio);
  }

  /** Feed one level sample. Returns true exactly once when the student's voice should interrupt. */
  sample(rms, now) {
    const { calibrateMs, sustainMs, minRms } = this.options;
    if (this.armedAt === null) {
      if (rms < minRms) this.floor = this.floor === null ? rms : this.floor * 0.9 + rms * 0.1;
      return false;
    }
    if (this.fired) return false;
    if (now - this.armedAt < calibrateMs) {
      this.calibration.push(rms);
      return false;
    }
    if (this.echo === null) {
      // A high percentile, not the average: Mira's louder syllables must not count as the student.
      const sorted = [...this.calibration].sort((a, b) => a - b);
      this.echo = sorted.length ? sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.9))] : 0;
    }
    if (rms > this.threshold) {
      if (this.voicedSince === null) this.voicedSince = now;
      if (now - this.voicedSince >= sustainMs) {
        this.fired = true;
        return true;
      }
    } else {
      this.voicedSince = null;
      this.echo = this.echo * 0.98 + rms * 0.02; // follow slow changes in Mira's volume
    }
    return false;
  }
}

/** Phones keep the microphone to one user at a time: a second capture can break speech recognition. */
export function monitorAllowed() {
  if (typeof navigator === "undefined" || typeof window === "undefined") return false;
  const mobile = navigator.userAgentData?.mobile ?? /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || "");
  const AudioContextImpl = window.AudioContext || window.webkitAudioContext;
  return !mobile && Boolean(navigator.mediaDevices?.getUserMedia && AudioContextImpl);
}

function micError(err) {
  const map = {
    NotAllowedError: "permission-denied", SecurityError: "permission-denied", NotFoundError: "no-microphone",
    OverconstrainedError: "no-microphone", NotReadableError: "mic-busy",
  };
  return voiceError(map[err?.name] || "failed");
}

/**
 * Where there is no monitor (phones): ask for the microphone and release it at once, so a denied
 * microphone is found before Mira speaks. Rejects with the same errors as openMicMonitor.
 */
export async function requestMicAccess() {
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (err) {
    throw micError(err);
  }
  stream.getTracks().forEach((track) => track.stop());
}

/**
 * Open the microphone and start measuring. Resolves to { arm(onVoice), disarm(), lastVoiceAt(), stop() }.
 * Rejects with a VoiceError (permission-denied, no-microphone, mic-busy, failed).
 * Call it from a click (or soon after one): browsers only start audio processing after a gesture.
 */
export async function openMicMonitor({ onLevel = () => {}, options = {} } = {}) {
  const AudioContextImpl = window.AudioContext || window.webkitAudioContext;
  // Created before the permission prompt, while the click still counts as a user gesture.
  const context = new AudioContextImpl();
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (err) {
    context.close().catch(() => {});
    throw micError(err);
  }
  if (context.state === "suspended") context.resume().catch(() => {});

  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  context.createMediaStreamSource(stream).connect(analyser);
  const samples = new Float32Array(analyser.fftSize);
  const detector = new InterruptDetector(options);
  let onVoice = null;
  let noiseFloor = null;
  let lastVoiceAt = null;

  const timer = setInterval(() => {
    analyser.getFloatTimeDomainData(samples);
    let sum = 0;
    for (const value of samples) sum += value * value;
    const rms = Math.sqrt(sum / samples.length);
    onLevel(levelFromRms(rms));
    noiseFloor = nextNoiseFloor(noiseFloor, rms);
    if (rms > speechThreshold(noiseFloor)) lastVoiceAt = performance.now();
    if (detector.sample(rms, performance.now()) && onVoice) {
      const callback = onVoice;
      onVoice = null;
      callback();
    }
  }, detector.options.intervalMs);

  return {
    arm(callback) {
      onVoice = callback;
      detector.arm(performance.now());
    },
    disarm() {
      onVoice = null;
      detector.disarm();
    },
    /** When speech-level sound was last heard (performance.now() ms), or null. */
    lastVoiceAt() {
      return lastVoiceAt;
    },
    stop() {
      clearInterval(timer);
      stream.getTracks().forEach((track) => track.stop());
      context.close().catch(() => {});
      onLevel(0);
    },
  };
}

export { VoiceError };
