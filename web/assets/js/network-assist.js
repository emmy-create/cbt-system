// Shared Network Assist page logic for both Tutor and Admin portals.

import { apiRequest } from "./api.js";
import { initAdminShell } from "./shell.js";
import { initTutorShell } from "./tutor-shell.js";
import { escapeHtml, formatDateTime, showToast } from "./ui.js";

const portal = document.body.dataset.portal === "admin" ? "admin" : "tutor";
let countdownTimer = null;

function formatCountdown(seconds) {
  const safe = Math.max(0, Math.ceil(seconds));
  const m = Math.floor(safe / 60);
  const s = safe % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function renderResult(data) {
  const card = document.getElementById("issued-result-card");
  const codeEl = document.getElementById("issued-code-value");
  const metaEl = document.getElementById("issued-code-meta");
  const countdownEl = document.getElementById("issued-countdown");

  codeEl.textContent = data.release_code;
  metaEl.textContent = `${data.purpose} • PC: ${data.computer_name} • Request: ${data.request_code}`;
  card.classList.remove("hidden");

  const expiresAtMs = new Date(data.expires_at).getTime();
  if (countdownTimer) clearInterval(countdownTimer);

  const tick = () => {
    const remainingSec = (expiresAtMs - Date.now()) / 1000;
    if (remainingSec <= 0) {
      countdownEl.textContent = "Expired";
      countdownEl.classList.add("is-expired");
      clearInterval(countdownTimer);
      countdownTimer = null;
      return;
    }
    countdownEl.classList.remove("is-expired");
    countdownEl.textContent = `Expires in ${formatCountdown(remainingSec)}`;
  };
  tick();
  countdownTimer = setInterval(tick, 1000);
}

async function loadHistory() {
  const tbody = document.getElementById("history-tbody");
  try {
    const data = await apiRequest("/api/network-assist/history?limit=20");
    const items = data.items || [];
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="text-muted text-center">No release codes issued yet.</td></tr>`;
      return;
    }
    tbody.innerHTML = items
      .map(
        (item) => `
        <tr>
          <td><span class="badge ${item.purpose === "EXIT" ? "badge--danger" : "badge--primary"}">${escapeHtml(item.purpose)}</span></td>
          <td><strong>${escapeHtml(item.computer_name)}</strong></td>
          <td><code>${escapeHtml(item.request_code)}</code></td>
          <td>${escapeHtml(item.issued_by_name)}</td>
          <td>${escapeHtml(formatDateTime(item.expires_at))}</td>
        </tr>`
      )
      .join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="5" class="text-muted text-center">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function boot() {
  const initFn = portal === "admin" ? initAdminShell : initTutorShell;
  const ctx = await initFn({
    active: "network-assist",
    title: "Network Assist",
    subtitle: "Generate one-time release codes for student PCs",
  });
  if (!ctx) return;

  const form = document.getElementById("assist-form");
  const pcInput = document.getElementById("assist-pc-name");
  const reqInput = document.getElementById("assist-request-code");
  const purposeSelect = document.getElementById("assist-purpose");
  const errorBox = document.getElementById("assist-error");
  const issueBtn = document.getElementById("assist-submit-btn");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    errorBox.classList.add("hidden");
    errorBox.textContent = "";

    const payload = {
      computer_name: pcInput.value.trim(),
      request_code: reqInput.value.trim(),
      purpose: purposeSelect.value,
    };

    if (!payload.computer_name || !payload.request_code) {
      errorBox.textContent = "Enter both the PC name and the request code shown on the student screen.";
      errorBox.classList.remove("hidden");
      return;
    }

    issueBtn.disabled = true;
    try {
      const data = await apiRequest("/api/network-assist/issue", {
        method: "POST",
        body: payload,
      });
      renderResult(data);
      showToast("One-time release code generated.", "success");
      await loadHistory();
    } catch (err) {
      errorBox.textContent = err.message || "Could not generate release code.";
      errorBox.classList.remove("hidden");
    } finally {
      issueBtn.disabled = false;
    }
  });

  document.getElementById("btn-refresh-history").addEventListener("click", loadHistory);
  await loadHistory();
}

boot();
