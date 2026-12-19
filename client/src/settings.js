"use strict";

const fs = require("fs");
const path = require("path");

/**
 * Persist only the server ID and last known server address.
 * Never store exam data, student data, answers, or auth tokens on disk.
 */
function getSettingsPath(app) {
  return path.join(app.getPath("userData"), "settings.json");
}

function loadSettings(app) {
  const filePath = getSettingsPath(app);
  try {
    if (!fs.existsSync(filePath)) {
      return { serverId: null, lastAddress: null };
    }
    const raw = JSON.parse(fs.readFileSync(filePath, "utf-8"));
    return {
      serverId: typeof raw.serverId === "string" && raw.serverId.trim() ? raw.serverId.trim() : null,
      lastAddress: typeof raw.lastAddress === "string" && raw.lastAddress.trim() ? raw.lastAddress.trim() : null,
    };
  } catch (_err) {
    return { serverId: null, lastAddress: null };
  }
}

function saveSettings(app, serverId, lastAddress) {
  const filePath = getSettingsPath(app);
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const payload = {
    serverId: serverId ? String(serverId).trim() : null,
    lastAddress: lastAddress ? String(lastAddress).trim() : null,
  };
  fs.writeFileSync(filePath, JSON.stringify(payload, null, 2), "utf-8");
}

module.exports = { getSettingsPath, loadSettings, saveSettings };
