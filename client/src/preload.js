"use strict";

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("cbtClient", {
  retryDiscovery: () => ipcRenderer.invoke("cbt:retry-discovery"),
  manualConnect: (input) => ipcRenderer.invoke("cbt:manual-connect", String(input || "")),
  getState: () => ipcRenderer.invoke("cbt:get-state"),
  onStatus: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("cbt:status", listener);
    return () => ipcRenderer.removeListener("cbt:status", listener);
  },
});
