// Tutor Exams page controller: course filter, exam cards, create/edit/activate/deactivate/delete.

import { apiRequest, buildQuery } from "./api.js";
import {
  getAccountIdFromUrl,
  getQueryParam,
  getStoredSemesterId,
  initTutorShell,
  renderAdditionalRoleBanner,
  tutorUrl,
} from "./tutor-shell.js";
import { confirmDialog, escapeHtml, formatDateTime, openModal, setAlert, showToast } from "./ui.js";

const accountId = getAccountIdFromUrl();
const semesterIdFromUrl = getQueryParam("semester_id");
const initialCourseId = getQueryParam("course_id");
let activeSemesterId = semesterIdFromUrl ? Number(semesterIdFromUrl) : getStoredSemesterId(accountId);
let courses = [];
let selectedCourseId = null;

function toLocalInputValue(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function renderExams(items) {
  const grid = document.getElementById("exams-grid");
  if (!selectedCourseId) {
    const periodLower = (window.__cbtPeriodLabel || "Semester").toLowerCase();
    grid.innerHTML = `<div class="empty-state">No courses available in this ${escapeHtml(periodLower)}. Create a course on the Dashboard first.</div>`;
    return;
  }
  if (!items.length) {
    grid.innerHTML = `<div class="empty-state">No exams yet for this course. Click "+ New Exam" to create one.</div>`;
    return;
  }

  grid.innerHTML = items
    .map((e) => {
      const isActive = e.status === "ACTIVE";
      const scheduleText =
        e.start_at || e.end_at
          ? `${e.start_at ? formatDateTime(e.start_at) : "Anytime"} &rarr; ${e.end_at ? formatDateTime(e.end_at) : "Manual stop"}`
          : "Manual activation";
      return `
      <article class="exam-card ${isActive ? "is-active" : ""}">
        <div class="exam-card__header">
          <div>
            <span class="badge ${isActive ? "badge--active" : "badge--neutral"}">${escapeHtml(e.type)} &bull; ${isActive ? "Active" : "Inactive"}</span>
            <h3 class="exam-card__title mt-2">${escapeHtml(e.title)}</h3>
          </div>
          ${e.in_session_count > 0 ? `<span class="badge badge--suspended">${e.in_session_count} in session</span>` : ""}
        </div>

        <div class="exam-card__meta">
          <span><strong>Duration:</strong> ${escapeHtml(e.duration_minutes)} min</span>
          <span><strong>Total Marks:</strong> ${escapeHtml(e.total_marks)}</span>
          <span><strong>Pass Mark:</strong> ${escapeHtml(e.pass_mark)}</span>
          <span><strong>Questions:</strong> ${escapeHtml(e.show_count || "All")} / ${escapeHtml(e.pool_size)} pool</span>
          <span><strong>Shuffle:</strong> Q:${e.shuffle_questions ? "On" : "Off"} / O:${e.shuffle_options ? "On" : "Off"}</span>
          <span><strong>Review:</strong> ${e.allow_review ? "On" : "Off"}</span>
          <span style="grid-column: 1 / -1;"><strong>Schedule:</strong> ${scheduleText}</span>
        </div>

        <div class="exam-card__actions">
          <a href="${tutorUrl("/tutor/questions.html", { account_id: accountId, exam_id: e.id, course_id: e.course_id, semester_id: activeSemesterId })}" class="btn btn--primary btn--sm">Questions</a>
          <button type="button" class="btn ${isActive ? "btn--outline" : "btn--primary"} btn--sm" data-toggle-exam="${e.id}" data-status="${e.status}">
            ${isActive ? "Deactivate" : "Activate"}
          </button>
          <button type="button" class="btn btn--outline btn--sm" data-edit-exam="${e.id}">Edit</button>
          <a href="${tutorUrl("/tutor/results.html", { account_id: accountId, course_id: e.course_id, exam_id: e.id, semester_id: activeSemesterId })}" class="btn btn--outline btn--sm">Results</a>
          <button type="button" class="btn btn--danger btn--sm" data-delete-exam="${e.id}" data-exam-title="${escapeHtml(e.title)}">Delete</button>
        </div>
      </article>`;
    })
    .join("");

  grid.querySelectorAll("[data-toggle-exam]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.getAttribute("data-toggle-exam"));
      const currentStatus = btn.getAttribute("data-status");
      const action = currentStatus === "ACTIVE" ? "deactivate" : "activate";
      btn.disabled = true;
      try {
        await apiRequest(`/api/tutor/exams/${id}/${action}${buildQuery({ account_id: accountId })}`, {
          method: "POST",
        });
        showToast(action === "activate" ? "Exam activated." : "Exam deactivated.", "success");
        await loadExams();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });
  });

  grid.querySelectorAll("[data-edit-exam]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.getAttribute("data-edit-exam"));
      const exam = items.find((x) => x.id === id);
      if (exam) openExamModal(exam);
    });
  });

  grid.querySelectorAll("[data-delete-exam]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.getAttribute("data-delete-exam"));
      const title = btn.getAttribute("data-exam-title");
      const ok = await confirmDialog({
        title: `Delete "${title}"?`,
        message: "This removes the exam and all its questions and attempts.",
        confirmLabel: "Delete",
        cancelLabel: "Cancel",
      });
      if (!ok) return;
      try {
        await apiRequest(`/api/tutor/exams/${id}${buildQuery({ account_id: accountId })}`, {
          method: "DELETE",
        });
        showToast("Exam deleted.", "success");
        await loadExams();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

function openExamModal(exam = null) {
  if (!exam && !selectedCourseId) {
    showToast("Please select a course first.", "error");
    return;
  }
  const isEdit = Boolean(exam);
  const typeOptions = ["CA", "Quiz", "Assignment", "Exam"];
  const selectedCourse = courses.find((c) => c.id === selectedCourseId) || null;
  const sessionLabel = selectedCourse?.session_name || "—";
  const semesterLabel = selectedCourse?.semester_name || "—";

  const warningHtml =
    isEdit && exam.in_session_count > 0
      ? `<div class="alert alert--warning mb-3">This exam currently has ${exam.in_session_count} student(s) in session and cannot be edited until they finish.</div>`
      : "";

  const modal = openModal({
    title: isEdit ? "Edit Exam" : "New Exam",
    subtitle: isEdit ? exam.title : "Configure basic info, question settings, and schedule.",
    size: "lg",
    bodyHtml: `
      ${warningHtml}
      <form id="form-exam">
        <div class="form-section-title">Basic Info</div>
        <div class="form-grid">
          <div class="field" style="grid-column: 1 / -1;">
            <label class="field__label" for="exam-title">Title</label>
            <input class="input" id="exam-title" type="text" value="${escapeHtml(exam?.title || "")}" placeholder="e.g. First CA Test" required>
          </div>
          <div class="field">
            <label class="field__label" for="exam-session-ro">Session</label>
            <input class="input" id="exam-session-ro" type="text" value="${escapeHtml(sessionLabel)}" readonly>
          </div>
          <div class="field">
            <label class="field__label" for="exam-semester-ro">${escapeHtml(window.__cbtPeriodLabel || "Semester")}</label>
            <input class="input" id="exam-semester-ro" type="text" value="${escapeHtml(semesterLabel)}" readonly>
          </div>
          <div class="field">
            <label class="field__label" for="exam-type">Type</label>
            <select class="select" id="exam-type">
              ${typeOptions
                .map((t) => `<option value="${t}" ${(exam?.type || "CA") === t ? "selected" : ""}>${t}</option>`)
                .join("")}
            </select>
          </div>
          <div class="field">
            <label class="field__label" for="exam-duration">Duration (minutes)</label>
            <input class="input" id="exam-duration" type="number" min="1" value="${escapeHtml(exam?.duration_minutes ?? 30)}" required>
          </div>
          <div class="field">
            <label class="field__label" for="exam-total-marks">Total Marks</label>
            <input class="input" id="exam-total-marks" type="number" min="1" step="0.5" value="${escapeHtml(exam?.total_marks ?? 30)}" required>
          </div>
          <div class="field">
            <label class="field__label" for="exam-pass-mark">Pass Mark (in marks)</label>
            <input class="input" id="exam-pass-mark" type="number" min="0" step="0.5" value="${escapeHtml(exam?.pass_mark ?? 12)}" required>
          </div>
          <div class="field" style="grid-column: 1 / -1;">
            <label class="field__label" for="exam-instructions">Instructions (optional)</label>
            <textarea class="textarea" id="exam-instructions" rows="2" placeholder="Read every question carefully before answering.">${escapeHtml(exam?.instructions || "")}</textarea>
          </div>
        </div>

        <div class="form-section-title">Question Settings</div>
        <div class="form-grid">
          <div class="field">
            <label class="field__label" for="exam-show-count">Questions to Show (blank = all)</label>
            <input class="input" id="exam-show-count" type="number" min="1" value="${escapeHtml(exam?.show_count ?? "")}" placeholder="Leave blank for all">
          </div>
        </div>
        <div class="check-row">
          <label class="toggle-row">
            <input type="checkbox" id="exam-shuffle-q" ${exam ? (exam.shuffle_questions ? "checked" : "") : "checked"}>
            Shuffle questions
          </label>
          <label class="toggle-row">
            <input type="checkbox" id="exam-shuffle-o" ${exam ? (exam.shuffle_options ? "checked" : "") : "checked"}>
            Shuffle options
          </label>
        </div>

        <div class="form-section-title">Schedule (optional; blank = manual activation)</div>
        <div class="form-grid">
          <div class="field">
            <label class="field__label" for="exam-start-at">Start At</label>
            <input class="input" id="exam-start-at" type="datetime-local" value="${escapeHtml(toLocalInputValue(exam?.start_at))}">
          </div>
          <div class="field">
            <label class="field__label" for="exam-end-at">End At</label>
            <input class="input" id="exam-end-at" type="datetime-local" value="${escapeHtml(toLocalInputValue(exam?.end_at))}">
          </div>
        </div>

        <div class="form-section-title">Other</div>
        <label class="toggle-row">
          <input type="checkbox" id="exam-allow-review" ${exam?.allow_review ? "checked" : ""}>
          Allow Review (show score &amp; result to student after submission)
        </label>
      </form>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline", onClick: ({ close }) => close() },
      {
        label: isEdit ? "Save Changes" : "Create Exam",
        className: "btn--primary",
        onClick: async ({ close, errorEl, buttonEl }) => {
          const showRaw = document.getElementById("exam-show-count").value.trim();
          const startRaw = document.getElementById("exam-start-at").value.trim();
          const endRaw = document.getElementById("exam-end-at").value.trim();
          const payload = {
            title: document.getElementById("exam-title").value.trim(),
            type: document.getElementById("exam-type").value,
            duration_minutes: Number(document.getElementById("exam-duration").value),
            total_marks: Number(document.getElementById("exam-total-marks").value),
            pass_mark: Number(document.getElementById("exam-pass-mark").value),
            instructions: document.getElementById("exam-instructions").value.trim() || null,
            show_count: showRaw ? Number(showRaw) : null,
            shuffle_questions: document.getElementById("exam-shuffle-q").checked,
            shuffle_options: document.getElementById("exam-shuffle-o").checked,
            allow_review: document.getElementById("exam-allow-review").checked,
            start_at: startRaw ? new Date(startRaw).toISOString() : null,
            end_at: endRaw ? new Date(endRaw).toISOString() : null,
          };
          if (!payload.title) {
            setAlert(errorEl, "Exam title is required.", "error");
            return;
          }
          buttonEl.disabled = true;
          try {
            if (isEdit) {
              await apiRequest(`/api/tutor/exams/${exam.id}${buildQuery({ account_id: accountId })}`, {
                method: "PUT",
                body: payload,
              });
              showToast("Exam updated.", "success");
            } else {
              await apiRequest(`/api/tutor/exams${buildQuery({ account_id: accountId })}`, {
                method: "POST",
                body: { course_id: selectedCourseId, ...payload },
              });
              showToast("Exam created.", "success");
            }
            close();
            await loadExams();
          } catch (err) {
            setAlert(errorEl, err.message, "error");
          } finally {
            buttonEl.disabled = false;
          }
        },
      },
    ],
  });

  modal.bodyEl.querySelector("#form-exam").addEventListener("submit", (e) => {
    e.preventDefault();
    modal.footerEl.querySelector(".btn--primary").click();
  });
}

async function loadExams() {
  const alertEl = document.getElementById("exams-alert");
  setAlert(alertEl, "");
  if (!selectedCourseId) {
    renderExams([]);
    return;
  }
  try {
    const data = await apiRequest(
      `/api/tutor/exams${buildQuery({ course_id: selectedCourseId, semester_id: activeSemesterId, account_id: accountId })}`
    );
    renderExams(data.items || []);
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

async function init() {
  const shell = await initTutorShell({
    active: "exams",
    title: "Exams",
    subtitle: "Create, schedule, activate, and manage exams per course",
  });
  if (!shell) return;

  const alertEl = document.getElementById("exams-alert");
  const selectEl = document.getElementById("exams-course-select");

  try {
    const dash = await apiRequest(
      `/api/tutor/dashboard${buildQuery({ semester_id: activeSemesterId, account_id: accountId })}`
    );
    renderAdditionalRoleBanner(dash.working_as);
    activeSemesterId = dash.selected_semester_id || null;
    courses = dash.courses || [];

    if (!courses.length) {
      selectEl.innerHTML = `<option value="">No courses available</option>`;
      document.getElementById("btn-new-exam").disabled = true;
      renderExams([]);
      return;
    }

    selectedCourseId =
      initialCourseId && courses.some((c) => c.id === Number(initialCourseId))
        ? Number(initialCourseId)
        : courses[0].id;

    selectEl.innerHTML = courses
      .map(
        (c) =>
          `<option value="${c.id}" ${c.id === selectedCourseId ? "selected" : ""}>${escapeHtml(c.code)} - ${escapeHtml(c.title)}</option>`
      )
      .join("");

    selectEl.addEventListener("change", () => {
      selectedCourseId = Number(selectEl.value);
      loadExams();
    });
    document.getElementById("btn-refresh-exams").addEventListener("click", loadExams);
    document.getElementById("btn-new-exam").addEventListener("click", () => openExamModal(null));

    await loadExams();
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

init();
