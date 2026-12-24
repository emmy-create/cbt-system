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
  const periodLabel = window.__cbtPeriodLabel || "Semester";
  const cards = [
    { label: "Total Courses", value: counts.total_courses ?? 0, accent: "navy", badge: periodLabel },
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

  const periodLabel = window.__cbtPeriodLabel || "Semester";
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
        <label class="field__label" for="select-semester">${escapeHtml(periodLabel)}</label>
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
    const periodLowerPlural = (window.__cbtPeriodLabel || "Semester").toLowerCase() + "s";
    promptEl.classList.add("hidden");
    grid.innerHTML = `<div class="empty-state">No academic sessions or ${escapeHtml(periodLowerPlural)} have been assigned to this account yet.</div>`;
    return;
  }

  if (!courses.length) {
    promptEl.classList.remove("hidden");
    grid.innerHTML = `<div class="empty-state">No courses yet. Create your first course.</div>`;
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

async function openCreateCourseModal() {
  const periodLabel = window.__cbtPeriodLabel || "Semester";
  const periodLower = periodLabel.toLowerCase();
  if (!assignedSemesters.length) {
    showToast(`No ${periodLower} is assigned to this account yet.`, "error");
    return;
  }

  const optionsHtml = assignedSemesters
    .map(
      (s) =>
        `<option value="${s.semester_id}" ${s.semester_id === selectedSemesterId ? "selected" : ""}>${escapeHtml(s.session_name)} - ${escapeHtml(s.semester_name)}</option>`
    )
    .join("");

  let departments = [];
  let unclaimed = [];
  try {
    const [deptRes, catRes] = await Promise.all([
      apiRequest("/api/departments"),
      selectedSemesterId
        ? apiRequest(`/api/tutor/catalogue${buildQuery({ semester_id: selectedSemesterId, account_id: accountId })}`)
        : Promise.resolve({ items: [] }),
    ]);
    departments = deptRes.items || [];
    unclaimed = catRes.items || [];
  } catch (_err) {
    // Non-fatal; allow creating a course directly.
  }

  const buildDeptOptions = (list, selectedName = "") => {
    const normSel = String(selectedName || "").trim().toLowerCase();
    const opts = [`<option value="">Select department (e.g. Computer Science)</option>`];
    for (const d of list) {
      const sel = normSel && String(d.name).trim().toLowerCase() === normSel ? "selected" : "";
      opts.push(`<option value="${escapeHtml(d.name)}" ${sel}>${escapeHtml(d.name)}</option>`);
    }
    opts.push(`<option value="__ADD_NEW__">+ Add new department...</option>`);
    return opts.join("");
  };

  const buildCatalogueOptions = (list) => {
    if (!list.length) {
      return `<option value="">No unclaimed courses available for this ${escapeHtml(periodLower)}</option>`;
    }
    return [
      `<option value="">Select an unclaimed course...</option>`,
      ...list.map(
        (c) =>
          `<option value="${c.id}">${escapeHtml(c.code)} — ${escapeHtml(c.title)}${c.department ? ` (${escapeHtml(c.department)})` : ""}</option>`
      ),
    ].join("");
  };

  const defaultMode = unclaimed.length > 0 ? "claim" : "new";

  const modal = openModal({
    title: "New Course",
    subtitle: `Courses belong to a single session and ${periodLower}.`,
    bodyHtml: `
      <form id="form-new-course">
        <div class="field">
          <label class="field__label" for="course-semester">Session &amp; ${escapeHtml(periodLabel)}</label>
          <select class="select" id="course-semester" required>${optionsHtml}</select>
        </div>

        <div class="field" style="display:flex;gap:14px;flex-wrap:wrap;margin-bottom:10px;">
          <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-weight:600;">
            <input type="radio" name="course-mode" value="claim" ${defaultMode === "claim" ? "checked" : ""}>
            Pick from catalogue
          </label>
          <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-weight:600;">
            <input type="radio" name="course-mode" value="new" ${defaultMode === "new" ? "checked" : ""}>
            Create new course
          </label>
        </div>

        <div id="course-claim-section" class="${defaultMode === "claim" ? "" : "hidden"}">
          <div class="field">
            <label class="field__label" for="course-catalogue-pick">Unclaimed Course</label>
            <select class="select" id="course-catalogue-pick">${buildCatalogueOptions(unclaimed)}</select>
            <div class="field__hint">Claimed courses disappear from every other tutor's pick list.</div>
          </div>
        </div>

        <div id="course-new-section" class="${defaultMode === "new" ? "" : "hidden"}">
          <div class="field">
            <label class="field__label" for="course-code">Course Code</label>
            <input class="input" id="course-code" type="text" placeholder="e.g. CSC 101">
          </div>
          <div class="field">
            <label class="field__label" for="course-title">Course Title</label>
            <input class="input" id="course-title" type="text" placeholder="e.g. Introduction to Computing">
          </div>
          <div class="field">
            <label class="field__label" for="course-dept">Department</label>
            <select class="select" id="course-dept" data-placeholder="e.g. Computer Science">${buildDeptOptions(departments)}</select>
          </div>
          <div class="field hidden" id="course-new-dept-wrap">
            <label class="field__label" for="course-new-dept-name">New Department Name</label>
            <div style="display:flex;gap:8px;align-items:center;">
              <input class="input" id="course-new-dept-name" type="text" placeholder="e.g. Computer Science">
              <button type="button" class="btn btn--outline btn--sm" id="btn-add-dept-inline">Add</button>
            </div>
          </div>
        </div>
      </form>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline", onClick: ({ close }) => close() },
      {
        label: defaultMode === "claim" ? "Claim Course" : "Create Course",
        className: "btn--primary",
        onClick: async ({ close, errorEl, buttonEl }) => {
          setAlert(errorEl, "");
          const mode = modal.bodyEl.querySelector('input[name="course-mode"]:checked')?.value || "new";
          const semester_id = Number(document.getElementById("course-semester").value);

          buttonEl.disabled = true;
          try {
            if (mode === "claim") {
              const course_id = Number(document.getElementById("course-catalogue-pick").value);
              if (!course_id) {
                setAlert(errorEl, "Please select an unclaimed course from the list.", "error");
                return;
              }
              const claimed = await apiRequest(
                `/api/tutor/courses/claim${buildQuery({ account_id: accountId })}`,
                { method: "POST", body: { course_id } }
              );
              showToast(`Course ${claimed.code} claimed.`, "success");
              close();
              await loadDashboard(semester_id);
              return;
            }

            const code = document.getElementById("course-code").value.trim();
            const title = document.getElementById("course-title").value.trim();
            const deptSelectVal = document.getElementById("course-dept").value;
            const department = deptSelectVal === "__ADD_NEW__" ? "" : deptSelectVal.trim();
            if (!code || !title) {
              setAlert(errorEl, "Course code and title are required.", "error");
              return;
            }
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

  const claimSection = modal.bodyEl.querySelector("#course-claim-section");
  const newSection = modal.bodyEl.querySelector("#course-new-section");
  const primaryBtn = modal.footerEl.querySelector(".btn--primary");
  const semSelect = modal.bodyEl.querySelector("#course-semester");
  const catSelect = modal.bodyEl.querySelector("#course-catalogue-pick");
  const deptSelect = modal.bodyEl.querySelector("#course-dept");
  const newDeptWrap = modal.bodyEl.querySelector("#course-new-dept-wrap");
  const newDeptInput = modal.bodyEl.querySelector("#course-new-dept-name");
  const addDeptBtn = modal.bodyEl.querySelector("#btn-add-dept-inline");

  const syncMode = () => {
    const mode = modal.bodyEl.querySelector('input[name="course-mode"]:checked')?.value || "new";
    claimSection.classList.toggle("hidden", mode !== "claim");
    newSection.classList.toggle("hidden", mode !== "new");
    primaryBtn.textContent = mode === "claim" ? "Claim Course" : "Create Course";
  };

  modal.bodyEl.querySelectorAll('input[name="course-mode"]').forEach((r) => {
    r.addEventListener("change", syncMode);
  });

  semSelect.addEventListener("change", async () => {
    const sid = Number(semSelect.value);
    if (!sid) return;
    try {
      const catRes = await apiRequest(
        `/api/tutor/catalogue${buildQuery({ semester_id: sid, account_id: accountId })}`
      );
      unclaimed = catRes.items || [];
      catSelect.innerHTML = buildCatalogueOptions(unclaimed);
    } catch (_err) {
      catSelect.innerHTML = buildCatalogueOptions([]);
    }
  });

  deptSelect.addEventListener("change", () => {
    const adding = deptSelect.value === "__ADD_NEW__";
    newDeptWrap.classList.toggle("hidden", !adding);
    if (adding) newDeptInput.focus();
  });

  addDeptBtn.addEventListener("click", async () => {
    const name = newDeptInput.value.trim();
    if (!name) {
      setAlert(modal.errorEl, "Enter a department name first.", "error");
      return;
    }
    addDeptBtn.disabled = true;
    try {
      const created = await apiRequest(
        `/api/tutor/departments${buildQuery({ account_id: accountId })}`,
        { method: "POST", body: { name } }
      );
      departments.push(created);
      deptSelect.innerHTML = buildDeptOptions(departments, created.name);
      newDeptInput.value = "";
      newDeptWrap.classList.add("hidden");
      showToast(`Department "${created.name}" added.`, "success");
    } catch (err) {
      setAlert(modal.errorEl, err.message, "error");
    } finally {
      addDeptBtn.disabled = false;
    }
  });

  const form = modal.bodyEl.querySelector("#form-new-course");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    primaryBtn.click();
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
    subtitle: "Overview of your assigned courses and exams",
  });
  if (!shell) return;
  window.__cbtPeriodLabel = shell.branding?.period_label || "Semester";

  document.getElementById("btn-refresh").addEventListener("click", () => loadDashboard(selectedSemesterId));
  document.getElementById("btn-new-course").addEventListener("click", openCreateCourseModal);
  document.getElementById("btn-prompt-new-course").addEventListener("click", openCreateCourseModal);

  const remembered = getStoredSemesterId(accountId);
  await loadDashboard(remembered);
}

init();
