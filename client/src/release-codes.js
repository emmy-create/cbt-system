"use strict";

/**
 * Pure offline release-code helpers mirroring server/app/release_codes.py.
 * Uses HMAC-SHA256 keyed with the institution release secret over:
 *   CBT-REL-V1|<PURPOSE>|<PC_NAME>|<REQUEST_CODE>|<BUCKET>
 *
 * There is no fixed PIN anywhere in this module. Never log release codes.
 */

const crypto = require("crypto");

const ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"; // 32 unambiguous chars (no 0/O/1/I)
const REQUEST_CODE_LENGTH = 6;
const RELEASE_CODE_LENGTH = 8;
const BUCKET_SECONDS = 30;
const TTL_SECONDS = 300; // 5 minutes
const WINDOW_BUCKETS = Math.floor(TTL_SECONDS / BUCKET_SECONDS); // 10 buckets
const VALID_PURPOSES = new Set(["NETWORK", "EXIT"]);
const MESSAGE_PREFIX = "CBT-REL-V1";
const NETWORK_SETTINGS_DURATION_MS = 3 * 60 * 1000; // 3 minutes

const DEFAULT_EXIT_SHORTCUT = Object.freeze({
  control: true,
  shift: true,
  alt: true,
  key: "x",
});

function normalizePurpose(purpose) {
  const cleaned = String(purpose || "").trim().toUpperCase();
  if (!VALID_PURPOSES.has(cleaned)) {
    throw new Error("Purpose must be NETWORK or EXIT.");
  }
  return cleaned;
}

function normalizePcName(computerName) {
  const cleaned = String(computerName || "").trim().toUpperCase();
  if (!cleaned) {
    throw new Error("PC name is required.");
  }
  return cleaned;
}

function normalizeCode(value) {
  return String(value || "").trim().toUpperCase().replace(/[-\s]/g, "");
}

function formatReleaseCode(raw) {
  const cleaned = normalizeCode(raw);
  if (cleaned.length === RELEASE_CODE_LENGTH) {
    return `${cleaned.slice(0, 4)}-${cleaned.slice(4)}`;
  }
  return cleaned;
}

function generateRequestCode(length = REQUEST_CODE_LENGTH) {
  let out = "";
  const bytes = crypto.randomBytes(length);
  for (let i = 0; i < length; i += 1) {
    out += ALPHABET[bytes[i] & 0x1f];
  }
  return out;
}

function timeBucket(nowSeconds = Date.now() / 1000) {
  return Math.floor(Number(nowSeconds) / BUCKET_SECONDS);
}

function deriveCodeForBucket({ secret, purpose, computerName, requestCode, bucket }) {
  if (!secret) {
    throw new Error("Release secret is not configured.");
  }
  const message = `${MESSAGE_PREFIX}|${purpose}|${computerName}|${requestCode}|${bucket}`;
  const digest = crypto
    .createHmac("sha256", Buffer.from(String(secret), "utf-8"))
    .update(Buffer.from(message, "utf-8"))
    .digest();
  let code = "";
  for (let i = 0; i < RELEASE_CODE_LENGTH; i += 1) {
    code += ALPHABET[digest[i] & 0x1f];
  }
  return code;
}

function generateReleaseCode({
  secret,
  purpose,
  computerName,
  requestCode,
  nowSeconds = Date.now() / 1000,
}) {
  const normPurpose = normalizePurpose(purpose);
  const normPc = normalizePcName(computerName);
  const normReq = normalizeCode(requestCode);
  if (!normReq) {
    throw new Error("Request code is required.");
  }
  const bucket = timeBucket(nowSeconds);
  const raw = deriveCodeForBucket({
    secret,
    purpose: normPurpose,
    computerName: normPc,
    requestCode: normReq,
    bucket,
  });
  return formatReleaseCode(raw);
}

function safeEqual(a, b) {
  const bufA = Buffer.from(String(a), "utf-8");
  const bufB = Buffer.from(String(b), "utf-8");
  if (bufA.length !== bufB.length) return false;
  return crypto.timingSafeEqual(bufA, bufB);
}

function verifyReleaseCode({
  secret,
  purpose,
  computerName,
  requestCode,
  candidateCode,
  nowSeconds = Date.now() / 1000,
  usedCodes = null,
}) {
  if (!secret) {
    return { valid: false, reason: "Client is not ready to verify release codes yet." };
  }

  let normPurpose;
  let normPc;
  try {
    normPurpose = normalizePurpose(purpose);
    normPc = normalizePcName(computerName);
  } catch (err) {
    return { valid: false, reason: err.message };
  }

  const normReq = normalizeCode(requestCode);
  const normCandidate = normalizeCode(candidateCode);
  if (!normReq || normCandidate.length !== RELEASE_CODE_LENGTH) {
    return { valid: false, reason: "Invalid release code format." };
  }

  if (usedCodes && typeof usedCodes.has === "function" && usedCodes.has(normCandidate)) {
    return { valid: false, reason: "This release code has already been used." };
  }

  const current = timeBucket(nowSeconds);
  let matched = false;
  for (let offset = 0; offset < WINDOW_BUCKETS; offset += 1) {
    const expected = deriveCodeForBucket({
      secret,
      purpose: normPurpose,
      computerName: normPc,
      requestCode: normReq,
      bucket: current - offset,
    });
    if (safeEqual(expected, normCandidate)) {
      matched = true;
    }
  }

  if (!matched) {
    return { valid: false, reason: "Invalid or expired release code." };
  }

  return { valid: true, reason: "ok", normalizedCode: normCandidate };
}

/**
 * In-memory one-time-use tracker for verified release codes.
 * Stores only SHA-256 digests so raw code values are not retained.
 */
function createUsedCodeStore() {
  const digests = new Set();
  const digestOf = (code) =>
    crypto.createHash("sha256").update(normalizeCode(code), "utf-8").digest("hex");
  return {
    has(code) {
      return digests.has(digestOf(code));
    },
    add(code) {
      digests.add(digestOf(code));
    },
    clear() {
      digests.clear();
    },
  };
}

/**
 * Match a keyboard event against the configured hidden exit shortcut.
 * Default: Ctrl+Shift+Alt+X (never shown in the UI).
 */
function matchesExitShortcut(input, shortcut = DEFAULT_EXIT_SHORTCUT) {
  if (!input || !shortcut) return false;
  const key = String(input.key || "").toLowerCase();
  const targetKey = String(shortcut.key || "").toLowerCase();
  if (!targetKey || key !== targetKey) return false;
  return (
    Boolean(input.control) === Boolean(shortcut.control) &&
    Boolean(input.shift) === Boolean(shortcut.shift) &&
    Boolean(input.alt) === Boolean(shortcut.alt)
  );
}

/**
 * Parse a shortcut string such as "Ctrl+Shift+Alt+X" from settings.
 */
function parseExitShortcut(rawValue) {
  if (!rawValue || typeof rawValue !== "string") {
    return { ...DEFAULT_EXIT_SHORTCUT };
  }
  const parts = rawValue
    .split("+")
    .map((p) => p.trim().toLowerCase())
    .filter(Boolean);
  if (parts.length < 2) {
    return { ...DEFAULT_EXIT_SHORTCUT };
  }
  const key = parts[parts.length - 1];
  const mods = new Set(parts.slice(0, -1));
  return {
    control: mods.has("ctrl") || mods.has("control"),
    shift: mods.has("shift"),
    alt: mods.has("alt"),
    key,
  };
}

module.exports = {
  ALPHABET,
  BUCKET_SECONDS,
  DEFAULT_EXIT_SHORTCUT,
  NETWORK_SETTINGS_DURATION_MS,
  RELEASE_CODE_LENGTH,
  REQUEST_CODE_LENGTH,
  TTL_SECONDS,
  WINDOW_BUCKETS,
  createUsedCodeStore,
  formatReleaseCode,
  generateReleaseCode,
  generateRequestCode,
  matchesExitShortcut,
  normalizeCode,
  normalizePcName,
  normalizePurpose,
  parseExitShortcut,
  timeBucket,
  verifyReleaseCode,
};
