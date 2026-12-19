"use strict";

const { contextBridge, ipcRenderer } = require("electron");

const isDev = process.env.CBT_CLIENT_DEV === "1";

contextBridge.exposeInMainWorld("cbtClient", {
  isDev,
  retryDiscovery: () => ipcRenderer.invoke("cbt:retry-discovery"),
  manualConnect: (input) => ipcRenderer.invoke("cbt:manual-connect", String(input || "")),
  getState: () => ipcRenderer.invoke("cbt:get-state"),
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
});
