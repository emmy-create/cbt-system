// Tutor Results page controller: summary cards, results table, Excel exports (single, all, selected).

import { apiDownload, apiRequest, buildQuery } from "./api.js";
import {
  getAccountIdFromUrl,
  getQueryParam,
  getStoredSemesterId,
  initTutorShell,
  renderAdditionalRoleBanner,
} from "./tutor-shell.js";
import { escapeHtml, formatDateTime, setAlert, showToast } from "./ui.js";

const accountId = getAccountIdFromUrl();
const semesterIdFromUrl = getQueryParam("semester_id");
const initialCourseId = getQueryParam("course_id");
const initialExamId = getQueryParam("exam_id");
let activeSemesterId = semesterIdFromUrl ? Number(semesterIdFromUrl) : getStoredSemesterId(accountId);
let selectedCourseId = null;
let selectedExamId = null;
let selectedStudentIds = new Set();

function updateExportButtons() {
  document.getElementById("btn-export-exam").disabled = !selectedExamId;
  document.getElementById("btn-export-course").disabled = !selectedCourseId;
  const selBtn = document.getElementById("btn-export-selected");
  selBtn.textContent = `Export Selected Students (${selectedStudentIds.size})`;
  selBtn.disabled = !selectedExamId || selectedStudentIds.size === 0;
}

function renderSummary(summary) {
  const grid = document.getElementById("results-kpi-grid");
  const cards = [
    { label: "Total Students", value: summary.total_students ?? 0, accent: "navy" },
    { label: "Took Exam", value: summary.took_exam ?? 0, accent: "blue" },
    { label: "Did Not Take", value: summary.did_not_take_exam ?? 0, accent: "orange" },
    { label: "Passed", value: summary.passed ?? 0, accent: "green" },
    { label: "Failed", value: summary.failed ?? 0, accent: "pink" },
    { label: "Average Score", value: summary.average_score ?? 0, accent: "purple" },
    { label: "Pass Rate", value: `${summary.pass_rate ?? 0}%`, accent: "teal" },
  ];
  grid.innerHTML = cards
    .map(
      (c) => `
      <article class="card card--${c.accent}">
        <div class="stat-card__top">
          <span class="stat-card__label">${escapeHtml(c.label)}</span>
        </div>
        <div class="stat-card__value">${escapeHtml(c.value)}</div>
      </article>`
    )
    .join("");
}

function buildStudentIdsQuery(extra = {}) {
  const sp = new URLSearchParams();
  if (accountId) sp.set("account_id", String(accountId));
  Object.entries(extra).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).trim() !== "") sp.set(k, String(v));
  });
  for (const id of selectedStudentIds) {
    sp.append("student_ids", String(id));
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

async function loadResults() {
  const alertEl = document.getElementById("results-alert");
  const tbody = document.getElementById("results-body");
  const selectAll = document.getElementById("select-all-results");
  setAlert(alertEl, "");
  selectedStudentIds.clear();
  selectAll.checked = false;
  updateExportButtons();

  if (!selectedExamId) {
    document.getElementById("results-kpi-grid").innerHTML = "";
    tbody.innerHTML = `<tr><td colspan="8" class="empty-state">No exam selected.</td></tr>`;
    return;
  }

  try {
    const data = await apiRequest(
      `/api/tutor/exams/${selectedExamId}/results${buildQuery({ account_id: accountId })}`
    );
    document.getElementById("results-table-title").textContent = `${data.course_code} \u2014 ${data.exam_title}`;
    renderSummary(data.summary || {});

    const items = data.items || [];
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="empty-state">No students are enrolled in this course.</td></tr>`;
      return;
    }

    tbody.innerHTML = items
      .map((r) => {
        const resClass =
          r.result === "PASSED" ? "result-passed" : r.result === "FAILED" ? "result-failed" : "result-absent";
        return `
        <tr>
          <td><input type="checkbox" class="res-check" data-student-id="${r.student_id}" aria-label="Select ${escapeHtml(r.matric_number)}"></td>
          <td class="text-mono">${escapeHtml(r.matric_number)}</td>
          <td>${escapeHtml(r.full_name)}</td>
          <td>${r.wrote_exam ? escapeHtml(r.score) : "—"}</td>
          <td>${r.wrote_exam ? `${escapeHtml(r.percentage)}%` : "—"}</td>
          <td>${r.wrote_exam ? escapeHtml(r.grade || "—") : "—"}</td>
          <td class="${resClass}">${escapeHtml(r.result)}</td>
          <td>${r.submitted_at ? escapeHtml(formatDateTime(r.submitted_at)) : "—"}</td>
        </tr>`;
      })
      .join("");

    tbody.querySelectorAll(".res-check").forEach((cb) => {
      cb.addEventListener("change", () => {
        const id = Number(cb.getAttribute("data-student-id"));
        if (cb.checked) selectedStudentIds.add(id);
        else selectedStudentIds.delete(id);
        selectAll.checked = items.length > 0 && selectedStudentIds.size === items.length;
        updateExportButtons();
      });
    });
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

async function loadExamsForCourse(preferredExamId = null) {
  const examSelect = document.getElementById("results-exam-select");
  selectedExamId = null;
  if (!selectedCourseId) {
    examSelect.innerHTML = `<option value="">No courses available</option>`;
    await loadResults();
    return;
  }

  try {
    const res = await apiRequest(
      `/api/tutor/exams${buildQuery({ course_id: selectedCourseId, semester_id: activeSemesterId, account_id: accountId })}`
    );
    const exams = res.items || [];
    if (!exams.length) {
      examSelect.innerHTML = `<option value="">No exams in this course</option>`;
      await loadResults();
      return;
    }

    selectedExamId =
      preferredExamId && exams.some((e) => e.id === Number(preferredExamId))
        ? Number(preferredExamId)
        : exams[0].id;

    examSelect.innerHTML = exams
      .map(
        (e) =>
          `<option value="${e.id}" ${e.id === selectedExamId ? "selected" : ""}>${escapeHtml(e.title)} (${escapeHtml(e.type)})</option>`
      )
      .join("");

    await loadResults();
  } catch (err) {
    setAlert(document.getElementById("results-alert"), err.message, "error");
  }
}

async function init() {
  const shell = await initTutorShell({
    active: "results",
    title: "Results",
    subtitle: "View exam summaries and export Excel sheets",
  });
  if (!shell) return;

  const courseSelect = document.getElementById("results-course-select");
  const examSelect = document.getElementById("results-exam-select");

  try {
    const dash = await apiRequest(
      `/api/tutor/dashboard${buildQuery({ semester_id: activeSemesterId, account_id: accountId })}`
    );
    renderAdditionalRoleBanner(dash.working_as);
    activeSemesterId = dash.selected_semester_id || null;
    const courses = dash.courses || [];

    if (!courses.length) {
      courseSelect.innerHTML = `<option value="">No courses available</option>`;
      examSelect.innerHTML = `<option value="">No exams available</option>`;
      updateExportButtons();
      return;
    }

    selectedCourseId =
      initialCourseId && courses.some((c) => c.id === Number(initialCourseId))
        ? Number(initialCourseId)
        : courses[0].id;

    courseSelect.innerHTML = courses
      .map(
        (c) =>
          `<option value="${c.id}" ${c.id === selectedCourseId ? "selected" : ""}>${escapeHtml(c.code)} - ${escapeHtml(c.title)}</option>`
      )
      .join("");

    courseSelect.addEventListener("change", () => {
      selectedCourseId = Number(courseSelect.value);
      loadExamsForCourse(null);
    });

    examSelect.addEventListener("change", () => {
      selectedExamId = examSelect.value ? Number(examSelect.value) : null;
      loadResults();
    });

    document.getElementById("select-all-results").addEventListener("change", (e) => {
      const checked = e.target.checked;
      selectedStudentIds.clear();
      document.querySelectorAll(".res-check").forEach((cb) => {
        cb.checked = checked;
        if (checked) selectedStudentIds.add(Number(cb.getAttribute("data-student-id")));
      });
      updateExportButtons();
    });

    document.getElementById("btn-export-exam").addEventListener("click", async () => {
      if (!selectedExamId) return;
      try {
        await apiDownload(
          `/api/tutor/exams/${selectedExamId}/results/export${buildQuery({ account_id: accountId })}`,
          "exam_results.xlsx"
        );
        showToast("Exam results exported.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btn-export-course").addEventListener("click", async () => {
      if (!selectedCourseId) return;
      try {
        await apiDownload(
          `/api/tutor/courses/${selectedCourseId}/results/export${buildQuery({ account_id: accountId })}`,
          "course_all_results.xlsx"
        );
        showToast("All course results exported.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btn-export-selected").addEventListener("click", async () => {
      if (!selectedExamId || !selectedStudentIds.size) return;
      try {
        await apiDownload(
          `/api/tutor/exams/${selectedExamId}/results/export${buildStudentIdsQuery()}`,
          "selected_students_results.xlsx"
        );
        showToast("Selected students exported.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    await loadExamsForCourse(initialExamId);
  } catch (err) {
    setAlert(document.getElementById("results-alert"), err.message, "error");
  }
}

init();
