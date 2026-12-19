// Unit tests for the voice-interruption decision (frontend/js/mic-monitor.js).
// The detector is fed microphone levels (RMS, 0..1) every 50 ms, as the real monitor does.

import assert from "node:assert/strict";
import { test } from "node:test";

import { InterruptDetector, MONITOR_DEFAULTS, levelFromRms } from "../../frontend/js/mic-monitor.js";

const STEP = MONITOR_DEFAULTS.intervalMs;

/** Feed `level` for `ms` starting at time `from`; returns { fired, at, end }. */
function feed(detector, level, ms, from) {
  let fired = false;
  let at = null;
  for (let t = from; t < from + ms; t += STEP) {
    if (detector.sample(typeof level === "function" ? level(t) : level, t)) {
      fired = true;
      at = at ?? t;
    }
  }
  return { fired, at, end: from + ms };
}

test("levelFromRms maps microphone level to 0..1 and lifts quiet speech", () => {
  assert.equal(levelFromRms(0), 0);
  assert.equal(levelFromRms(-1), 0);
  assert.equal(levelFromRms(5), 1);
  assert.ok(levelFromRms(0.02) > 0.3, "quiet speech is still visible on the orb");
});

test("never fires while Mira is not speaking (not armed), whatever the level", () => {
  const detector = new InterruptDetector();
  assert.equal(feed(detector, 0.5, 2000, 0).fired, false);
});

test("the student's sustained voice over Mira's echo interrupts, once", () => {
  const detector = new InterruptDetector();
  detector.arm(0);
  feed(detector, 0.05, MONITOR_DEFAULTS.calibrateMs, 0); // Mira's echo on the speakers
  const loud = feed(detector, 0.3, 1000, MONITOR_DEFAULTS.calibrateMs);
  assert.equal(loud.fired, true);
  assert.ok(loud.at - MONITOR_DEFAULTS.calibrateMs >= MONITOR_DEFAULTS.sustainMs, "only after the voice lasted long enough");
  assert.equal(feed(detector, 0.3, 1000, loud.end).fired, false, "fires exactly once per arming");
});

test("Mira's own echo, even her louder syllables, does not interrupt her", () => {
  const detector = new InterruptDetector();
  detector.arm(0);
  const echo = (t) => (Math.floor(t / STEP) % 5 === 0 ? 0.08 : 0.05); // peaks every 250 ms
  feed(detector, echo, MONITOR_DEFAULTS.calibrateMs, 0);
  assert.equal(feed(detector, echo, 3000, MONITOR_DEFAULTS.calibrateMs).fired, false);
});

test("a short noise (a cough, a door) is not enough", () => {
  const detector = new InterruptDetector();
  detector.arm(0);
  feed(detector, 0.01, MONITOR_DEFAULTS.calibrateMs, 0);
  let t = MONITOR_DEFAULTS.calibrateMs;
  const burst = feed(detector, 0.4, 150, t); // shorter than sustainMs
  t = burst.end;
  const after = feed(detector, 0.01, 1000, t);
  assert.equal(burst.fired || after.fired, false);
});

test("a noisy room raises the bar", () => {
  const detector = new InterruptDetector();
  feed(detector, 0.025, 2000, 0); // background noise learned before Mira speaks
  detector.arm(2000);
  feed(detector, 0.0, MONITOR_DEFAULTS.calibrateMs, 2000);
  assert.ok(detector.threshold >= 0.025 * MONITOR_DEFAULTS.floorRatio * 0.99);
  const talkOverNoise = feed(detector, 0.06, 1000, 2000 + MONITOR_DEFAULTS.calibrateMs);
  assert.equal(talkOverNoise.fired, false, "a level the noise could explain does not count");
});

test("disarm stops watching (Mira finished or was stopped)", () => {
  const detector = new InterruptDetector();
  detector.arm(0);
  feed(detector, 0.02, MONITOR_DEFAULTS.calibrateMs, 0);
  detector.disarm();
  assert.equal(feed(detector, 0.5, 1000, MONITOR_DEFAULTS.calibrateMs).fired, false);
});
