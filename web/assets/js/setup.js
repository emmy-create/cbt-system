// First-run setup wizard using GET /api/setup/status and POST /api/setup.

import { apiRequest } from "./api.js";
import { loadBranding } from "./branding.js";
import { setAlert } from "./ui.js";

const alertEl = document.getElementById("setup-alert");
const form = document.getElementById("form-setup");
const submitBtn = document.getElementById("btn-setup-submit");
const primaryPicker = document.getElementById("primary-picker");
const primaryInput = document.getElementById("primary-colour");
const accentPicker = document.getElementById("accent-picker");
const accentInput = document.getElementById("accent-colour");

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

linkColourPair(primaryPicker, primaryInput);
linkColourPair(accentPicker, accentInput);

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  setAlert(alertEl, "");

  const fd = new FormData();
  fd.append("institution_name", document.getElementById("inst-name").value.trim());
  fd.append("primary_colour", primaryInput.value.trim());
  fd.append("accent_colour", accentInput.value.trim());
  fd.append("admin_full_name", document.getElementById("admin-name").value.trim());
  fd.append("admin_email", document.getElementById("admin-email").value.trim());
  fd.append("admin_password", document.getElementById("admin-password").value);

  const fileInput = document.getElementById("setup-logo");
  if (fileInput.files && fileInput.files[0]) {
    fd.append("logo", fileInput.files[0]);
  }

  submitBtn.disabled = true;
  submitBtn.textContent = "Completing setup...";
  try {
    await apiRequest("/api/setup", {
      method: "POST",
      body: fd,
      auth: false,
      redirectOn401: false,
    });
    setAlert(alertEl, "Setup complete! Redirecting to login...", "success");
    window.setTimeout(() => {
      window.location.href = "/auth/login.html";
    }, 900);
  } catch (err) {
    setAlert(alertEl, err.message, "error");
    submitBtn.disabled = false;
    submitBtn.textContent = "Complete Setup";
  }
});

async function init() {
  await loadBranding();
  try {
    const status = await apiRequest("/api/setup/status", { auth: false, redirectOn401: false });
    if (status && status.setup_complete) {
      setAlert(alertEl, "Initial setup has already been completed. Redirecting to login...", "info");
      submitBtn.disabled = true;
      window.setTimeout(() => {
        window.location.href = "/auth/login.html";
      }, 1200);
    }
  } catch (_err) {
    // Let user retry manually.
  }
}

init();
