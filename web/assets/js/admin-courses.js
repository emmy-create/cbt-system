// Admin Course Catalogue controller: create unclaimed courses, release, reassign.

import { apiRequest, buildQuery } from "./api.js";
import { initAdminShell } from "./shell.js";
import { confirmDialog, escapeHtml, openModal, setAlert, showToast } from "./ui.js";

let periodLabel = "Semester";
let sessions = [];
let departments = [];
let tutors = [];
let courses = [];

function getAllPeriods(sessionId = "") {
  const list = [];
  for (const s of sessions) {
    if (sessionId && String(s.id) !== String(sessionId)) continue;
    for (const sem of s.semesters || []) {
      list.push({ id: sem.id, name: sem.name, session_id: s.id, session_name: s.name });
    }
  }
  return list;
}

function populateSessionFilters() {
  const sessSelect = document.getElementById("filter-session");
  const curSess = sessSelect.value;
  sessSelect.innerHTML = `<option value="">All Sessions</option>` +
    sessions.map((s) => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join("");
  sessSelect.value = curSess;

  populatePeriodFilter();
}

function populatePeriodFilter() {
  const sessId = document.getElementById("filter-session").value;
  const perSelect = document.getElementById("filter-period");
  const curPer = perSelect.value;
  const periods = getAllPeriods(sessId);
  perSelect.innerHTML = `<option value="">All ${escapeHtml(periodLabel)}s</option>` +
    periods.map((p) => `<option value="${p.id}">${escapeHtml(sessId ? p.name : `${p.session_name} - ${p.name}`)}</option>`).join("");
  perSelect.value = periods.some((p) => String(p.id) === String(curPer)) ? curPer : "";
}

function renderTable() {
  const countEl = document.getElementById("courses-count");
  const tbody = document.getElementById("courses-tbody");
  countEl.textContent = `(${courses.length})`;

  if (!courses.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state"><strong>No courses found</strong>Click "+ New Course" to add a course to the catalogue.</td></tr>`;
    return;
  }

  tbody.innerHTML = courses
    .map((c) => {
      const tutorCell = c.claimed
        ? `<span class="badge badge--active">Claimed</span> ${escapeHtml(c.tutor_name || c.tutor_email || "")}`
        : `<span class="badge badge--neutral">Unclaimed</span>`;
      const releaseBtn = c.claimed
        ? `<button type="button" class="btn btn--outline btn--sm" data-release="${c.id}">Release</button>`
        : "";
      return `
        <tr>
          <td><strong>${escapeHtml(c.code)}</strong></td>
          <td>${escapeHtml(c.title)}</td>
          <td>${escapeHtml(c.department || "—")}</td>
          <td>${escapeHtml(c.session_name)} &middot; ${escapeHtml(c.semester_name)}</td>
          <td>${tutorCell}</td>
          <td>${c.student_count} / ${c.exam_count}</td>
          <td style="text-align:right;white-space:nowrap;">
            ${releaseBtn}
            <button type="button" class="btn btn--outline btn--sm" data-reassign="${c.id}">${c.claimed ? "Reassign" : "Assign"}</button>
          </td>
        </tr>`;
    })
    .join("");

  tbody.querySelectorAll("[data-release]").forEach((btn) => {
    btn.addEventListener("click", () => handleRelease(Number(btn.dataset.release)));
  });
  tbody.querySelectorAll("[data-reassign]").forEach((btn) => {
    btn.addEventListener("click", () => openReassignModal(Number(btn.dataset.reassign)));
  });
}

async function loadCourses() {
  const alertEl = document.getElementById("courses-alert");
  setAlert(alertEl, "");
  const query = buildQuery({
    session_id: document.getElementById("filter-session").value || undefined,
    semester_id: document.getElementById("filter-period").value || undefined,
    claim_status: document.getElementById("filter-status").value || "all",
  });
  try {
    const res = await apiRequest(`/api/admin/courses${query}`);
    courses = res.items || [];
    renderTable();
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

async function loadMeta() {
  const [sessRes, deptRes, tutorRes] = await Promise.all([
    apiRequest("/api/admin/sessions"),
    apiRequest("/api/departments"),
    apiRequest("/api/admin/tutors?status=ACTIVE&page_size=200"),
  ]);
  sessions = sessRes.items || [];
  departments = deptRes.items || [];
  tutors = tutorRes.items || [];
  populateSessionFilters();
}

function openNewCourseModal() {
  const periods = getAllPeriods("");
  if (!periods.length) {
    setAlert(
      document.getElementById("courses-alert"),
      `Create a session and ${periodLabel.toLowerCase()} first before adding catalogue courses.`,
      "warning"
    );
    return;
  }

  const periodOpts = periods
    .map((p) => `<option value="${p.id}">${escapeHtml(p.session_name)} — ${escapeHtml(p.name)}</option>`)
    .join("");
  const deptOpts = `<option value="">Select department...</option>` +
    departments.map((d) => `<option value="${escapeHtml(d.name)}">${escapeHtml(d.name)}</option>`).join("");

  openModal({
    title: "New Catalogue Course",
    subtitle: `Unclaimed courses appear in tutors' New Course pick list for the selected ${periodLabel.toLowerCase()}.`,
    bodyHtml: `
      <div class="field">
        <label class="field__label" for="cat-period">Session / ${escapeHtml(periodLabel)}</label>
        <select class="input" id="cat-period">${periodOpts}</select>
      </div>
      <div class="field">
        <label class="field__label" for="cat-code">Course Code</label>
        <input class="input" type="text" id="cat-code" placeholder="e.g. CSC 101" required>
      </div>
      <div class="field">
        <label class="field__label" for="cat-title">Course Title</label>
        <input class="input" type="text" id="cat-title" placeholder="e.g. Introduction to Computing" required>
      </div>
      <div class="field">
        <label class="field__label" for="cat-dept">Department</label>
        <select class="input" id="cat-dept" data-placeholder="e.g. Computer Science">${deptOpts}</select>
      </div>`,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Create Course",
        className: "btn--primary",
        onClick: async (api, btn) => {
          api.clearError();
          const semester_id = Number(api.bodyEl.querySelector("#cat-period").value);
          const code = api.bodyEl.querySelector("#cat-code").value.trim();
          const title = api.bodyEl.querySelector("#cat-title").value.trim();
          const department = api.bodyEl.querySelector("#cat-dept").value.trim() || null;
          if (!code || !title) {
            api.setError("Course code and title are required.");
            return;
          }
          btn.disabled = true;
          try {
            await apiRequest("/api/admin/courses", {
              method: "POST",
              body: { semester_id, code, title, department },
            });
            api.close();
            showToast("Catalogue course created.", "success");
            await loadCourses();
          } catch (err) {
            api.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

async function handleRelease(courseId) {
  const course = courses.find((c) => c.id === courseId);
  if (!course) return;
  const ok = await confirmDialog({
    title: "Release Course",
    message: `Release "${course.code} - ${course.title}" from ${course.tutor_name || course.tutor_email}? It will return to the unclaimed pick list.`,
    confirmLabel: "Release",
    confirmClass: "btn--primary",
  });
  if (!ok) return;
  try {
    await apiRequest(`/api/admin/courses/${course.id}/release`, { method: "POST" });
    showToast(`${course.code} released.`, "success");
    await loadCourses();
  } catch (err) {
    setAlert(document.getElementById("courses-alert"), err.message, "error");
  }
}

function openReassignModal(courseId) {
  const course = courses.find((c) => c.id === courseId);
  if (!course) return;
  if (!tutors.length) {
    setAlert(document.getElementById("courses-alert"), "No active tutors available to assign.", "warning");
    return;
  }
  const opts = tutors
    .map(
      (t) =>
        `<option value="${t.id}" ${t.id === course.tutor_id ? "selected" : ""}>${escapeHtml(t.full_name)} (${escapeHtml(t.email)})</option>`
    )
    .join("");

  openModal({
    title: `${course.claimed ? "Reassign" : "Assign"} ${course.code}`,
    size: "sm",
    bodyHtml: `
      <div class="field">
        <label class="field__label" for="reassign-tutor">Tutor</label>
        <select class="input" id="reassign-tutor">${opts}</select>
      </div>`,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Save Assignment",
        className: "btn--primary",
        onClick: async (api, btn) => {
          api.clearError();
          const tutor_id = Number(api.bodyEl.querySelector("#reassign-tutor").value);
          btn.disabled = true;
          try {
            await apiRequest(`/api/admin/courses/${course.id}/reassign`, {
              method: "POST",
              body: { tutor_id },
            });
            api.close();
            showToast(`${course.code} assigned.`, "success");
            await loadCourses();
          } catch (err) {
            api.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

async function init() {
  const ctx = await initAdminShell({
    active: "courses",
    title: "Course Catalogue",
    subtitle: "Create courses for claiming, release, or reassign courses across tutors",
  });
  if (!ctx) return;

  periodLabel = ctx.branding?.period_label || "Semester";
  const colLabel = document.getElementById("col-period-label");
  if (colLabel) colLabel.textContent = periodLabel;

  document.getElementById("btn-refresh-courses").addEventListener("click", loadCourses);
  document.getElementById("btn-new-course").addEventListener("click", openNewCourseModal);
  document.getElementById("filter-session").addEventListener("change", () => {
    populatePeriodFilter();
    loadCourses();
  });
  document.getElementById("filter-period").addEventListener("change", loadCourses);
  document.getElementById("filter-status").addEventListener("change", loadCourses);

  await loadMeta();
  await loadCourses();
}

init();
