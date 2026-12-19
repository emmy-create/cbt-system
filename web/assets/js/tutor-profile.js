// Tutor My Profile page controller.

import { apiRequest } from "./api.js";
import { setStoredUser } from "./auth.js";
import { initTutorShell } from "./tutor-shell.js";
import { setAlert, showToast } from "./ui.js";

async function loadProfile() {
  const alertEl = document.getElementById("profile-alert");
  try {
    const p = await apiRequest("/api/tutor/profile");
    document.getElementById("prof-full-name").value = p.full_name || "";
    document.getElementById("prof-email").value = p.email || "";
    document.getElementById("prof-department").value = p.department || "";
    document.getElementById("prof-phone").value = p.phone || "";
    document.getElementById("prof-role").value = p.role || "TUTOR";
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

async function init() {
  const shell = await initTutorShell({
    active: "profile",
    title: "My Profile",
    subtitle: "Update your personal details",
  });
  if (!shell) return;

  await loadProfile();

  document.getElementById("form-profile").addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("profile-alert");
    const btn = document.getElementById("btn-save-profile");
    setAlert(alertEl, "");
    btn.disabled = true;
    try {
      const updated = await apiRequest("/api/tutor/profile", {
        method: "PUT",
        body: {
          full_name: document.getElementById("prof-full-name").value.trim(),
          email: document.getElementById("prof-email").value.trim(),
          department: document.getElementById("prof-department").value.trim() || null,
          phone: document.getElementById("prof-phone").value.trim() || null,
        },
      });
      setStoredUser(updated);
      showToast("Profile updated.", "success");
    } catch (err) {
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });
}

init();
