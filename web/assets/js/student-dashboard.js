// Student Dashboard controller (Phase 4, plain ES module).

import { apiRequest } from "./api.js";
import { requireStudent, studentLogout } from "./auth.js";
import { brandLogoUrl, getLogoInitials, loadBranding } from "./branding.js";
import { confirmDialog, escapeHtml, setAlert } from "./ui.js";

const student = requireStudent();

const logoSlot = document.getElementById("student-logo-slot");
const nameEl = document.getElementById("student-full-name");
const matricEl = document.getElementById("student-matric");
const countEl = document.getElementById("exam-count-text");
const alertEl = document.getElementById("dashboard-alert");
const emptyEl = document.getElementById("empty-state");
const gridEl = document.getElementById("exam-grid");
const logoutBtn = document.getElementById("btn-student-logout");

function renderLogo(branding) {
  const src = brandLogoUrl(branding);
  if (src) {
    logoSlot.innerHTML = `<img class="student-topbar__logo" src="${escapeHtml(src)}" alt="${escapeHtml(branding.institution_name)} logo">`;
  } else {
    logoSlot.innerHTML = `<span class="student-topbar__logo-fallback">${escapeHtml(getLogoInitials(branding.institution_name))}</span>`;
  }
}

function examTypeLabel(rawType) {
  const t = String(rawType || "Exam").trim();
  return t || "Exam";
}

function renderExamCard(exam) {
  const card = document.createElement("article");
  card.className = "student-exam-card" + (exam.is_submitted ? " student-exam-card--submitted" : "");
  const typeLabel = examTypeLabel(exam.type);
  const startLabel = exam.attempt_id ? `Resume ${typeLabel}` : `Start ${typeLabel}`;

  const actionHtml = exam.is_submitted
    ? `<div class="student-submitted-pill">Submitted</div>`
    : `<button type="button" class="student-start-btn" data-exam-id="${exam.id}">&#9654; ${escapeHtml(startLabel)}</button>`;

  const instrHtml = exam.instructions
    ? `<div class="student-exam-card__instructions">&#128203; ${escapeHtml(exam.instructions)}</div>`
    : "";

  card.innerHTML = `
    <div class="student-exam-card__badge-row">
      <span class="student-exam-card__type">${escapeHtml(exam.type)}</span>
      ${exam.is_submitted ? `<span class="student-exam-card__submitted-tag">Submitted</span>` : ""}
    </div>
    <div>
      <h2 class="student-exam-card__title">${escapeHtml(exam.title)}</h2>
      <p class="student-exam-card__course">${escapeHtml(exam.course_code)} ${escapeHtml(exam.course_title)}</p>
    </div>
    <div class="student-exam-card__metrics">
      <div class="student-metric-tile">
        <div class="student-metric-tile__label">Duration</div>
        <div class="student-metric-tile__value">${exam.duration_minutes} min</div>
      </div>
      <div class="student-metric-tile">
        <div class="student-metric-tile__label">Total Marks</div>
        <div class="student-metric-tile__value">${exam.total_marks}</div>
      </div>
      <div class="student-metric-tile">
        <div class="student-metric-tile__label">Pass Mark</div>
        <div class="student-metric-tile__value">${exam.pass_mark}</div>
      </div>
      <div class="student-metric-tile">
        <div class="student-metric-tile__label">Questions</div>
        <div class="student-metric-tile__value">${exam.question_count}</div>
      </div>
    </div>
    ${instrHtml}
    ${actionHtml}
  `;

  if (!exam.is_submitted) {
    const startBtn = card.querySelector(".student-start-btn");
    startBtn.addEventListener("click", () => handleStartExam(exam));
  }

  return card;
}

async function handleStartExam(exam) {
  setAlert(alertEl, "");
  const typeLabel = examTypeLabel(exam.type);
  const label = exam.attempt_id ? `Resume ${typeLabel}` : `Start ${typeLabel}`;
  const confirmed = await confirmDialog({
    title: `${label}?`,
    message: exam.attempt_id
      ? `Continue "${exam.title}" with your saved answers and remaining time?`
      : `You are about to start "${exam.title}" (${exam.duration_minutes} min, ${exam.question_count} questions). Ready to begin?`,
    confirmLabel: label,
    cancelLabel: "Cancel",
    confirmClass: "btn--primary",
  });
  if (!confirmed) return;

  try {
    const result = await apiRequest(`/api/student/exams/${exam.id}/start`, {
      method: "POST",
      body: {},
    });
    window.location.href = `/student/exam.html?attempt=${encodeURIComponent(result.attempt_id)}`;
  } catch (err) {
    setAlert(alertEl, err.message, "error");
    await loadDashboard();
  }
}

async function loadDashboard() {
  try {
    const data = await apiRequest("/api/student/dashboard");
    nameEl.textContent = data.student.full_name;
    matricEl.textContent = data.student.matric_number;
    countEl.textContent = `${data.exam_count} exam(s) found for ${data.student.matric_number}`;

    gridEl.innerHTML = "";
    if (!data.exams || data.exams.length === 0) {
      emptyEl.classList.remove("hidden");
    } else {
      emptyEl.classList.add("hidden");
      data.exams.forEach((exam) => gridEl.appendChild(renderExamCard(exam)));
    }
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

logoutBtn.addEventListener("click", async () => {
  const confirmed = await confirmDialog({
    title: "Log out?",
    message: "You will be returned to the login screen.",
    confirmLabel: "Log out",
    cancelLabel: "Cancel",
    confirmClass: "btn--primary",
  });
  if (!confirmed) return;
  await studentLogout();
});

async function init() {
  if (!student) return;
  nameEl.textContent = student.full_name || "—";
  matricEl.textContent = student.matric_number || "—";

  const branding = await loadBranding();
  document.title = `Student Dashboard | ${branding.institution_name} CBT`;
  renderLogo(branding);
  await loadDashboard();
}

init();
