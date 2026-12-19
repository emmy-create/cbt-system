"use strict";

/**
 * Pure lockdown helpers shared by Electron main process and unit tests.
 * No disk I/O and no Electron dependency so it can be tested directly with Node.
 */

const VIOLATION_DEBOUNCE_MS = 1200;

/**
 * Return true when a key event is the dev-only shortcut to toggle/leave kiosk mode.
 * Shortcut: Ctrl+Shift+Alt+K (only honored when isDev === true).
 */
function isDevKioskExitShortcut(input, isDev) {
  if (!isDev || !input) return false;
  const key = String(input.key || "").toLowerCase();
  return Boolean(input.control && input.shift && input.alt && key === "k");
}

/**
 * Return true when a key input should be blocked during an active exam.
 * Blocked: F5, F11, F12, Ctrl+R, Ctrl+Shift+R, Ctrl+W, Alt+F4, Ctrl+Shift+I, Ctrl+P.
 * In dev mode (isDev === true), blocking is bypassed so developers can inspect/reload.
 */
function shouldBlockShortcut(input, { isExamActive = false, isDev = false } = {}) {
  if (!isExamActive || isDev || !input) return false;

  const key = String(input.key || "").toLowerCase();
  const ctrl = Boolean(input.control || input.meta);
  const shift = Boolean(input.shift);
  const alt = Boolean(input.alt);

  if (key === "f5" || key === "f11" || key === "f12") return true;
  if (alt && key === "f4") return true;
  if (ctrl && (key === "r" || key === "w" || key === "p")) return true;
  if (ctrl && shift && (key === "i" || key === "j")) return true;

  return false;
}

/**
 * Determine whether a focus/visibility event should count as an exam violation.
 * - Ignored when exam is not active (before start or after submit).
 * - Deduplicated within debounceMs so a simultaneous blur + hide counts once.
 */
function createViolationGate({ debounceMs = VIOLATION_DEBOUNCE_MS } = {}) {
  let examActive = false;
  let lastViolationAt = 0;

  return {
    setExamActive(active) {
      examActive = Boolean(active);
      if (!examActive) {
        lastViolationAt = 0;
      }
    },
    isExamActive() {
      return examActive;
    },
    shouldReport(nowMs = Date.now()) {
      if (!examActive) return false;
      if (lastViolationAt > 0 && nowMs - lastViolationAt < debounceMs) {
        return false;
      }
      lastViolationAt = nowMs;
      return true;
    },
    reset() {
      examActive = false;
      lastViolationAt = 0;
    },
  };
}

/**
 * Build BrowserWindow options enforcing kiosk lockdown.
 * In dev mode, the window remains closable/minimizable/resizable for convenience,
 * or starts in kiosk mode unless explicitly toggled via the dev shortcut.
 */
function getWindowLockdownOptions(isDev) {
  if (isDev) {
    return {
      kiosk: false,
      fullscreen: false,
      alwaysOnTop: false,
      resizable: true,
      minimizable: true,
      maximizable: true,
      closable: true,
      autoHideMenuBar: true,
    };
  }
  return {
    kiosk: true,
    fullscreen: true,
    alwaysOnTop: true,
    resizable: false,
    minimizable: false,
    maximizable: false,
    closable: false,
    autoHideMenuBar: true,
  };
}

module.exports = {
  VIOLATION_DEBOUNCE_MS,
  createViolationGate,
  getWindowLockdownOptions,
  isDevKioskExitShortcut,
  shouldBlockShortcut,
};
