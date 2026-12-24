// Admin Settings page controller: change own password, colours, period mode, registration switch,
// and hidden Owner Access unlock card (revealed by clicking the Settings heading 5 times).

import { apiRequest } from "./api.js";
import { setStoredUser } from "./auth.js";
import { applyBrandingTokens } from "./branding.js";
import { initAdminShell } from "./shell.js";
import { ICONS, setAlert, showToast } from "./ui.js";

const OWNER_TOKEN_KEY = "cbt_owner_token";

function linkColourPair(picker, text) {
  picker.addEventListener("input", () => {
    text.value = picker.value;
  });
  text.addEventListener("input", () => {
    if (/^#[0-9a-fA-F]{6}$/.test(text.value.trim())) {
      picker.value = text.value.trim();
    }
  });
}

async function copyText(inputEl) {
  const value = (inputEl?.value || "").trim();
  if (!value) return;
  try {
    await navigator.clipboard.writeText(value);
    showToast("Machine ID copied.", "success");
  } catch (_err) {
    inputEl.select();
    document.execCommand("copy");
    showToast("Machine ID copied.", "success");
  }
}

async function loadOwnerStatus() {
  const alertEl = document.getElementById("owner-alert");
  const loginForm = document.getElementById("form-owner-login");
  const resetForm = document.getElementById("form-owner-reset");
  const backBtn = document.getElementById("btn-back-to-owner-login");
  const machineInput = document.getElementById("owner-reset-machine-id");
  const lockHint = document.getElementById("owner-lock-hint");

  setAlert(alertEl, "");
  try {
    const status = await apiRequest("/api/owner/status");
    if (machineInput) machineInput.value = status.machine_id || "";

    if (status.session_active && sessionStorage.getItem(OWNER_TOKEN_KEY)) {
      window.location.href = "/admin/owner.html";
      return;
    }

    if (!status.configured) {
      loginForm.classList.add("hidden");
      resetForm.classList.remove("hidden");
      if (backBtn) backBtn.classList.add("hidden");
      setAlert(
        alertEl,
        "Owner password is not set up yet. Upload a signed owner-reset file from the licence tool to create it.",
        "info"
      );
      return;
    }

    resetForm.classList.add("hidden");
    loginForm.classList.remove("hidden");
    if (backBtn) backBtn.classList.remove("hidden");

    if (status.locked) {
      setAlert(
        alertEl,
        "Owner Access is temporarily locked due to too many failed attempts. Try again later or use a signed reset file.",
        "error"
      );
    } else if (lockHint) {
      lockHint.textContent = `Minimum 9 characters. ${status.remaining_attempts} attempt(s) remaining before 15-minute lockout.`;
    }
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

function bindOwnerCard() {
  const card = document.getElementById("owner-access-card");
  const heading = document.querySelector("h1.topbar__title");
  if (!card || !heading) return;

  let clickCount = 0;
  let clickTimer = null;

  heading.addEventListener("click", async () => {
    clickCount += 1;
    if (clickTimer) clearTimeout(clickTimer);
    clickTimer = setTimeout(() => {
      clickCount = 0;
    }, 3000);

    if (clickCount >= 5) {
      clickCount = 0;
      if (clickTimer) clearTimeout(clickTimer);
      card.classList.remove("hidden");
      await loadOwnerStatus();
      card.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  });

  document.getElementById("btn-hide-owner-card")?.addEventListener("click", () => {
    card.classList.add("hidden");
    setAlert(document.getElementById("owner-alert"), "");
  });

  document.getElementById("btn-show-owner-reset")?.addEventListener("click", () => {
    document.getElementById("form-owner-login").classList.add("hidden");
    document.getElementById("form-owner-reset").classList.remove("hidden");
    document.getElementById("btn-back-to-owner-login").classList.remove("hidden");
    setAlert(document.getElementById("owner-alert"), "");
  });

  document.getElementById("btn-back-to-owner-login")?.addEventListener("click", () => {
    document.getElementById("form-owner-reset").classList.add("hidden");
    document.getElementById("form-owner-login").classList.remove("hidden");
    setAlert(document.getElementById("owner-alert"), "");
  });

  document.getElementById("btn-copy-owner-machine-id")?.addEventListener("click", () => {
    copyText(document.getElementById("owner-reset-machine-id"));
  });

  document.getElementById("form-owner-login")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("owner-alert");
    const pwInput = document.getElementById("owner-password-input");
    const password = pwInput.value;
    setAlert(alertEl, "");

    if (!password) {
      setAlert(alertEl, "Please enter the owner password.", "error");
      return;
    }

    const btn = document.getElementById("btn-owner-unlock");
    btn.disabled = true;
    try {
      const res = await apiRequest("/api/owner/login", {
        method: "POST",
        body: { password },
      });
      pwInput.value = "";
      sessionStorage.setItem(OWNER_TOKEN_KEY, res.owner_token);
      window.location.href = "/admin/owner.html";
    } catch (err) {
      pwInput.value = "";
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("form-owner-reset")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("owner-alert");
    const fileInput = document.getElementById("owner-reset-file");
    const newPw = document.getElementById("owner-reset-new-pw").value;
    const confirmPw = document.getElementById("owner-reset-confirm-pw").value;
    setAlert(alertEl, "");

    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      setAlert(alertEl, "Please select a signed .reset or .json file.", "error");
      return;
    }
    if (newPw.length < 9) {
      setAlert(alertEl, "Owner password must be at least 9 characters long.", "error");
      return;
    }
    if (newPw !== confirmPw) {
      setAlert(alertEl, "New owner password and confirmation do not match.", "error");
      return;
    }

    const fd = new FormData();
    fd.append("reset_file", file);
    fd.append("new_password", newPw);

    const btn = document.getElementById("btn-owner-reset-submit");
    btn.disabled = true;
    try {
      const res = await apiRequest("/api/owner/reset", {
        method: "POST",
        body: fd,
      });
      fileInput.value = "";
      document.getElementById("owner-reset-new-pw").value = "";
      document.getElementById("owner-reset-confirm-pw").value = "";
      await loadOwnerStatus();
      setAlert(alertEl, res.message || "Owner password has been set.", "success");
      showToast("Owner password set.", "success");
    } catch (err) {
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });
}

async function init() {
  const ctx = await initAdminShell({
    active: "settings",
    title: "Settings",
    subtitle: "Account security and institution preferences",
  });
  if (!ctx) return;

  const { user, branding } = ctx;
  document.getElementById("icon-lock").innerHTML = ICONS.lock;
  document.getElementById("icon-palette").innerHTML = ICONS.palette;
  document.getElementById("icon-cloud").innerHTML = ICONS.cloud;
  const ownerIcon = document.getElementById("icon-owner-shield");
  if (ownerIcon) ownerIcon.innerHTML = ICONS.shield || ICONS.lock;

  bindOwnerCard();
  await loadRegistrationSetting();
  await loadPeriodSetting();

  // Fill colours form
  const primaryInput = document.getElementById("brand-primary");
  const primaryPicker = document.getElementById("brand-primary-picker");
  const accentInput = document.getElementById("brand-accent");
  const accentPicker = document.getElementById("brand-accent-picker");

  primaryInput.value = branding.primary_colour || "#1d4ed8";
  if (/^#[0-9a-fA-F]{6}$/.test(primaryInput.value)) primaryPicker.value = primaryInput.value;
  accentInput.value = branding.accent_colour || "#ffffff";
  if (/^#[0-9a-fA-F]{6}$/.test(accentInput.value)) accentPicker.value = accentInput.value;

  linkColourPair(primaryPicker, primaryInput);
  linkColourPair(accentPicker, accentInput);

  // Change password handler
  document.getElementById("form-change-password").addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("pw-alert");
    setAlert(alertEl, "");

    const currentPassword = document.getElementById("pw-current").value;
    const newPassword = document.getElementById("pw-new").value;
    const confirmPassword = document.getElementById("pw-confirm").value;

    if (!currentPassword || !newPassword || !confirmPassword) {
      setAlert(alertEl, "All password fields are required.", "error");
      return;
    }
    if (newPassword.length < 9) {
      setAlert(alertEl, "New password must be at least 9 characters long.", "error");
      return;
    }
    if (newPassword !== confirmPassword) {
      setAlert(alertEl, "New password and confirmation do not match.", "error");
      return;
    }

    const btn = document.getElementById("btn-update-password");
    btn.disabled = true;
    try {
      await apiRequest("/api/auth/change-password", {
        method: "POST",
        body: { current_password: currentPassword, new_password: newPassword },
      });
      user.password_prompt_pending = false;
      setStoredUser(user);
      document.getElementById("pw-current").value = "";
      document.getElementById("pw-new").value = "";
      document.getElementById("pw-confirm").value = "";
      setAlert(alertEl, "Password updated successfully.", "success");
      showToast("Password updated.", "success");
    } catch (err) {
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  // Save theme colours only (school name and logo are locked to the signed licence)
  document.getElementById("form-branding").addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("brand-alert");
    setAlert(alertEl, "");

    const fd = new FormData();
    fd.append("primary_colour", primaryInput.value.trim());
    fd.append("accent_colour", accentInput.value.trim());

    const btn = document.getElementById("btn-save-branding");
    btn.disabled = true;
    try {
      const updated = await apiRequest("/api/admin/branding", {
        method: "POST",
        body: fd,
      });
      applyBrandingTokens(updated);
      setAlert(alertEl, "Theme colours saved and applied.", "success");
      showToast("Theme colours updated.", "success");
    } catch (err) {
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });
}

function renderRegistrationSetting(enabled) {
  const toggle = document.getElementById("toggle-registration-enabled");
  const label = document.getElementById("toggle-registration-label");
  const badge = document.getElementById("reg-status-badge");
  if (!toggle) return;
  const isOn = Boolean(enabled);
  toggle.checked = isOn;
  if (label) label.textContent = isOn ? "ON" : "OFF";
  if (badge) {
    badge.textContent = isOn ? "ON" : "OFF";
    badge.className = `badge ${isOn ? "badge--active" : "badge--archived"}`;
  }
}

async function loadRegistrationSetting() {
  const toggle = document.getElementById("toggle-registration-enabled");
  const alertEl = document.getElementById("reg-alert");
  if (!toggle) return;
  try {
    const res = await apiRequest("/api/admin/registration-setting");
    renderRegistrationSetting(res.registration_enabled);
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }

  toggle.addEventListener("change", async () => {
    const desired = toggle.checked;
    setAlert(alertEl, "");
    toggle.disabled = true;
    try {
      const updated = await apiRequest("/api/admin/registration-setting", {
        method: "POST",
        body: { registration_enabled: desired },
      });
      renderRegistrationSetting(updated.registration_enabled);
      showToast(
        updated.registration_enabled
          ? "Student registration turned ON."
          : "Student registration turned OFF.",
        "success"
      );
    } catch (err) {
      renderRegistrationSetting(!desired);
      setAlert(alertEl, err.message, "error");
    } finally {
      toggle.disabled = false;
    }
  });
}

function renderPeriodSetting(periodType, periodLabel) {
  const select = document.getElementById("select-period-type");
  const badge = document.getElementById("period-mode-badge");
  if (select) select.value = periodType || "SEMESTER";
  if (badge) badge.textContent = periodLabel || (periodType === "TERM" ? "Term" : "Semester");
}

async function loadPeriodSetting() {
  const select = document.getElementById("select-period-type");
  const btn = document.getElementById("btn-save-period-type");
  const alertEl = document.getElementById("period-alert");
  if (!select || !btn) return;
  try {
    const res = await apiRequest("/api/admin/period-setting");
    renderPeriodSetting(res.period_type, res.period_label);
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }

  btn.addEventListener("click", async () => {
    setAlert(alertEl, "");
    btn.disabled = true;
    try {
      const updated = await apiRequest("/api/admin/period-setting", {
        method: "POST",
        body: { period_type: select.value },
      });
      renderPeriodSetting(updated.period_type, updated.period_label);
      setAlert(
        alertEl,
        `Period type set to ${updated.period_label}. New sessions will use ${updated.period_label} mode.`,
        "success"
      );
      showToast(`Switched to ${updated.period_label} mode.`, "success");
    } catch (err) {
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });
}

init();
