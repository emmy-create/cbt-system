"use strict";

const assert = require("node:assert/strict");
const { describe, it } = require("node:test");

const {
  BUCKET_SECONDS,
  TTL_SECONDS,
  createUsedCodeStore,
  generateReleaseCode,
  generateRequestCode,
  matchesExitShortcut,
  parseExitShortcut,
  verifyReleaseCode,
} = require("../src/release-codes");

describe("release-codes offline verification", () => {
  const secret = "vector-secret-12345";
  const pcName = "LAB-PC-01";
  const reqCode = "AB3K9P";
  const now = 1_700_000_000;

  it("generates unambiguous 6-char request codes", () => {
    const code = generateRequestCode();
    assert.match(code, /^[A-HJ-NP-Z2-9]{6}$/);
  });

  it("accepts a valid code within 5 minutes and rejects bad PC, request, purpose, expired, or reused", () => {
    const code = generateReleaseCode({
      secret,
      purpose: "NETWORK",
      computerName: pcName,
      requestCode: reqCode,
      nowSeconds: now,
    });
    assert.match(code, /^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$/);

    // Valid (case-insensitive PC and request code)
    const ok = verifyReleaseCode({
      secret,
      purpose: "NETWORK",
      computerName: "lab-pc-01",
      requestCode: "ab3k9p",
      candidateCode: code,
      nowSeconds: now + 120,
    });
    assert.equal(ok.valid, true);

    // Wrong PC
    assert.equal(
      verifyReleaseCode({
        secret,
        purpose: "NETWORK",
        computerName: "LAB-PC-99",
        requestCode: reqCode,
        candidateCode: code,
        nowSeconds: now,
      }).valid,
      false
    );

    // Wrong request code
    assert.equal(
      verifyReleaseCode({
        secret,
        purpose: "NETWORK",
        computerName: pcName,
        requestCode: "ZZZZZZ",
        candidateCode: code,
        nowSeconds: now,
      }).valid,
      false
    );

    // Wrong purpose
    assert.equal(
      verifyReleaseCode({
        secret,
        purpose: "EXIT",
        computerName: pcName,
        requestCode: reqCode,
        candidateCode: code,
        nowSeconds: now,
      }).valid,
      false
    );

    // Expired after 5 minutes
    assert.equal(
      verifyReleaseCode({
        secret,
        purpose: "NETWORK",
        computerName: pcName,
        requestCode: reqCode,
        candidateCode: code,
        nowSeconds: now + TTL_SECONDS + BUCKET_SECONDS,
      }).valid,
      false
    );

    // Reused code
    const used = createUsedCodeStore();
    used.add(code);
    assert.equal(
      verifyReleaseCode({
        secret,
        purpose: "NETWORK",
        computerName: pcName,
        requestCode: reqCode,
        candidateCode: code,
        nowSeconds: now,
        usedCodes: used,
      }).valid,
      false
    );
  });

  it("matches configured hidden exit shortcut", () => {
    const shortcut = parseExitShortcut("Ctrl+Shift+Alt+X");
    assert.equal(
      matchesExitShortcut({ control: true, shift: true, alt: true, key: "x" }, shortcut),
      true
    );
    assert.equal(
      matchesExitShortcut({ control: true, shift: false, alt: true, key: "x" }, shortcut),
      false
    );
  });
});
