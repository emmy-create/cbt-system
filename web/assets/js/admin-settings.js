// Admin Settings page controller: change own password & update branding.

import { apiRequest } from "./api.js";
import { setStoredUser } from "./auth.js";
import { applyBrandingTokens, brandLogoUrl, getLogoInitials } from "./branding.js";
import { initAdminShell, renderAdminLicenceBanner, updateSidebarLogo } from "./shell.js";
import { escapeHtml, ICONS, setAlert, showToast } from "./ui.js";

function renderLogoPreview(branding) {
  const slot = document.getElementById("brand-logo-preview-slot");
  const src = brandLogoUrl(branding);
  if (src) {
    slot.innerHTML = `<img class="logo-preview__img" src="${escapeHtml(src)}" alt="Institution logo">`;
  } else {
    slot.innerHTML = `<div class="auth-logo-fallback" style="margin:0;width:52px;height:52px;font-size:1.05rem;">${escapeHtml(getLogoInitials(branding.institution_name))}</div>`;
  }
}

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

async function init() {
  const ctx = await initAdminShell({
    active: "settings",
    title: "Settings",
    subtitle: "Account security and institution branding",
  });
  if (!ctx) return;

  const { user, branding } = ctx;
  document.getElementById("icon-lock").innerHTML = ICONS.lock;
  document.getElementById("icon-palette").innerHTML = ICONS.palette;
  document.getElementById("icon-cloud").innerHTML = ICONS.cloud;
  const licIcon = document.getElementById("icon-licence");
  if (licIcon) licIcon.innerHTML = ICONS.shield || ICONS.lock;

  await loadLicencePanel();
  bindLicenceEvents();
  await loadRegistrationSetting();
  await loadPeriodSetting();

  // Fill branding form
  const nameInput = document.getElementById("brand-name-input");
  const primaryInput = document.getElementById("brand-primary");
  const primaryPicker = document.getElementById("brand-primary-picker");
  const accentInput = document.getElementById("brand-accent");
  const accentPicker = document.getElementById("brand-accent-picker");

  nameInput.value = branding.institution_name || "";
  primaryInput.value = branding.primary_colour || "#1d4ed8";
  if (/^#[0-9a-fA-F]{6}$/.test(primaryInput.value)) primaryPicker.value = primaryInput.value;
  accentInput.value = branding.accent_colour || "#ffffff";
  if (/^#[0-9a-fA-F]{6}$/.test(accentInput.value)) accentPicker.value = accentInput.value;
  renderLogoPreview(branding);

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

  // Save branding handler
  document.getElementById("form-branding").addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("brand-alert");
    setAlert(alertEl, "");

    const fd = new FormData();
    fd.append("institution_name", nameInput.value.trim());
    fd.append("primary_colour", primaryInput.value.trim());
    fd.append("accent_colour", accentInput.value.trim());
    const fileInput = document.getElementById("brand-logo-file");
    if (fileInput.files && fileInput.files[0]) {
      fd.append("logo", fileInput.files[0]);
    }

    const btn = document.getElementById("btn-save-branding");
    btn.disabled = true;
    try {
      const updated = await apiRequest("/api/admin/branding", {
        method: "POST",
        body: fd,
      });
      applyBrandingTokens(updated);
      updateSidebarLogo(updated);
      renderLogoPreview(updated);
      document.title = `Settings | ${updated.institution_name} CBT`;
      fileInput.value = "";
      setAlert(alertEl, "Branding saved and applied.", "success");
      showToast("Branding updated.", "success");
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

function renderLicencePanel(lic) {
  const badgeSlot = document.getElementById("licence-status-badge");
  const alertEl = document.getElementById("licence-alert");
  if (!badgeSlot) return;

  let badgeClass = "badge--neutral";
  if (lic.status === "VALID") badgeClass = "badge--success";
  else if (lic.status === "EXPIRING_SOON") badgeClass = "badge--warning";
  else badgeClass = "badge--danger";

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

async function loadLicencePanel() {
  try {
    const lic = await apiRequest("/api/licence/status");
    renderLicencePanel(lic);
  } catch (err) {
    setAlert(document.getElementById("licence-alert"), err.message, "error");
  }
}

function bindLicenceEvents() {
  const copyBtn = document.getElementById("btn-copy-machine-id");
  const machineInput = document.getElementById("lic-machine-id");
  if (copyBtn && machineInput) {
    copyBtn.addEventListener("click", async () => {
      const value = machineInput.value.trim();
      if (!value) return;
      try {
        await navigator.clipboard.writeText(value);
        showToast("Machine ID copied.", "success");
      } catch (_err) {
        machineInput.select();
        document.execCommand("copy");
        showToast("Machine ID copied.", "success");
      }
    });
  }

  const form = document.getElementById("form-upload-licence");
  if (form) {
    form.addEventListener("submit", async (e) => {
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
      if (file.size > 64 * 1024) {
        setAlert(alertEl, "Licence file is too large (maximum 64 KB).", "error");
        return;
      }

      const fd = new FormData();
      fd.append("file", file);
      const btn = document.getElementById("btn-upload-licence");
      btn.disabled = true;
      try {
        const updated = await apiRequest("/api/licence/upload", {
          method: "POST",
          body: fd,
        });
        fileInput.value = "";
        renderLicencePanel(updated);
        await renderAdminLicenceBanner("settings");
        setAlert(alertEl, "Licence uploaded and activated.", "success");
        showToast("Licence activated.", "success");
      } catch (err) {
        setAlert(alertEl, err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });
  }
}

init();
