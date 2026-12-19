"use strict";

const path = require("path");
const { app, BrowserWindow, ipcMain, Menu, session } = require("electron");
const {
  connectByManualInput,
  discoverServer,
  fetchClientToken,
} = require("./discovery");
const {
  createViolationGate,
  getWindowLockdownOptions,
  isDevKioskExitShortcut,
  shouldBlockShortcut,
} = require("./lockdown");
const { loadSettings, saveSettings } = require("./settings");

const IS_DEV = process.env.CBT_CLIENT_DEV === "1";
const CLIENT_TOKEN_HEADER = "X-CBT-Client-Token";
const EXAM_SESSION_PARTITION = "cbt-exam-session"; // In-memory partition: nothing exam-related persisted to disk.
const violationGate = createViolationGate();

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

function applyKioskState(win, locked) {
  if (!win || win.isDestroyed()) return;
  win.setMenuBarVisibility(false);
  win.setResizable(!locked);
  win.setMinimizable(!locked);
  win.setMaximizable(!locked);
  win.setClosable(!locked);
  win.setAlwaysOnTop(locked, locked ? "screen-saver" : "normal");
  win.setFullScreen(locked);
  win.setKiosk(locked);
}

function reportWindowViolation(kind) {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (!violationGate.shouldReport()) return;
  mainWindow.webContents.send("cbt:violation", { kind });
}

function createWindow() {
  const examSession = session.fromPartition(EXAM_SESSION_PARTITION);
  registerClientTokenHeader(examSession);
  Menu.setApplicationMenu(null);

  const lockOpts = getWindowLockdownOptions(IS_DEV);

  mainWindow = new BrowserWindow({
    width: 1200,
    height: 800,
    minWidth: 900,
    minHeight: 620,
    ...lockOpts,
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

  if (!IS_DEV) {
    applyKioskState(mainWindow, true);
  } else {
    mainWindow.setMenuBarVisibility(false);
    mainWindow.webContents.openDevTools({ mode: "detach" });
  }

  mainWindow.webContents.on("before-input-event", (event, input) => {
    if (input.type !== "keyDown") return;

    if (IS_DEV && isDevKioskExitShortcut(input, IS_DEV)) {
      event.preventDefault();
      const nextLocked = !mainWindow.isKiosk();
      applyKioskState(mainWindow, nextLocked);
      return;
    }

    if (
      shouldBlockShortcut(input, {
        isExamActive: violationGate.isExamActive(),
        isDev: IS_DEV,
      })
    ) {
      event.preventDefault();
    }
  });

  mainWindow.webContents.on("context-menu", (event) => {
    if (violationGate.isExamActive() && !IS_DEV) {
      event.preventDefault();
    }
  });

  mainWindow.on("close", (event) => {
    if (!IS_DEV) {
      event.preventDefault();
    }
  });

  mainWindow.on("minimize", (event) => {
    if (!IS_DEV) {
      event.preventDefault();
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.restore();
        mainWindow.focus();
      }
    }
    reportWindowViolation("WINDOW_MINIMIZED");
  });

  mainWindow.on("blur", () => {
    reportWindowViolation("FOCUS_LOST");
  });

  mainWindow.on("hide", () => {
    reportWindowViolation("WINDOW_HIDDEN");
  });

  mainWindow.webContents.on("did-navigate", (_event, url) => {
    // Only keep violation tracking active while on the exam page.
    if (typeof url === "string" && !url.includes("/student/exam.html")) {
      violationGate.setExamActive(false);
    }
  });

  mainWindow.webContents.on("did-fail-load", (_event, _code, _desc, validatedURL) => {
    if (validatedURL && validatedURL.startsWith("http")) {
      violationGate.setExamActive(false);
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
    violationGate.reset();
    mainWindow = null;
  });
}

ipcMain.handle("cbt:get-state", () => currentState);

ipcMain.handle("cbt:set-exam-active", (_event, active) => {
  const isActive = Boolean(active);
  violationGate.setExamActive(isActive);
  if (mainWindow && !mainWindow.isDestroyed() && !IS_DEV) {
    applyKioskState(mainWindow, true);
  }
  return { ok: true, active: isActive };
});

ipcMain.handle("cbt:toggle-dev-kiosk", () => {
  if (!IS_DEV || !mainWindow || mainWindow.isDestroyed()) {
    return { ok: false, error: "Developer mode is not enabled." };
  }
  const nextLocked = !mainWindow.isKiosk();
  applyKioskState(mainWindow, nextLocked);
  return { ok: true, kiosk: nextLocked };
});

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
