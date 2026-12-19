// Bottom-right network button, popover, and hidden instructor exit dialog.
// Works offline inside Electron via window.cbtClient IPC. Never exposes or mentions exit shortcut.

const slot = document.getElementById("network-button-slot");
const clientBridge = window.cbtClient || null;

if (slot) {
  slot.removeAttribute("aria-hidden");
  initNetworkWidget(slot);
}

function escapeText(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatCountdown(msRemaining) {
  const totalSec = Math.max(0, Math.ceil(msRemaining / 1000));
  const min = Math.floor(totalSec / 60);
  const sec = totalSec % 60;
  return `${min}:${String(sec).padStart(2, "0")}`;
}

function initNetworkWidget(container) {
  let isConnected = navigator.onLine;
  let pcName = "BROWSER";
  let requestCode = "------";
  let isOpen = false;
  let unlockUntil = 0;
  let countdownTimer = null;
  let browserProbeTimer = null;

  container.innerHTML = `
    <div class="net-widget">
      <div class="net-panel hidden" id="net-panel" role="dialog" aria-label="Network Assist">
        <div class="net-panel__header">
          <div class="net-panel__title">Network Status</div>
          <button type="button" class="net-panel__close" id="net-panel-close" aria-label="Close">&times;</button>
        </div>

        <div class="net-panel__status" id="net-status-line">
          <span class="net-dot" id="net-panel-dot"></span>
          <span id="net-panel-status-text">Checking connection...</span>
        </div>

        <div class="net-panel__info">
          <div class="net-panel__kv">
            <span class="net-panel__label">PC Name</span>
            <span class="net-panel__value" id="net-pc-name">${escapeText(pcName)}</span>
          </div>
          <div class="net-panel__kv">
            <span class="net-panel__label">Request Code</span>
            <span class="net-panel__code" id="net-request-code">${escapeText(requestCode)}</span>
          </div>
        </div>

        <div class="net-panel__unlock hidden" id="net-unlock-banner">
          Network settings unlocked. Relocking in <strong id="net-unlock-countdown">3:00</strong>.
        </div>

        <form id="net-release-form" class="net-panel__form" novalidate>
          <label class="net-panel__label" for="net-release-input">Release Code</label>
          <input
            type="text"
            id="net-release-input"
            class="input net-panel__input"
            placeholder="XXXX-XXXX"
            autocomplete="off"
            spellcheck="false"
            maxlength="12"
          />
          <div class="net-panel__error hidden" id="net-release-error" role="alert"></div>
          <button type="submit" class="btn btn--primary btn--sm btn--full" id="net-verify-btn">
            Open Network Settings
          </button>
        </form>
      </div>

      <button type="button" class="net-fab" id="net-fab" aria-expanded="false" aria-controls="net-panel">
        <span class="net-dot" id="net-fab-dot"></span>
        <span id="net-fab-label">Network</span>
      </button>
    </div>

    <div class="net-exit-backdrop hidden" id="net-exit-backdrop" role="dialog" aria-modal="true" aria-label="Exit Authorization">
      <div class="net-exit-card">
        <h3 class="net-exit-card__title">Instructor Exit</h3>
        <p class="net-exit-card__desc">Read the PC name and request code to an authorized tutor or admin to obtain a one-time exit release code.</p>
        <div class="net-panel__info">
          <div class="net-panel__kv">
            <span class="net-panel__label">PC Name</span>
            <span class="net-panel__value" id="exit-pc-name">${escapeText(pcName)}</span>
          </div>
          <div class="net-panel__kv">
            <span class="net-panel__label">Request Code</span>
            <span class="net-panel__code" id="exit-request-code">------</span>
          </div>
        </div>
        <form id="net-exit-form" novalidate>
          <label class="net-panel__label" for="exit-release-input">Exit Release Code</label>
          <input
            type="text"
            id="exit-release-input"
            class="input net-panel__input"
            placeholder="XXXX-XXXX"
            autocomplete="off"
            spellcheck="false"
            maxlength="12"
          />
          <div class="net-panel__error hidden" id="exit-release-error" role="alert"></div>
          <div class="net-exit-card__actions">
            <button type="button" class="btn btn--secondary btn--sm" id="exit-cancel-btn">Cancel</button>
            <button type="submit" class="btn btn--danger btn--sm" id="exit-verify-btn">Exit App</button>
          </div>
        </form>
      </div>
    </div>
  `;

  const fab = document.getElementById("net-fab");
  const fabDot = document.getElementById("net-fab-dot");
  const fabLabel = document.getElementById("net-fab-label");
  const panel = document.getElementById("net-panel");
  const closeBtn = document.getElementById("net-panel-close");
  const panelDot = document.getElementById("net-panel-dot");
  const statusText = document.getElementById("net-panel-status-text");
  const pcNameEl = document.getElementById("net-pc-name");
  const reqCodeEl = document.getElementById("net-request-code");
  const unlockBanner = document.getElementById("net-unlock-banner");
  const unlockCountdown = document.getElementById("net-unlock-countdown");
  const releaseForm = document.getElementById("net-release-form");
  const releaseInput = document.getElementById("net-release-input");
  const releaseError = document.getElementById("net-release-error");

  const exitBackdrop = document.getElementById("net-exit-backdrop");
  const exitPcName = document.getElementById("exit-pc-name");
  const exitReqCode = document.getElementById("exit-request-code");
  const exitForm = document.getElementById("net-exit-form");
  const exitInput = document.getElementById("exit-release-input");
  const exitError = document.getElementById("exit-release-error");
  const exitCancelBtn = document.getElementById("exit-cancel-btn");

  function renderConnection() {
    fabDot.classList.toggle("is-online", isConnected);
    fabDot.classList.toggle("is-offline", !isConnected);
    panelDot.classList.toggle("is-online", isConnected);
    panelDot.classList.toggle("is-offline", !isConnected);
    fabLabel.textContent = isConnected ? "Connected" : "Disconnected";
    statusText.textContent = isConnected
      ? "Connected to exam server"
      : "Disconnected from exam server";
  }

  function renderMeta() {
    pcNameEl.textContent = pcName;
    reqCodeEl.textContent = requestCode;
    exitPcName.textContent = pcName;
  }

  function setPanelError(msg) {
    if (!msg) {
      releaseError.textContent = "";
      releaseError.classList.add("hidden");
      return;
    }
    releaseError.textContent = msg;
    releaseError.classList.remove("hidden");
  }

  function setExitError(msg) {
    if (!msg) {
      exitError.textContent = "";
      exitError.classList.add("hidden");
      return;
    }
    exitError.textContent = msg;
    exitError.classList.remove("hidden");
  }

  function updateUnlockCountdown() {
    const remaining = unlockUntil - Date.now();
    if (remaining <= 0) {
      unlockUntil = 0;
      unlockBanner.classList.add("hidden");
      if (countdownTimer) {
        clearInterval(countdownTimer);
        countdownTimer = null;
      }
      return;
    }
    unlockBanner.classList.remove("hidden");
    unlockCountdown.textContent = formatCountdown(remaining);
  }

  function startUnlockCountdown(untilMs) {
    unlockUntil = untilMs;
    if (countdownTimer) clearInterval(countdownTimer);
    updateUnlockCountdown();
    countdownTimer = setInterval(updateUnlockCountdown, 1000);
  }

  async function refreshRequestCode(rotate = false) {
    if (!clientBridge || typeof clientBridge.newRequestCode !== "function") {
      return;
    }
    try {
      const info = await clientBridge.newRequestCode("NETWORK", { rotate });
      if (info.requestCode) requestCode = info.requestCode;
      if (info.pcName) pcName = info.pcName;
      if (typeof info.connected === "boolean") isConnected = info.connected;
      renderMeta();
      renderConnection();
    } catch (_err) {
      // Keep last displayed values if IPC is temporarily unavailable.
    }
  }

  async function togglePanel(forceOpen) {
    isOpen = typeof forceOpen === "boolean" ? forceOpen : !isOpen;
    panel.classList.toggle("hidden", !isOpen);
    fab.setAttribute("aria-expanded", String(isOpen));
    setPanelError("");
    if (isOpen) {
      await refreshRequestCode(false);
      releaseInput.focus();
    }
  }

  fab.addEventListener("click", () => togglePanel());
  closeBtn.addEventListener("click", () => togglePanel(false));

  releaseForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setPanelError("");
    const code = releaseInput.value.trim();
    if (!code) {
      setPanelError("Enter the release code.");
      return;
    }
    if (!clientBridge || typeof clientBridge.verifyNetworkCode !== "function") {
      setPanelError("Network settings can only be opened from the exam app.");
      return;
    }
    const res = await clientBridge.verifyNetworkCode(code);
    if (!res || !res.ok) {
      setPanelError((res && res.error) || "Invalid or expired release code.");
      return;
    }
    releaseInput.value = "";
    if (res.nextRequestCode) {
      requestCode = res.nextRequestCode;
      renderMeta();
    }
    if (res.unlockUntil) {
      startUnlockCountdown(res.unlockUntil);
    }
  });

  exitCancelBtn.addEventListener("click", () => {
    exitBackdrop.classList.add("hidden");
    exitInput.value = "";
    setExitError("");
  });

  exitForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setExitError("");
    const code = exitInput.value.trim();
    if (!code) {
      setExitError("Enter the exit release code.");
      return;
    }
    if (!clientBridge || typeof clientBridge.verifyExitCode !== "function") {
      setExitError("Exit authorization is only available in the exam app.");
      return;
    }
    const res = await clientBridge.verifyExitCode(code);
    if (!res || !res.ok) {
      setExitError((res && res.error) || "Invalid or expired release code.");
    }
  });

  if (clientBridge) {
    clientBridge.getClientInfo().then((info) => {
      if (!info) return;
      if (info.pcName) pcName = info.pcName;
      if (typeof info.connected === "boolean") isConnected = info.connected;
      if (info.networkUnlockActive && info.networkUnlockUntil) {
        startUnlockCountdown(info.networkUnlockUntil);
      }
      renderMeta();
      renderConnection();
      refreshRequestCode(false);
    }).catch(() => {});

    if (typeof clientBridge.onConnectionState === "function") {
      clientBridge.onConnectionState((payload) => {
        if (!payload) return;
        isConnected = Boolean(payload.connected);
        if (payload.pcName) pcName = payload.pcName;
        renderMeta();
        renderConnection();
      });
    }

    if (typeof clientBridge.onNetworkUnlockEnded === "function") {
      clientBridge.onNetworkUnlockEnded(() => {
        unlockUntil = 0;
        updateUnlockCountdown();
      });
    }

    if (typeof clientBridge.onOpenExitDialog === "function") {
      clientBridge.onOpenExitDialog((payload) => {
        if (payload && payload.pcName) pcName = payload.pcName;
        exitPcName.textContent = pcName;
        exitReqCode.textContent = (payload && payload.requestCode) || "------";
        exitInput.value = "";
        setExitError("");
        exitBackdrop.classList.remove("hidden");
        exitInput.focus();
      });
    }
  } else {
    const probeHealth = async () => {
      try {
        const res = await fetch("/health", { cache: "no-store" });
        isConnected = res.ok;
      } catch (_err) {
        isConnected = false;
      }
      renderConnection();
    };
    window.addEventListener("online", probeHealth);
    window.addEventListener("offline", () => {
      isConnected = false;
      renderConnection();
    });
    probeHealth();
    browserProbeTimer = setInterval(probeHealth, 10000);
    window.addEventListener("beforeunload", () => {
      if (browserProbeTimer) clearInterval(browserProbeTimer);
    });
  }

  renderMeta();
  renderConnection();
}
