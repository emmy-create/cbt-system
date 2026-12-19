"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const {
  createViolationGate,
  getWindowLockdownOptions,
  isDevKioskExitShortcut,
  shouldBlockShortcut,
} = require("../src/lockdown");

test("blocks restricted shortcuts during active exam in non-dev mode", () => {
  const blocked = [
    { key: "F5" },
    { key: "F11" },
    { key: "F12" },
    { key: "F4", alt: true },
    { key: "r", control: true },
    { key: "R", control: true, shift: true },
    { key: "w", control: true },
    { key: "p", control: true },
    { key: "I", control: true, shift: true },
  ];

  for (const input of blocked) {
    assert.equal(
      shouldBlockShortcut(input, { isExamActive: true, isDev: false }),
      true,
      `Expected ${JSON.stringify(input)} to be blocked`,
    );
  }
});

test("allows shortcuts when exam is not active or in dev mode", () => {
  assert.equal(
    shouldBlockShortcut({ key: "F5" }, { isExamActive: false, isDev: false }),
    false,
  );
  assert.equal(
    shouldBlockShortcut({ key: "F12" }, { isExamActive: true, isDev: true }),
    false,
  );
  assert.equal(
    shouldBlockShortcut({ key: "r", control: true }, { isExamActive: true, isDev: true }),
    false,
  );
});

test("dev kiosk exit shortcut works only when dev mode is enabled", () => {
  const combo = { key: "K", control: true, shift: true, alt: true };
  assert.equal(isDevKioskExitShortcut(combo, true), true);
  assert.equal(isDevKioskExitShortcut(combo, false), false);
});

test("violation gate ignores before start, debounces bursts, and ignores after submit", () => {
  const gate = createViolationGate({ debounceMs: 1000 });

  assert.equal(gate.shouldReport(1000), false);

  gate.setExamActive(true);
  assert.equal(gate.shouldReport(1000), true);
  assert.equal(gate.shouldReport(1500), false);
  assert.equal(gate.shouldReport(2100), true);

  gate.setExamActive(false);
  assert.equal(gate.shouldReport(5000), false);
});

test("kiosk lockdown options enforce kiosk outside dev mode", () => {
  const prod = getWindowLockdownOptions(false);
  assert.equal(prod.kiosk, true);
  assert.equal(prod.fullscreen, true);
  assert.equal(prod.alwaysOnTop, true);
  assert.equal(prod.resizable, false);
  assert.equal(prod.minimizable, false);
  assert.equal(prod.closable, false);

  const dev = getWindowLockdownOptions(true);
  assert.equal(dev.kiosk, false);
  assert.equal(dev.closable, true);
});
