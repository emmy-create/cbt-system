"use strict";

const dgram = require("dgram");
const http = require("http");
const https = require("https");

const DEFAULT_HTTP_PORT = 8000;
const DEFAULT_DISCOVERY_PORT = Number(process.env.CBT_DISCOVERY_PORT || 45454);
const DEFAULT_MDNS_NAME = process.env.CBT_MDNS_NAME || "cbt-server.local";

function normalizeBaseUrl(rawInput) {
  const trimmed = String(rawInput || "").trim();
  if (!trimmed) return null;
  const withScheme = /^https?:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`;
  try {
    const parsed = new URL(withScheme);
    if (!parsed.port) {
      parsed.port = String(DEFAULT_HTTP_PORT);
    }
    return parsed.origin;
  } catch (_err) {
    return null;
  }
}

function isServerCode(value) {
  return /^[A-Za-z0-9]{6}$/.test(String(value || "").trim());
}

function requestJson(urlString, { method = "GET", timeoutMs = 2500 } = {}) {
  return new Promise((resolve, reject) => {
    let parsed;
    try {
      parsed = new URL(urlString);
    } catch (err) {
      reject(err);
      return;
    }

    const transport = parsed.protocol === "https:" ? https : http;
    const req = transport.request(
      {
        hostname: parsed.hostname,
        port: parsed.port || (parsed.protocol === "https:" ? 443 : 80),
        path: parsed.pathname + parsed.search,
        method,
        timeout: timeoutMs,
        headers: { Accept: "application/json" },
      },
      (res) => {
        let body = "";
        res.setEncoding("utf-8");
        res.on("data", (chunk) => {
          body += chunk;
        });
        res.on("end", () => {
          if (res.statusCode < 200 || res.statusCode >= 300) {
            reject(new Error(`HTTP ${res.statusCode}`));
            return;
          }
          try {
            resolve(JSON.parse(body || "{}"));
          } catch (err) {
            reject(err);
          }
        });
      }
    );

    req.on("timeout", () => {
      req.destroy(new Error("Request timed out"));
    });
    req.on("error", reject);
    req.end();
  });
}

async function verifyServer(baseUrl, timeoutMs = 2500) {
  const normalized = normalizeBaseUrl(baseUrl);
  if (!normalized) return null;
  try {
    const info = await requestJson(`${normalized}/api/client/info`, { timeoutMs });
    if (info && info.app === "cbt" && info.server_id) {
      return {
        url: normalized,
        serverId: String(info.server_id),
        serverCode: String(info.server_code || ""),
        mdnsName: String(info.mdns_name || DEFAULT_MDNS_NAME),
      };
    }
  } catch (_err) {
    return null;
  }
  return null;
}

async function fetchClientToken(baseUrl, timeoutMs = 4000) {
  const normalized = normalizeBaseUrl(baseUrl);
  if (!normalized) {
    throw new Error("Invalid server address.");
  }
  const data = await requestJson(`${normalized}/api/client/token`, {
    method: "POST",
    timeoutMs,
  });
  if (!data || !data.client_token) {
    throw new Error("Server did not return a client token.");
  }
  return {
    token: String(data.client_token),
    releaseSecret: typeof data.release_secret === "string" ? data.release_secret : "",
    serverId: String(data.server_id || ""),
    serverCode: String(data.server_code || ""),
  };
}

function listenUdpBroadcast({
  timeoutMs = 3500,
  discoveryPort = DEFAULT_DISCOVERY_PORT,
  expectedCode = null,
} = {}) {
  return new Promise((resolve) => {
    const socket = dgram.createSocket({ type: "udp4", reuseAddr: true });
    let finished = false;
    let timer = null;

    function done(result) {
      if (finished) return;
      finished = true;
      if (timer) clearTimeout(timer);
      try {
        socket.close();
      } catch (_err) {
        // Ignore close errors.
      }
      resolve(result);
    }

    socket.on("error", () => done(null));

    socket.on("message", (msg, rinfo) => {
      try {
        const packet = JSON.parse(msg.toString("utf-8"));
        if (!packet || packet.app !== "cbt" || !packet.server_id) return;
        const code = String(packet.server_code || "").toUpperCase();
        if (expectedCode && code !== expectedCode.toUpperCase()) return;
        const port = Number(packet.port) || DEFAULT_HTTP_PORT;
        const url = `http://${rinfo.address}:${port}`;
        done({
          url,
          serverId: String(packet.server_id),
          serverCode: code,
          mdnsName: String(packet.mdns_name || DEFAULT_MDNS_NAME),
        });
      } catch (_err) {
        // Ignore malformed packets on the LAN.
      }
    });

    try {
      socket.bind(discoveryPort, () => {
        try {
          socket.setBroadcast(true);
        } catch (_err) {
          // Non-fatal.
        }
      });
    } catch (_err) {
      done(null);
      return;
    }

    timer = setTimeout(() => done(null), timeoutMs);
  });
}

async function discoverServer({ lastAddress = null, lastServerId = null } = {}) {
  // 1. Auto-discovery via UDP broadcast on the LAN.
  const udpMatch = await listenUdpBroadcast({ timeoutMs: 3500 });
  if (udpMatch) {
    const verified = await verifyServer(udpMatch.url);
    if (verified) return verified;
  }

  // 2. mDNS hostname check (e.g. cbt-server.local:8000).
  const mdnsCandidate = `http://${DEFAULT_MDNS_NAME}:${DEFAULT_HTTP_PORT}`;
  const mdnsMatch = await verifyServer(mdnsCandidate, 1800);
  if (mdnsMatch) return mdnsMatch;

  // 3. Fallback to last known address.
  if (lastAddress) {
    const lastMatch = await verifyServer(lastAddress, 2500);
    if (lastMatch) {
      if (!lastServerId || lastMatch.serverId === lastServerId) {
        return lastMatch;
      }
      return lastMatch;
    }
  }

  return null;
}

async function connectByManualInput(rawInput, { lastAddress = null } = {}) {
  const input = String(rawInput || "").trim();
  if (!input) {
    throw new Error("Enter the server IP address or 6-character server code.");
  }

  if (isServerCode(input)) {
    const code = input.toUpperCase();
    const udpMatch = await listenUdpBroadcast({ timeoutMs: 4000, expectedCode: code });
    if (udpMatch) {
      const verified = await verifyServer(udpMatch.url);
      if (verified && verified.serverCode.toUpperCase() === code) {
        return verified;
      }
    }
    if (lastAddress) {
      const lastMatch = await verifyServer(lastAddress, 2000);
      if (lastMatch && lastMatch.serverCode.toUpperCase() === code) {
        return lastMatch;
      }
    }
    throw new Error(`No exam server found matching code "${code}".`);
  }

  const normalized = normalizeBaseUrl(input);
  if (!normalized) {
    throw new Error("Please enter a valid server IP address (for example 192.168.1.10:8000).");
  }
  const verified = await verifyServer(normalized, 3500);
  if (!verified) {
    throw new Error(`Could not connect to an exam server at ${normalized}.`);
  }
  return verified;
}

module.exports = {
  DEFAULT_DISCOVERY_PORT,
  DEFAULT_HTTP_PORT,
  DEFAULT_MDNS_NAME,
  normalizeBaseUrl,
  isServerCode,
  verifyServer,
  fetchClientToken,
  listenUdpBroadcast,
  discoverServer,
  connectByManualInput,
};
