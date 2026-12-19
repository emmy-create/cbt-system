// Student Result controller (Phase 4, plain ES module).

import { apiRequest } from "./api.js";
import { requireStudent } from "./auth.js";
import { escapeHtml } from "./ui.js";

const student = requireStudent();
const cardEl = document.getElementById("result-card");
const params = new URLSearchParams(window.location.search);
const attemptId = Number(params.get("attempt"));

function formatDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

function renderSubmittedOnly(data) {
  cardEl.innerHTML = `
    <div class="result-grade-circle" aria-hidden="true">
      <div class="result-grade-circle__letter">&#10003;</div>
    </div>
    <h1 class="result-title">Exam submitted</h1>
    <p class="text-muted mb-6">Your answers for <strong>${escapeHtml(data.exam_title || "this exam")}</strong> have been recorded safely.</p>
    <a class="btn btn--primary" href="/student/dashboard.html">Back to Dashboard</a>
  `;
}

function renderFullResult(data) {
  const failClass = data.passed ? "" : " result-grade-circle--fail";
  const badgeFailClass = data.passed ? "" : " result-badge--fail";
  cardEl.innerHTML = `
    <div class="result-grade-circle${failClass}">
      <div class="result-grade-circle__letter">${escapeHtml(data.grade)}</div>
      <div class="result-grade-circle__label">GRADE</div>
    </div>
    <h1 class="result-title">${escapeHtml(data.message)}</h1>
    <div class="result-badge${badgeFailClass}">${escapeHtml(data.result_label)}</div>

    <div class="result-stats">
      <div class="result-stat-box">
        <div class="result-stat-box__val">${data.score}/${data.total_marks}</div>
        <div class="result-stat-box__label">Your Score</div>
      </div>
      <div class="result-stat-box">
        <div class="result-stat-box__val">${data.percentage}%</div>
        <div class="result-stat-box__label">Percentage</div>
      </div>
    </div>

    <table class="result-table">
      <tbody>
        <tr><td>Total Questions</td><td>${data.total_questions}</td></tr>
        <tr><td>Answered</td><td>${data.answered_count}</td></tr>
        <tr><td>Unanswered</td><td>${data.unanswered_count}</td></tr>
        <tr><td>Correct</td><td>${data.correct_count} / ${data.answered_count}</td></tr>
        <tr><td>Submitted At</td><td>${escapeHtml(formatDateTime(data.submitted_at))}</td></tr>
      </tbody>
    </table>

    <a class="btn btn--primary" href="/student/dashboard.html">Back to Dashboard</a>
  `;
}

async function init() {
  if (!student) return;
  if (!attemptId) {
    window.location.href = "/student/dashboard.html";
    return;
  }

  try {
    const data = await apiRequest(`/api/student/attempts/${attemptId}/result`);
    if (!data.allow_review) {
      renderSubmittedOnly(data);
    } else {
      renderFullResult(data);
    }
  } catch (err) {
    cardEl.innerHTML = `
      <h1 class="result-title">Unable to load result</h1>
      <p class="text-muted mb-6">${escapeHtml(err.message)}</p>
      <a class="btn btn--primary" href="/student/dashboard.html">Back to Dashboard</a>
    `;
  }
}

init();
