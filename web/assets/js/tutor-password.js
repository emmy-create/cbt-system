// Tutor Change Password page controller.

import { apiRequest } from "./api.js";
import { getStoredUser, setStoredUser } from "./auth.js";
import { initTutorShell } from "./tutor-shell.js";
import { setAlert, showToast } from "./ui.js";

async function init() {
  const shell = await initTutorShell({
    active: "password",
    title: "Change Password",
    subtitle: "Keep your account secure (minimum 9 characters)",
  });
  if (!shell) return;

  document.getElementById("form-password").addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("password-alert");
    const btn = document.getElementById("btn-change-password");
    setAlert(alertEl, "");

    const current_password = document.getElementById("pw-current").value;
    const new_password = document.getElementById("pw-new").value;
    const confirm_password = document.getElementById("pw-confirm").value;

    if (new_password !== confirm_password) {
      setAlert(alertEl, "New password and confirmation do not match.", "error");
      return;
    }

    btn.disabled = true;
    try {
      await apiRequest("/api/tutor/change-password", {
        method: "POST",
        body: { current_password, new_password, confirm_password },
      });
      const stored = getStoredUser();
      if (stored) {
        stored.password_prompt_pending = false;
        setStoredUser(stored);
      }
      document.getElementById("form-password").reset();
      showToast("Password updated.", "success");
      setAlert(alertEl, "Your password has been updated successfully.", "success");
    } catch (err) {
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });
}

init();
