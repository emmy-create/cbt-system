// Tutor dashboard controller: session/semester selectors, KPI cards, courses CRUD, Additional Roles.

import { apiRequest, buildQuery } from "./api.js";
import {
  getAccountIdFromUrl,
  getStoredSemesterId,
  initTutorShell,
  renderAdditionalRoleBanner,
  setStoredSemesterId,
  tutorUrl,
} from "./tutor-shell.js";
import { confirmDialog, escapeHtml, ICONS, openModal, setAlert, showToast } from "./ui.js";

const accountId = getAccountIdFromUrl();
let assignedSemesters = [];
let selectedSemesterId = null;

function renderKpis(counts) {
  const grid = document.getElementById("kpi-grid");
  const cards = [
    { label: "Total Courses", value: counts.total_courses ?? 0, accent: "navy", badge: "Semester" },
    { label: "Students Enrolled", value: counts.students_enrolled ?? 0, accent: "blue", badge: "Unique" },
    { label: "Took Exams", value: counts.students_took_exams ?? 0, accent: "green", badge: "Submitted" },
    { label: "Not Taken", value: counts.not_taken ?? 0, accent: "orange", badge: "Pending" },
    { label: "Total Exams", value: counts.total_exams ?? 0, accent: "pink", badge: "All" },
    { label: "Active Exams", value: counts.active_exams ?? 0, accent: "green", badge: "Live" },
  ];
  grid.innerHTML = cards
    .map(
      (c) => `
      <article class="card card--${c.accent}">
        <div class="stat-card__top">
          <span class="stat-card__label">${escapeHtml(c.label)}</span>
          <span class="stat-card__badge">${escapeHtml(c.badge)}</span>
        </div>
        <div class="stat-card__value">${escapeHtml(c.value)}</div>
      </article>`
    )
    .join("");
}

function renderSemesterSelectors() {
  const slot = document.getElementById("semester-bar-slot");
  const newCourseBtn = document.getElementById("btn-new-course");
  if (!assignedSemesters.length) {
    slot.innerHTML = "";
    if (newCourseBtn) newCourseBtn.disabled = true;
    return;
  }
  if (newCourseBtn) newCourseBtn.disabled = false;

  const sessionMap = new Map();
  for (const s of assignedSemesters) {
    if (!sessionMap.has(s.session_id)) {
      sessionMap.set(s.session_id, { session_id: s.session_id, session_name: s.session_name, semesters: [] });
    }
    sessionMap.get(s.session_id).semesters.push(s);
  }

  const currentSem = assignedSemesters.find((s) => s.semester_id === selectedSemesterId) || assignedSemesters[0];
  const currentSessionObj = sessionMap.get(currentSem.session_id);

  slot.innerHTML = `
    <div class="semester-bar">
      <div class="semester-bar__field">
        <label class="field__label" for="select-session">Academic Session</label>
        <select class="select" id="select-session">
          ${Array.from(sessionMap.values())
            .map(
              (sess) =>
                `<option value="${sess.session_id}" ${sess.session_id === currentSem.session_id ? "selected" : ""}>${escapeHtml(sess.session_name)}</option>`
            )
            .join("")}
        </select>
      </div>
      <div class="semester-bar__field">
        <label class="field__label" for="select-semester">Semester</label>
        <select class="select" id="select-semester">
          ${currentSessionObj.semesters
            .map(
              (sem) =>
                `<option value="${sem.semester_id}" ${sem.semester_id === currentSem.semester_id ? "selected" : ""}>${escapeHtml(sem.semester_name)}</option>`
            )
            .join("")}
        </select>
      </div>
    </div>
  `;

  document.getElementById("select-session").addEventListener("change", (event) => {
    const sessId = Number(event.target.value);
    const chosen = sessionMap.get(sessId);
    if (chosen && chosen.semesters.length) {
      loadDashboard(chosen.semesters[0].semester_id);
    }
  });

  document.getElementById("select-semester").addEventListener("change", (event) => {
    loadDashboard(Number(event.target.value));
  });
}

function renderAdditionalRoles(roles) {
  const section = document.getElementById("additional-roles-section");
  const grid = document.getElementById("additional-roles-grid");
  if (!roles || !roles.length || accountId) {
    section.classList.add("hidden");
    return;
  }
  section.classList.remove("hidden");
  grid.innerHTML = roles
    .map(
      (r) => `
      <a class="card card--orange role-box" href="/tutor/dashboard.html?account_id=${r.account_id}">
        <div class="role-box__icon">${ICONS.users}</div>
        <div>
          <div class="role-box__label">Additional Role</div>
          <div class="role-box__name">${escapeHtml(r.full_name)}</div>
          <div class="text-muted" style="font-size:0.8rem;">${escapeHtml(r.email)}</div>
        </div>
      </a>`
    )
    .join("");
}

function renderCourses(courses) {
  const countEl = document.getElementById("courses-count");
  const grid = document.getElementById("courses-grid");
  const promptEl = document.getElementById("first-course-prompt");

  countEl.textContent = `(${courses.length})`;

  if (!assignedSemesters.length) {
    promptEl.classList.add("hidden");
    grid.innerHTML = `<div class="empty-state">No academic sessions or semesters have been assigned to this account yet.</div>`;
    return;
  }

  if (!courses.length) {
    promptEl.classList.remove("hidden");
    grid.innerHTML = `<div class="empty-state">No courses created for this semester yet.</div>`;
    return;
  }

  promptEl.classList.add("hidden");
  grid.innerHTML = courses
    .map(
      (c) => `
      <article class="card card--blue course-card">
        <div>
          <span class="course-card__code">${escapeHtml(c.code)}</span>
          <h3 class="course-card__title">${escapeHtml(c.title)}</h3>
          <div class="course-card__dept">${escapeHtml(c.department || "No department set")}</div>
        </div>
        <div class="course-card__stats">
          <span><strong>${escapeHtml(c.student_count)}</strong> students</span>
          <span><strong>${escapeHtml(c.exam_count)}</strong> exams</span>
          <span>${escapeHtml(c.semester_name)}</span>
          <span>${escapeHtml(c.session_name)}</span>
        </div>
        <div class="course-card__actions">
          <a href="${tutorUrl("/tutor/exams.html", { account_id: accountId, course_id: c.id, semester_id: c.semester_id })}" class="btn btn--primary btn--sm">Manage Exams</a>
          <a href="${tutorUrl("/tutor/students.html", { account_id: accountId, course_id: c.id, semester_id: c.semester_id })}" class="btn btn--outline btn--sm">Students</a>
          <button type="button" class="btn btn--danger btn--sm" data-delete-course="${c.id}" data-course-code="${escapeHtml(c.code)}">Delete</button>
        </div>
      </article>`
    )
    .join("");

  grid.querySelectorAll("[data-delete-course]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const courseId = Number(btn.getAttribute("data-delete-course"));
      const code = btn.getAttribute("data-course-code");
      const ok = await confirmDialog({
        title: `Delete course ${code}?`,
        message: "This will remove the course and all its exams, questions, and enrollments.",
        confirmLabel: "Delete",
        cancelLabel: "Cancel",
      });
      if (!ok) return;
      try {
        await apiRequest(`/api/tutor/courses/${courseId}${buildQuery({ account_id: accountId })}`, {
          method: "DELETE",
        });
        showToast(`Deleted course ${code}.`, "success");
        await loadDashboard(selectedSemesterId);
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

function openCreateCourseModal() {
  if (!assignedSemesters.length) {
    showToast("No semester is assigned to this account yet.", "error");
    return;
  }

  const optionsHtml = assignedSemesters
    .map(
      (s) =>
        `<option value="${s.semester_id}" ${s.semester_id === selectedSemesterId ? "selected" : ""}>${escapeHtml(s.session_name)} - ${escapeHtml(s.semester_name)}</option>`
    )
    .join("");

  const modal = openModal({
    title: "New Course",
    subtitle: "Courses belong to a single session and semester.",
    bodyHtml: `
      <form id="form-new-course">
        <div class="field">
          <label class="field__label" for="course-code">Course Code</label>
          <input class="input" id="course-code" type="text" placeholder="e.g. CSC 101" required>
        </div>
        <div class="field">
          <label class="field__label" for="course-title">Course Title</label>
          <input class="input" id="course-title" type="text" placeholder="e.g. Introduction to Computing" required>
        </div>
        <div class="field">
          <label class="field__label" for="course-dept">Department</label>
          <input class="input" id="course-dept" type="text" placeholder="e.g. Computer Science">
        </div>
        <div class="field">
          <label class="field__label" for="course-semester">Session &amp; Semester</label>
          <select class="select" id="course-semester" required>${optionsHtml}</select>
        </div>
      </form>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline", onClick: ({ close }) => close() },
      {
        label: "Create Course",
        className: "btn--primary",
        onClick: async ({ close, errorEl, buttonEl }) => {
          const code = document.getElementById("course-code").value.trim();
          const title = document.getElementById("course-title").value.trim();
          const department = document.getElementById("course-dept").value.trim();
          const semester_id = Number(document.getElementById("course-semester").value);
          if (!code || !title) {
            setAlert(errorEl, "Course code and title are required.", "error");
            return;
          }
          buttonEl.disabled = true;
          try {
            await apiRequest(`/api/tutor/courses${buildQuery({ account_id: accountId })}`, {
              method: "POST",
              body: { code, title, department: department || null, semester_id },
            });
            showToast(`Course ${code.toUpperCase()} created.`, "success");
            close();
            await loadDashboard(semester_id);
          } catch (err) {
            setAlert(errorEl, err.message, "error");
          } finally {
            buttonEl.disabled = false;
          }
        },
      },
    ],
  });

  const form = modal.bodyEl.querySelector("#form-new-course");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    modal.footerEl.querySelector(".btn--primary").click();
  });
}

async function loadDashboard(semesterId = null) {
  const alertEl = document.getElementById("dashboard-alert");
  setAlert(alertEl, "");
  try {
    const data = await apiRequest(
      `/api/tutor/dashboard${buildQuery({ semester_id: semesterId, account_id: accountId })}`
    );
    assignedSemesters = data.assigned_semesters || [];
    selectedSemesterId = data.selected_semester_id || null;
    if (selectedSemesterId) {
      setStoredSemesterId(selectedSemesterId, accountId);
    }
    renderAdditionalRoleBanner(data.working_as);
    renderSemesterSelectors();
    renderKpis(data.counts || {});
    renderAdditionalRoles(data.additional_roles || []);
    renderCourses(data.courses || []);
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

async function init() {
  const shell = await initTutorShell({
    active: "dashboard",
    title: "Dashboard",
    subtitle: "Overview of your assigned semester courses and exams",
  });
  if (!shell) return;

  document.getElementById("btn-refresh").addEventListener("click", () => loadDashboard(selectedSemesterId));
  document.getElementById("btn-new-course").addEventListener("click", openCreateCourseModal);
  document.getElementById("btn-prompt-new-course").addEventListener("click", openCreateCourseModal);

  const remembered = getStoredSemesterId(accountId);
  await loadDashboard(remembered);
}

init();
