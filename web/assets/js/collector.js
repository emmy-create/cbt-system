// Public Student Information Collector page (Phase 7).
// Plain ES module, no framework, no browser alert/confirm/prompt.

import { apiRequest } from "./api.js";
import { brandLogoUrl, getLogoInitials, loadBranding } from "./branding.js";
import { escapeHtml, setAlert } from "./ui.js";

const alertEl = document.getElementById("collector-alert");
const formCheck = document.getElementById("form-check");
const formDetails = document.getElementById("form-details");
const successPanel = document.getElementById("collector-success");

const courseSelect = document.getElementById("collector-course");
const courseHint = document.getElementById("course-hint");
const matricInput = document.getElementById("collector-matric");
const btnCheck = document.getElementById("btn-check-matric");

const summaryCourse = document.getElementById("summary-course");
const summaryMatric = document.getElementById("summary-matric");
const surnameInput = document.getElementById("collector-surname");
const otherNamesInput = document.getElementById("collector-other-names");
const departmentInput = document.getElementById("collector-department");
const levelSelect = document.getElementById("collector-level");
const btnBack = document.getElementById("btn-back");
const btnSubmit = document.getElementById("btn-submit-registration");

const successMessage = document.getElementById("success-message");
const successCourse = document.getElementById("success-course");
const successMatric = document.getElementById("success-matric");
const successName = document.getElementById("success-name");
const successDept = document.getElementById("success-dept");
const successLevel = document.getElementById("success-level");
const btnAnother = document.getElementById("btn-register-another");

let openCourses = [];
let selectedCourse = null;
let normalizedMatric = "";

function normalizeMatricLocal(raw) {
  return String(raw ?? "").trim().toUpperCase();
}

matricInput.addEventListener("input", () => {
  const pos = matricInput.selectionStart;
  const upper = matricInput.value.toUpperCase();
  if (matricInput.value !== upper) {
    matricInput.value = upper;
    try {
      matricInput.setSelectionRange(pos, pos);
    } catch (_err) {
      // Ignore selection errors.
    }
  }
});

function showStep(step) {
  formCheck.classList.toggle("hidden", step !== 1);
  formDetails.classList.toggle("hidden", step !== 2);
  successPanel.classList.toggle("hidden", step !== 3);
}

function formatCourseLabel(course) {
  const sessionPart = course.session_name ? ` (${course.session_name} - ${course.semester_name})` : "";
  return `${course.code} — ${course.title}${sessionPart}`;
}

async function initBranding() {
  try {
    const branding = await loadBranding();
    document.title = `Student Registration | ${branding.institution_name}`;
    const slot = document.getElementById("collector-logo-slot");
    if (slot) {
      const logoSrc = brandLogoUrl(branding);
      if (logoSrc) {
        slot.innerHTML = `<img src="${escapeHtml(logoSrc)}" alt="${escapeHtml(branding.institution_name)} logo" class="auth-logo">`;
      } else {
        slot.innerHTML = `<div class="auth-logo-fallback">${escapeHtml(getLogoInitials(branding.institution_name))}</div>`;
      }
    }
  } catch (_err) {
    // Keep default branding text if branding request fails.
  }
}

async function loadDepartments() {
  try {
    const data = await apiRequest("/api/collector/departments", { auth: false });
    const items = Array.isArray(data?.items) ? data.items : [];
    const options = [`<option value="">Select department (e.g. Computer Science)</option>`];
    for (const d of items) {
      options.push(`<option value="${escapeHtml(d.name)}">${escapeHtml(d.name)}</option>`);
    }
    departmentInput.innerHTML = options.join("");
  } catch (_err) {
    departmentInput.innerHTML = `<option value="">Select department (e.g. Computer Science)</option>`;
  }
}

async function loadOpenCourses() {
  courseSelect.disabled = true;
  btnCheck.disabled = true;
  courseSelect.innerHTML = `<option value="">Loading open courses...</option>`;
  try {
    const data = await apiRequest("/api/collector/courses", { auth: false });
    openCourses = Array.isArray(data?.courses) ? data.courses : [];
    if (openCourses.length === 0) {
      courseSelect.innerHTML = `<option value="">No courses open for registration</option>`;
      courseHint.textContent = "Ask your tutor to turn Registration open for your course.";
      return;
    }
    courseSelect.innerHTML = [
      `<option value="">Select a course</option>`,
      ...openCourses.map(
        (c) => `<option value="${c.id}">${escapeHtml(formatCourseLabel(c))}</option>`
      ),
    ].join("");
    courseHint.textContent = "Only courses with Registration open are listed.";
    courseSelect.disabled = false;
    btnCheck.disabled = false;
  } catch (err) {
    courseSelect.innerHTML = `<option value="">Unable to load courses</option>`;
    setAlert(alertEl, err?.message || "Could not load open courses.", "error");
  }
}

formCheck.addEventListener("submit", async (event) => {
  event.preventDefault();
  setAlert(alertEl, "");

  const courseId = Number(courseSelect.value);
  if (!courseId) {
    setAlert(alertEl, "Please select a course.", "error");
    courseSelect.focus();
    return;
  }

  const matric = normalizeMatricLocal(matricInput.value);
  if (!matric) {
    setAlert(alertEl, "Please enter your matric number.", "error");
    matricInput.focus();
    return;
  }
  matricInput.value = matric;

  btnCheck.disabled = true;
  try {
    const qs = new URLSearchParams({ course_id: String(courseId), matric_number: matric });
    const res = await apiRequest(`/api/collector/check-matric?${qs.toString()}`, { auth: false });
    if (res.already_registered) {
      setAlert(alertEl, "Already registered", "error");
      return;
    }
    selectedCourse = openCourses.find((c) => Number(c.id) === courseId) || {
      id: courseId,
      code: res.course_code || "",
      title: "",
    };
    normalizedMatric = res.normalized_matric || matric;
    summaryCourse.textContent = selectedCourse.title
      ? formatCourseLabel(selectedCourse)
      : selectedCourse.code;
    summaryMatric.textContent = normalizedMatric;
    showStep(2);
    surnameInput.focus();
  } catch (err) {
    setAlert(alertEl, err?.message || "Could not verify matric number.", "error");
  } finally {
    btnCheck.disabled = false;
  }
});

btnBack.addEventListener("click", () => {
  setAlert(alertEl, "");
  showStep(1);
});

formDetails.addEventListener("submit", async (event) => {
  event.preventDefault();
  setAlert(alertEl, "");

  const surname = surnameInput.value.trim();
  const otherNames = otherNamesInput.value.trim();
  const department = departmentInput.value.trim();
  const level = Number(levelSelect.value);

  if (!surname) {
    setAlert(alertEl, "Surname is required.", "error");
    surnameInput.focus();
    return;
  }
  if (!otherNames) {
    setAlert(alertEl, "Other names are required.", "error");
    otherNamesInput.focus();
    return;
  }
  if (!department) {
    setAlert(alertEl, "Department is required.", "error");
    departmentInput.focus();
    return;
  }
  if (![100, 200, 300, 400, 500].includes(level)) {
    setAlert(alertEl, "Please select a level between 100 and 500.", "error");
    levelSelect.focus();
    return;
  }

  btnSubmit.disabled = true;
  try {
    const res = await apiRequest("/api/collector/register", {
      method: "POST",
      auth: false,
      body: {
        course_id: selectedCourse.id,
        matric_number: normalizedMatric,
        surname,
        other_names: otherNames,
        department,
        level,
      },
    });
    successMessage.textContent = res.message || `Registration successful for ${res.course_code}.`;
    successCourse.textContent = `${res.course_code} — ${res.course_title}`;
    successMatric.textContent = res.matric_number;
    successName.textContent = res.full_name;
    successDept.textContent = res.department;
    successLevel.textContent = String(res.level);
    showStep(3);
  } catch (err) {
    setAlert(alertEl, err?.message || "Registration failed. Please try again.", "error");
  } finally {
    btnSubmit.disabled = false;
  }
});

btnAnother.addEventListener("click", async () => {
  setAlert(alertEl, "");
  formCheck.reset();
  formDetails.reset();
  selectedCourse = null;
  normalizedMatric = "";
  showStep(1);
  await loadOpenCourses();
});

async function start() {
  await initBranding();
  try {
    const branding = await apiRequest("/api/branding", { auth: false, redirectOn401: false });
    if (branding && branding.registration_enabled === false) {
      formCheck.classList.add("hidden");
      formDetails.classList.add("hidden");
      successPanel.classList.add("hidden");
      setAlert(alertEl, "Registration is closed", "error");
      return;
    }
  } catch (_err) {
    // Fall through to courses check which also enforces the master switch.
  }
  await loadOpenCourses();
  await loadDepartments();
  showStep(1);
}

start();
