"use strict";

const fs = require("fs");
const path = require("path");
const { parseExitShortcut } = require("./release-codes");

/**
 * Persist only the server ID, last known server address, and optional local exit shortcut.
 * Never store exam data, student data, answers, or auth tokens on disk.
 */
function getSettingsPath(app) {
  return path.join(app.getPath("userData"), "settings.json");
}

function loadSettings(app) {
  const filePath = getSettingsPath(app);
  try {
    if (!fs.existsSync(filePath)) {
      return { serverId: null, lastAddress: null, exitShortcut: null };
    }
    const raw = JSON.parse(fs.readFileSync(filePath, "utf-8"));
    return {
      serverId: typeof raw.serverId === "string" && raw.serverId.trim() ? raw.serverId.trim() : null,
      lastAddress: typeof raw.lastAddress === "string" && raw.lastAddress.trim() ? raw.lastAddress.trim() : null,
      exitShortcut: typeof raw.exitShortcut === "string" && raw.exitShortcut.trim() ? raw.exitShortcut.trim() : null,
    };
  } catch (_err) {
    return { serverId: null, lastAddress: null, exitShortcut: null };
  }
}

function loadExitShortcut(app) {
  const settings = loadSettings(app);
  return parseExitShortcut(settings.exitShortcut);
}

function saveSettings(app, serverId, lastAddress) {
  const existing = loadSettings(app);
  const filePath = getSettingsPath(app);
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const payload = {
    serverId: serverId ? String(serverId).trim() : null,
    lastAddress: lastAddress ? String(lastAddress).trim() : null,
  };
  if (existing.exitShortcut) {
    payload.exitShortcut = existing.exitShortcut;
  }
  fs.writeFileSync(filePath, JSON.stringify(payload, null, 2), "utf-8");
}

module.exports = { getSettingsPath, loadExitShortcut, loadSettings, saveSettings };
