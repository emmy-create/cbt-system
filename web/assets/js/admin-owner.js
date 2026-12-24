// Dedicated Owner Access page controller: Licence & read-only signed Institution Branding,
// Change owner password, Close button, and 10-minute idle auto-lock.

import { apiRequest } from "./api.js";
import { applyBrandingTokens, brandLogoUrl, getLogoInitials } from "./branding.js";
import { initAdminShell, renderAdminLicenceBanner, updateSidebarLogo } from "./shell.js";
import { escapeHtml, ICONS, setAlert, showToast } from "./ui.js";

const OWNER_TOKEN_KEY = "cbt_owner_token";
const IDLE_MS = 10 * 60 * 1000;

let idleTimer = null;

function ownerHeaders() {
  const token = sessionStorage.getItem(OWNER_TOKEN_KEY) || "";
  return token ? { "X-CBT-Owner-Token": token } : {};
}

async function lockAndExit() {
  if (idleTimer) clearTimeout(idleTimer);
  try {
    await apiRequest("/api/owner/close", {
      method: "POST",
      headers: ownerHeaders(),
      redirectOn401: false,
    });
  } catch (_err) {
    // Still clear local owner token and leave page.
  }
  sessionStorage.removeItem(OWNER_TOKEN_KEY);
  window.location.href = "/admin/settings.html";
}

function resetIdleTimer() {
  if (idleTimer) clearTimeout(idleTimer);
  idleTimer = setTimeout(() => {
    lockAndExit();
  }, IDLE_MS);
}

function renderLicence(lic) {
  const badgeSlot = document.getElementById("licence-status-badge");
  const alertEl = document.getElementById("licence-alert");
  if (!badgeSlot) return;

  let badgeClass = "badge--danger";
  if (lic.status === "VALID") badgeClass = "badge--success";
  else if (lic.status === "EXPIRING_SOON") badgeClass = "badge--warning";

  badgeSlot.innerHTML = `<span class="badge ${badgeClass}">${escapeHtml(lic.status_label || lic.status)}</span>`;

  document.getElementById("lic-customer").textContent = lic.customer_name || "—";
  document.getElementById("lic-edition").textContent = lic.edition || "—";
  if (lic.expiry_date) {
    const suffix =
      typeof lic.days_remaining === "number"
        ? lic.days_remaining >= 0
          ? ` (${lic.days_remaining} day${lic.days_remaining === 1 ? "" : "s"} left)`
          : ` (expired ${Math.abs(lic.days_remaining)} day${Math.abs(lic.days_remaining) === 1 ? "" : "s"} ago)`
        : "";
    document.getElementById("lic-expiry").textContent = `${lic.expiry_date}${suffix}`;
  } else {
    document.getElementById("lic-expiry").textContent = lic.is_dev_licence ? "No expiry (dev mode)" : "—";
  }

  const maxT = lic.max_tutors != null ? lic.max_tutors : "Unlimited";
  const maxS = lic.max_students != null ? lic.max_students : "Unlimited";
  document.getElementById("lic-limits").textContent = `Tutors: ${maxT} · Students: ${maxS}`;
  document.getElementById("lic-features").textContent =
    Array.isArray(lic.features) && lic.features.length > 0 ? lic.features.join(", ") : "—";
  document.getElementById("lic-machine-id").value = lic.machine_id || "";

  if (!lic.allows_writes) {
    setAlert(alertEl, lic.message, "error");
  } else if (lic.warn_expiring) {
    setAlert(alertEl, lic.message, "warning");
  } else if (lic.is_dev_licence) {
    setAlert(alertEl, lic.message, "info");
  } else {
    setAlert(alertEl, "");
  }
}

function renderBranding(branding) {
  document.getElementById("owner-brand-name").textContent = branding.institution_name || "—";
  const badge = document.getElementById("brand-source-badge");
  if (badge) {
    badge.textContent =
      branding.branding_source === "licence" ? "Signed licence" : "Locked (older licence)";
  }
  const slot = document.getElementById("owner-brand-logo-slot");
  const src = brandLogoUrl(branding);
  if (src) {
    slot.innerHTML = `<img class="logo-preview__img" src="${escapeHtml(src)}?t=${Date.now()}" alt="Institution logo">`;
  } else {
    slot.innerHTML = `<div class="auth-logo-fallback" style="margin:0;width:52px;height:52px;font-size:1.05rem;">${escapeHtml(getLogoInitials(branding.institution_name))}</div>`;
  }
}

async function loadDetails() {
  try {
    const data = await apiRequest("/api/owner/details", {
      headers: ownerHeaders(),
      redirectOn401: false,
    });
    renderLicence(data.licence);
    renderBranding(data.branding);
    applyBrandingTokens(data.branding);
    updateSidebarLogo(data.branding);
  } catch (err) {
    sessionStorage.removeItem(OWNER_TOKEN_KEY);
    window.location.href = "/admin/settings.html";
  }
}

async function init() {
  if (!sessionStorage.getItem(OWNER_TOKEN_KEY)) {
    window.location.href = "/admin/settings.html";
    return;
  }

  const ctx = await initAdminShell({
    active: "settings",
    title: "Owner Access",
    subtitle: "Licence and Institution Branding",
  });
  if (!ctx) return;

  document.getElementById("icon-owner-licence").innerHTML = ICONS.shield || ICONS.lock;
  document.getElementById("icon-owner-palette").innerHTML = ICONS.palette;
  document.getElementById("icon-owner-lock").innerHTML = ICONS.lock;

  ["click", "keydown", "mousemove", "scroll"].forEach((evt) => {
    window.addEventListener(evt, resetIdleTimer, { passive: true });
  });
  resetIdleTimer();

  await loadDetails();

  document.getElementById("btn-owner-close").addEventListener("click", () => {
    lockAndExit();
  });

  document.getElementById("btn-copy-machine-id").addEventListener("click", async () => {
    const input = document.getElementById("lic-machine-id");
    const value = (input.value || "").trim();
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      showToast("Machine ID copied.", "success");
    } catch (_err) {
      input.select();
      document.execCommand("copy");
      showToast("Machine ID copied.", "success");
    }
  });

  document.getElementById("form-upload-licence").addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("licence-alert");
    const fileInput = document.getElementById("lic-file-input");
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      setAlert(alertEl, "Please choose a .lic or .json licence file.", "error");
      return;
    }
    const lowerName = file.name.toLowerCase();
    if (!lowerName.endsWith(".lic") && !lowerName.endsWith(".json")) {
      setAlert(alertEl, "Only .lic or .json licence files are allowed.", "error");
      return;
    }
    if (file.size > 1024 * 1024) {
      setAlert(alertEl, "Licence file is too large (maximum 1 MB).", "error");
      return;
    }

    const fd = new FormData();
    fd.append("file", file);
    const btn = document.getElementById("btn-upload-licence");
    btn.disabled = true;
    try {
      await apiRequest("/api/owner/licence/upload", {
        method: "POST",
        headers: ownerHeaders(),
        body: fd,
        redirectOn401: false,
      });
      fileInput.value = "";
      await loadDetails();
      await renderAdminLicenceBanner("settings");
      setAlert(alertEl, "Licence uploaded and activated.", "success");
      showToast("Licence activated.", "success");
    } catch (err) {
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("form-owner-change-pw").addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("owner-pw-alert");
    setAlert(alertEl, "");

    const currentPassword = document.getElementById("owner-pw-current").value;
    const newPassword = document.getElementById("owner-pw-new").value;
    const confirmPassword = document.getElementById("owner-pw-confirm").value;

    if (!currentPassword || !newPassword || !confirmPassword) {
      setAlert(alertEl, "All fields are required.", "error");
      return;
    }
    if (newPassword.length < 9) {
      setAlert(alertEl, "New owner password must be at least 9 characters long.", "error");
      return;
    }
    if (newPassword !== confirmPassword) {
      setAlert(alertEl, "New owner password and confirmation do not match.", "error");
      return;
    }

    const btn = document.getElementById("btn-owner-change-pw");
    btn.disabled = true;
    try {
      await apiRequest("/api/owner/change-password", {
        method: "POST",
        headers: ownerHeaders(),
        body: { current_password: currentPassword, new_password: newPassword },
        redirectOn401: false,
      });
      document.getElementById("owner-pw-current").value = "";
      document.getElementById("owner-pw-new").value = "";
      document.getElementById("owner-pw-confirm").value = "";
      setAlert(alertEl, "Owner password updated.", "success");
      showToast("Owner password updated.", "success");
    } catch (err) {
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });
}

init();
