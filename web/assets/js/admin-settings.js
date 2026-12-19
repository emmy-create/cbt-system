// Admin Settings page controller: change own password & update branding.

import { apiRequest } from "./api.js";
import { setStoredUser } from "./auth.js";
import { applyBrandingTokens, brandLogoUrl, getLogoInitials } from "./branding.js";
import { initAdminShell, updateSidebarLogo } from "./shell.js";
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

init();
