"use strict";

const { contextBridge, ipcRenderer } = require("electron");

const isDev = process.env.CBT_CLIENT_DEV === "1";

contextBridge.exposeInMainWorld("cbtClient", {
  isDev,
  retryDiscovery: () => ipcRenderer.invoke("cbt:retry-discovery"),
  manualConnect: (input) => ipcRenderer.invoke("cbt:manual-connect", String(input || "")),
  getState: () => ipcRenderer.invoke("cbt:get-state"),
  getClientInfo: () => ipcRenderer.invoke("cbt:get-client-info"),
  newRequestCode: (purpose, options) =>
    ipcRenderer.invoke("cbt:new-request-code", String(purpose || "NETWORK"), options || {}),
  verifyNetworkCode: (code) => ipcRenderer.invoke("cbt:verify-network-code", String(code || "")),
  verifyExitCode: (code) => ipcRenderer.invoke("cbt:verify-exit-code", String(code || "")),
  setExamActive: (active) => ipcRenderer.invoke("cbt:set-exam-active", Boolean(active)),
  toggleDevKiosk: () => ipcRenderer.invoke("cbt:toggle-dev-kiosk"),
  onStatus: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("cbt:status", listener);
    return () => ipcRenderer.removeListener("cbt:status", listener);
  },
  onViolation: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("cbt:violation", listener);
    return () => ipcRenderer.removeListener("cbt:violation", listener);
  },
  onConnectionState: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("cbt:connection-state", listener);
    return () => ipcRenderer.removeListener("cbt:connection-state", listener);
  },
  onOpenExitDialog: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("cbt:open-exit-dialog", listener);
    return () => ipcRenderer.removeListener("cbt:open-exit-dialog", listener);
  },
  onNetworkUnlockEnded: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("cbt:network-unlock-ended", listener);
    return () => ipcRenderer.removeListener("cbt:network-unlock-ended", listener);
  },
});
