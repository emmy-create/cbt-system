"use strict";

const path = require("path");
const { app, BrowserWindow, ipcMain, session } = require("electron");
const {
  connectByManualInput,
  discoverServer,
  fetchClientToken,
} = require("./discovery");
const { loadSettings, saveSettings } = require("./settings");

const IS_DEV = process.env.CBT_CLIENT_DEV === "1";
const CLIENT_TOKEN_HEADER = "X-CBT-Client-Token";
const EXAM_SESSION_PARTITION = "cbt-exam-session"; // In-memory partition: nothing exam-related persisted to disk.

let mainWindow = null;
let headerHookRegistered = false;
let activeServerOrigin = null;
let activeClientToken = null;
let currentState = {
  searching: true,
  title: "Looking for the exam server...",
  message: "Searching the local network automatically. Please wait a moment.",
  error: "",
  lastAddress: null,
};

function setStatus(nextState) {
  currentState = { ...currentState, ...nextState };
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("cbt:status", currentState);
  }
}

function registerClientTokenHeader(examSession) {
  if (headerHookRegistered) return;
  headerHookRegistered = true;

  examSession.webRequest.onBeforeSendHeaders((details, callback) => {
    const requestHeaders = { ...details.requestHeaders };
    if (
      activeServerOrigin &&
      activeClientToken &&
      typeof details.url === "string" &&
      details.url.startsWith(activeServerOrigin)
    ) {
      requestHeaders[CLIENT_TOKEN_HEADER] = activeClientToken;
    }
    callback({ requestHeaders });
  });
}

async function connectToServer(serverInfo) {
  setStatus({
    searching: true,
    message: `Found exam server (${serverInfo.url}). Preparing secure session...`,
    error: "",
  });

  const tokenResult = await fetchClientToken(serverInfo.url);
  activeServerOrigin = new URL(serverInfo.url).origin;
  activeClientToken = tokenResult.token;

  saveSettings(app, serverInfo.serverId, serverInfo.url);

  if (mainWindow && !mainWindow.isDestroyed()) {
    await mainWindow.loadURL(`${activeServerOrigin}/auth/login.html`);
  }
}

async function showConnectingScreen() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const currentUrl = mainWindow.webContents.getURL();
  const targetPath = path.join(__dirname, "connecting.html");
  if (!currentUrl.startsWith("file://") || !currentUrl.endsWith("connecting.html")) {
    await mainWindow.loadFile(targetPath);
  }
}

async function runAutoDiscovery() {
  const settings = loadSettings(app);
  setStatus({
    searching: true,
    title: "Looking for the exam server...",
    message: "Searching the local network automatically. Please wait a moment.",
    error: "",
    lastAddress: settings.lastAddress,
  });

  await showConnectingScreen();

  try {
    const found = await discoverServer({
      lastAddress: settings.lastAddress,
      lastServerId: settings.serverId,
    });
    if (!found) {
      setStatus({
        searching: false,
        title: "Exam server not found",
        message: "Make sure the exam server is running on this network, then click Retry or enter its IP address or server code.",
        error: "",
      });
      return;
    }
    await connectToServer(found);
  } catch (err) {
    setStatus({
      searching: false,
      title: "Unable to connect",
      message: "The exam server did not respond as expected.",
      error: err && err.message ? err.message : "Connection failed.",
    });
  }
}

function createWindow() {
  const examSession = session.fromPartition(EXAM_SESSION_PARTITION);
  registerClientTokenHeader(examSession);

  mainWindow = new BrowserWindow({
    width: 1200,
    height: 800,
    minWidth: 900,
    minHeight: 620,
    resizable: true,
    autoHideMenuBar: true,
    title: "Exam App",
    webPreferences: {
      session: examSession,
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      devTools: IS_DEV,
    },
  });

  mainWindow.setMenuBarVisibility(false);

  if (IS_DEV) {
    mainWindow.webContents.openDevTools({ mode: "detach" });
  }

  mainWindow.webContents.on("did-fail-load", (_event, _code, _desc, validatedURL) => {
    if (validatedURL && validatedURL.startsWith("http")) {
      setStatus({
        searching: false,
        title: "Connection lost",
        message: "Could not load the exam login page from the server.",
        error: "Please retry or enter the server address again.",
      });
      showConnectingScreen();
    }
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

ipcMain.handle("cbt:get-state", () => currentState);

ipcMain.handle("cbt:retry-discovery", async () => {
  await runAutoDiscovery();
  return { ok: true };
});

ipcMain.handle("cbt:manual-connect", async (_event, rawInput) => {
  const settings = loadSettings(app);
  try {
    const found = await connectByManualInput(rawInput, {
      lastAddress: settings.lastAddress,
    });
    await connectToServer(found);
    return { ok: true };
  } catch (err) {
    const message = err && err.message ? err.message : "Could not connect to the server.";
    setStatus({
      searching: false,
      title: "Connection failed",
      message: "Check the server IP address or code and try again.",
      error: message,
    });
    return { ok: false, error: message };
  }
});

app.whenReady().then(async () => {
  createWindow();
  await runAutoDiscovery();
});

app.on("window-all-closed", () => {
  app.quit();
});
