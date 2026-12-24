// Login page controller: branding, setup redirect, Student & Staff tabs.

import { apiRequest, setToken } from "./api.js";
import { getStoredUser, setStoredUser } from "./auth.js";
import { brandLogoUrl, getLogoInitials, loadBranding } from "./branding.js";
import { escapeHtml, setAlert } from "./ui.js";

const tabStudent = document.getElementById("tab-student");
const tabStaff = document.getElementById("tab-staff");
const formStudent = document.getElementById("form-student");
const formStaff = document.getElementById("form-staff");
const alertEl = document.getElementById("login-alert");
const logoSlot = document.getElementById("auth-logo-slot");

function renderLogo(branding) {
  const src = brandLogoUrl(branding);
  if (src) {
    logoSlot.innerHTML = `<img class="auth-logo" src="${escapeHtml(src)}" alt="${escapeHtml(branding.institution_name)} logo">`;
  } else {
    logoSlot.innerHTML = `<div class="auth-logo-fallback">${escapeHtml(getLogoInitials(branding.institution_name))}</div>`;
  }
}

function selectTab(mode) {
  setAlert(alertEl, "");
  const isStudent = mode === "student";
  tabStudent.classList.toggle("is-active", isStudent);
  tabStaff.classList.toggle("is-active", !isStudent);
  tabStudent.setAttribute("aria-selected", String(isStudent));
  tabStaff.setAttribute("aria-selected", String(!isStudent));
  formStudent.classList.toggle("hidden", !isStudent);
  formStaff.classList.toggle("hidden", isStudent);
  if (isStudent) {
    document.getElementById("student-matric").focus();
  } else {
    document.getElementById("staff-email").focus();
  }
}

tabStudent.addEventListener("click", () => selectTab("student"));
tabStaff.addEventListener("click", () => selectTab("staff"));

const studentMatricInput = document.getElementById("student-matric");
if (studentMatricInput) {
  studentMatricInput.addEventListener("input", () => {
    const pos = studentMatricInput.selectionStart;
    const upper = studentMatricInput.value.toUpperCase();
    if (studentMatricInput.value !== upper) {
      studentMatricInput.value = upper;
      try {
        studentMatricInput.setSelectionRange(pos, pos);
      } catch (_err) {
        // Ignore selection errors on unsupported input types.
      }
    }
  });
}

formStudent.addEventListener("submit", async (event) => {
  event.preventDefault();
  setAlert(alertEl, "");
  const input = document.getElementById("student-matric");
  const normalized = input.value.trim().toUpperCase();
  input.value = normalized;
  const submitBtn = document.getElementById("btn-student-login");

  if (!normalized) {
    setAlert(alertEl, "Please enter your Matric Number.", "error");
    return;
  }

  submitBtn.disabled = true;
  submitBtn.textContent = "Signing in...";
  try {
    const result = await apiRequest("/api/auth/student-login", {
      method: "POST",
      body: { matric_number: normalized },
      auth: false,
      redirectOn401: false,
    });
    setToken(result.access_token);
    setStoredUser({
      role: result.role,
      student_id: result.student_id,
      full_name: result.full_name,
      matric_number: result.matric_number,
      department: result.department,
      level: result.level,
    });
    window.location.href = "/student/dashboard.html";
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Login as Student";
  }
});

formStaff.addEventListener("submit", async (event) => {
  event.preventDefault();
  setAlert(alertEl, "");
  const email = document.getElementById("staff-email").value.trim();
  const password = document.getElementById("staff-password").value;
  const submitBtn = document.getElementById("btn-staff-login");

  if (!email || !password) {
    setAlert(alertEl, "Please enter both your login email and password.", "error");
    return;
  }

  submitBtn.disabled = true;
  submitBtn.textContent = "Signing in...";
  try {
    const result = await apiRequest("/api/auth/staff-login", {
      method: "POST",
      body: { email, password },
      auth: false,
      redirectOn401: false,
    });
    setToken(result.access_token);
    setStoredUser({
      role: result.role,
      full_name: result.full_name,
      email: result.email,
      password_prompt_pending: result.password_prompt_pending,
    });
    if (result.role === "ADMIN") {
      window.location.href = "/admin/dashboard.html";
      return;
    }
    if (result.role === "TUTOR") {
      window.location.href = "/tutor/dashboard.html";
      return;
    }
    setAlert(alertEl, "Unsupported account role.", "error");
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Login";
  }
});

async function checkPublicLicence() {
  const panel = document.getElementById("licence-recovery-panel");
  if (!panel) return;
  try {
    const lic = await apiRequest("/api/licence/public-status", { auth: false, redirectOn401: false });
    if (lic && lic.allows_writes) {
      panel.classList.add("hidden");
      return;
    }
    document.getElementById("lic-rec-title").textContent = `Licence ${lic?.status_label || "Required"}`;
    document.getElementById("lic-rec-message").textContent = lic?.message || "A valid signed licence is required.";
    document.getElementById("lic-rec-machine-id").value = lic?.machine_id || "";
    panel.classList.remove("hidden");

    document.getElementById("btn-lic-rec-copy")?.addEventListener("click", async () => {
      const inp = document.getElementById("lic-rec-machine-id");
      const val = (inp?.value || "").trim();
      if (!val) return;
      try {
        await navigator.clipboard.writeText(val);
      } catch (_err) {
        inp.select();
        document.execCommand("copy");
      }
      const msg = document.getElementById("lic-rec-upload-msg");
      if (msg) msg.textContent = "Machine ID copied.";
    });

    document.getElementById("form-lic-rec-upload")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fileInput = document.getElementById("lic-rec-file");
      const msg = document.getElementById("lic-rec-upload-msg");
      const file = fileInput?.files && fileInput.files[0];
      if (!file) {
        if (msg) msg.textContent = "Please choose a .lic or .json licence file.";
        return;
      }
      const fd = new FormData();
      fd.append("file", file);
      const btn = document.getElementById("btn-lic-rec-upload");
      if (btn) btn.disabled = true;
      try {
        await apiRequest("/api/licence/upload", {
          method: "POST",
          body: fd,
          auth: false,
          redirectOn401: false,
        });
        if (msg) msg.textContent = "Licence activated! Reloading...";
        window.setTimeout(() => window.location.reload(), 600);
      } catch (err) {
        if (msg) msg.textContent = err.message;
      } finally {
        if (btn) btn.disabled = false;
      }
    });
  } catch (_err) {
    // Keep login usable if public licence check fails.
  }
}

async function init() {
  const branding = await loadBranding();
  document.title = `Login | ${branding.institution_name} CBT`;
  renderLogo(branding);
  await checkPublicLicence();

  const collectorLinkWrap = document.getElementById("collector-link-wrap");
  if (collectorLinkWrap && branding.registration_enabled === false) {
    collectorLinkWrap.classList.add("hidden");
  }

  try {
    const setup = await apiRequest("/api/setup/status", { auth: false, redirectOn401: false });
    if (setup && setup.setup_complete === false) {
      window.location.href = "/auth/setup.html";
      return;
    }
  } catch (_err) {
    // Allow login page to stay visible if status check fails.
  }

  const existing = getStoredUser();
  if (existing && (existing.role === "ADMIN" || existing.role === "TUTOR") && localStorage.getItem("cbt_access_token")) {
    try {
      const me = await apiRequest("/api/auth/me", { redirectOn401: false });
      if (me && me.role === "ADMIN") {
        window.location.href = "/admin/dashboard.html";
      } else if (me && me.role === "TUTOR") {
        window.location.href = "/tutor/dashboard.html";
      }
    } catch (_err) {
      setToken("");
      setStoredUser(null);
    }
  }
}

init();
