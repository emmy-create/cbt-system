// Student Exam Taking controller (Phase 4, plain ES module).
// Unsent answers are kept ONLY in an in-memory retry map — never written to disk/storage.

import { apiRequest } from "./api.js";
import { requireStudent } from "./auth.js";
import { confirmDialog, escapeHtml, setAlert } from "./ui.js";

const student = requireStudent();

const nameEl = document.getElementById("exam-student-name");
const matricEl = document.getElementById("exam-student-matric");
const titleEl = document.getElementById("exam-title");
const metaEl = document.getElementById("exam-meta");
const timerBoxEl = document.getElementById("exam-timer");
const timerTextEl = document.getElementById("exam-timer-text");
const saveStatusEl = document.getElementById("save-status");
const alertEl = document.getElementById("exam-alert");
const qNumBadgeEl = document.getElementById("q-number-badge");
const qTypeBadgeEl = document.getElementById("q-type-badge");
const qTextEl = document.getElementById("q-text");
const qOptionsEl = document.getElementById("q-options");
const btnPrev = document.getElementById("btn-prev");
const btnNext = document.getElementById("btn-next");
const btnOpenSubmit = document.getElementById("btn-open-submit");
const progressFillEl = document.getElementById("progress-fill");
const progressTextEl = document.getElementById("progress-text");
const gridEl = document.getElementById("question-grid");

const params = new URLSearchParams(window.location.search);
const attemptId = Number(params.get("attempt"));

let examState = null;
let currentIndex = 0;
let remainingSeconds = 0;
let timerInterval = null;
let heartbeatInterval = null;
let retryInterval = null;
let submitting = false;

// In-memory ONLY: confirmed answers from server, and pending unsent retries.
const confirmedAnswers = new Map(); // question_id -> original_option_key
const pendingSelection = new Map(); // question_id -> original_option_key (UI selection waiting for server)
const retryQueue = new Map(); // question_id -> original_option_key (unsent retries)

function formatTime(totalSec) {
  const safe = Math.max(0, Math.floor(totalSec));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function updateTimerDisplay() {
  timerTextEl.textContent = formatTime(remainingSeconds);
  timerBoxEl.classList.remove("exam-timer--warning", "exam-timer--danger");
  if (remainingSeconds <= 60) {
    timerBoxEl.classList.add("exam-timer--danger");
  } else if (remainingSeconds <= 300) {
    timerBoxEl.classList.add("exam-timer--warning");
  }
}

function setSaveStatus(text, kind = "") {
  saveStatusEl.textContent = text;
  saveStatusEl.className = "exam-save-status" + (kind ? ` exam-save-status--${kind}` : "");
}

function updateProgress() {
  const total = examState ? examState.questions.length : 0;
  const answered = confirmedAnswers.size;
  const pct = total > 0 ? Math.round((answered / total) * 100) : 0;
  progressFillEl.style.width = `${pct}%`;
  progressTextEl.textContent = `${answered} / ${total} answered`;
}

function renderGrid() {
  if (!examState) return;
  gridEl.innerHTML = "";
  examState.questions.forEach((q, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exam-q-num";
    btn.textContent = String(q.number);
    // Outlined/answered ONLY after server confirmation.
    if (confirmedAnswers.has(q.id)) {
      btn.classList.add("is-answered");
    }
    if (idx === currentIndex) {
      btn.classList.add("is-current");
    }
    btn.addEventListener("click", () => {
      currentIndex = idx;
      renderQuestion();
      renderGrid();
    });
    gridEl.appendChild(btn);
  });
}

function formatQuestionType(type) {
  return String(type || "MULTIPLE_CHOICE").replaceAll("_", " ");
}

function renderQuestion() {
  if (!examState || !examState.questions.length) return;
  const q = examState.questions[currentIndex];
  qNumBadgeEl.textContent = `Q${q.number}`;
  qTypeBadgeEl.textContent = formatQuestionType(q.type);
  qTextEl.textContent = q.text;

  const confirmedKey = confirmedAnswers.get(q.id) || null;
  const pendingKey = pendingSelection.get(q.id) || null;
  const activeKey = pendingKey || confirmedKey;

  qOptionsEl.innerHTML = "";
  q.options.forEach((opt) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exam-option";
    const isSelected = activeKey === opt.key;
    const isConfirmed = confirmedKey === opt.key && !pendingKey;
    if (isSelected) btn.classList.add("is-selected");

    btn.innerHTML = `
      <span class="exam-option__key">${escapeHtml(opt.label)}</span>
      <span class="exam-option__text">${escapeHtml(opt.text)}</span>
      ${isConfirmed ? `<span class="exam-option__state">Saved</span>` : isSelected && pendingKey ? `<span class="exam-option__state" style="color:var(--status-warning-text);">Saving...</span>` : ""}
    `;
    btn.addEventListener("click", () => selectOption(q.id, opt.key));
    qOptionsEl.appendChild(btn);
  });

  btnPrev.disabled = currentIndex === 0;
  btnNext.disabled = currentIndex >= examState.questions.length - 1;
}

async function sendAnswerToServer(questionId, optionKey) {
  try {
    const res = await apiRequest(`/api/student/attempts/${attemptId}/answers`, {
      method: "PUT",
      body: { question_id: questionId, selected_option: optionKey },
    });
    if (res && res.saved) {
      retryQueue.delete(questionId);
      if ((pendingSelection.get(questionId) || confirmedAnswers.get(questionId)) === optionKey) {
        pendingSelection.delete(questionId);
      }
      confirmedAnswers.set(questionId, res.selected_option);
      setSaveStatus("All changes saved", "saved");
      updateProgress();
      renderGrid();
      renderQuestion();
    }
  } catch (err) {
    if (err.status === 409) {
      window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
      return;
    }
    retryQueue.set(questionId, optionKey);
    setSaveStatus("Retrying save...", "pending");
  }
}

async function selectOption(questionId, originalOptionKey) {
  pendingSelection.set(questionId, originalOptionKey);
  setSaveStatus("Saving...", "pending");
  renderQuestion();
  await sendAnswerToServer(questionId, originalOptionKey);
}

async function flushRetries() {
  if (submitting || retryQueue.size === 0) return;
  const entries = Array.from(retryQueue.entries());
  for (const [qid, optKey] of entries) {
    await sendAnswerToServer(qid, optKey);
  }
}

async function sendHeartbeat() {
  if (submitting || !attemptId) return;
  try {
    const res = await apiRequest(`/api/student/attempts/${attemptId}/heartbeat`, {
      method: "POST",
      body: {},
    });
    if (res.auto_submitted) {
      stopLoops();
      window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
      return;
    }
    if (typeof res.remaining_seconds === "number") {
      remainingSeconds = res.remaining_seconds;
      updateTimerDisplay();
    }
  } catch (_err) {
    // Heartbeat failure: server pauses timer after ~15s silence; keep retrying silently.
  }
}

function stopLoops() {
  if (timerInterval) {
    clearInterval(timerInterval);
    timerInterval = null;
  }
  if (heartbeatInterval) {
    clearInterval(heartbeatInterval);
    heartbeatInterval = null;
  }
  if (retryInterval) {
    clearInterval(retryInterval);
    retryInterval = null;
  }
}

async function finalizeSubmit() {
  if (submitting) return;
  submitting = true;
  stopLoops();
  try {
    await apiRequest(`/api/student/attempts/${attemptId}/submit`, {
      method: "POST",
      body: {},
    });
    window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
  } catch (err) {
    submitting = false;
    setAlert(alertEl, err.message, "error");
    startLoops();
  }
}

async function openSubmitDialog() {
  setAlert(alertEl, "");
  if (retryQueue.size > 0) {
    await flushRetries();
  }
  let summary;
  try {
    summary = await apiRequest(`/api/student/attempts/${attemptId}/summary`);
  } catch (err) {
    setAlert(alertEl, err.message, "error");
    return;
  }

  const confirmed = await confirmDialog({
    title: "Submit Exam?",
    message: `You have answered ${summary.answered_count} of ${summary.total_questions} questions. ${summary.unanswered_count} left unanswered.`,
    confirmLabel: "Submit Now",
    cancelLabel: "Review More",
    confirmClass: "btn--success",
  });
  if (!confirmed) return;
  await finalizeSubmit();
}

function startLoops() {
  stopLoops();
  timerInterval = window.setInterval(() => {
    if (remainingSeconds > 0) {
      remainingSeconds -= 1;
      updateTimerDisplay();
      if (remainingSeconds === 0) {
        sendHeartbeat();
      }
    }
  }, 1000);

  const hbMs = ((examState && examState.heartbeat_interval_seconds) || 5) * 1000;
  heartbeatInterval = window.setInterval(sendHeartbeat, hbMs);
  retryInterval = window.setInterval(flushRetries, 3000);
}

btnPrev.addEventListener("click", () => {
  if (currentIndex > 0) {
    currentIndex -= 1;
    renderQuestion();
    renderGrid();
  }
});

btnNext.addEventListener("click", () => {
  if (examState && currentIndex < examState.questions.length - 1) {
    currentIndex += 1;
    renderQuestion();
    renderGrid();
  }
});

btnOpenSubmit.addEventListener("click", openSubmitDialog);

async function init() {
  if (!student) return;
  if (!attemptId) {
    window.location.href = "/student/dashboard.html";
    return;
  }

  try {
    const data = await apiRequest(`/api/student/attempts/${attemptId}`);
    if (data.status === "SUBMITTED" || data.status === "AUTO_SUBMITTED") {
      window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
      return;
    }

    examState = data;
    nameEl.textContent = data.student_name;
    matricEl.textContent = data.matric_number;
    titleEl.textContent = data.exam_title;
    metaEl.textContent = `${data.exam_type} · ${data.duration_minutes} min`;
    document.title = `${data.exam_title} | CBT Exam`;

    confirmedAnswers.clear();
    Object.entries(data.answers || {}).forEach(([qid, optKey]) => {
      confirmedAnswers.set(Number(qid), optKey);
    });

    remainingSeconds = data.remaining_seconds;
    updateTimerDisplay();
    updateProgress();
    renderQuestion();
    renderGrid();
    startLoops();
  } catch (err) {
    setAlert(alertEl, err.message, "error");
    qTextEl.textContent = "Unable to load exam.";
  }
}

init();
