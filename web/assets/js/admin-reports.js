// Admin Reports page controller: participation counts by session and semester/term,
// row-click absent student modal, and Excel download. Admin never sees questions.

import { apiDownload, apiRequest, buildQuery } from "./api.js";
import { initAdminShell } from "./shell.js";
import { escapeHtml, openModal, setAlert, showToast } from "./ui.js";

let periodLabel = "Semester";
let periodLabelPlural = "Semesters";
let sessionsCache = [];
let selectedSessionId = "";
let selectedSemesterId = "";

function renderPeriodOptions() {
  const periodSelect = document.getElementById("filter-period");
  const options = [`<option value="">All ${escapeHtml(periodLabelPlural)}</option>`];
  const filteredSessions = selectedSessionId
    ? sessionsCache.filter((s) => String(s.id) === String(selectedSessionId))
    : sessionsCache;

  for (const sess of filteredSessions) {
    for (const sem of sess.semesters || []) {
      const label = selectedSessionId ? sem.display_name : `${sess.name} - ${sem.display_name}`;
      const selected = String(sem.id) === String(selectedSemesterId) ? "selected" : "";
      options.push(`<option value="${sem.id}" ${selected}>${escapeHtml(label)}</option>`);
    }
  }
  periodSelect.innerHTML = options.join("");
}

function renderSessionOptions() {
  const sessSelect = document.getElementById("filter-session");
  const options = [`<option value="">All Sessions</option>`];
  for (const sess of sessionsCache) {
    const selected = String(sess.id) === String(selectedSessionId) ? "selected" : "";
    options.push(`<option value="${sess.id}" ${selected}>${escapeHtml(sess.name)}</option>`);
  }
  sessSelect.innerHTML = options.join("");
  renderPeriodOptions();
}

function renderTotalsCards(totals) {
  const grid = document.getElementById("reports-totals-grid");
  const cards = [
    { label: "Held Assessments", value: totals.assessments_held ?? 0, accent: "navy" },
    { label: "Students Enrolled (Held)", value: totals.enrolled ?? 0, accent: "blue" },
    { label: "Took Assessment", value: totals.took_count ?? 0, accent: "green" },
    { label: "Did Not Take", value: totals.did_not_take_count ?? 0, accent: "orange" },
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

async function openAbsentModal(examId, label) {
  try {
    const data = await apiRequest(`/api/admin/reports/absent/${examId}`);
    const students = data.students || [];
    const bodyHtml = students.length
      ? `
        <p class="text-muted" style="margin-bottom:10px;">
          ${escapeHtml(students.length)} student(s) have not submitted <strong>${escapeHtml(data.exam_title)}</strong>
          (${escapeHtml(data.course_code)}).
        </p>
        <div class="table-wrap" style="max-height:360px;overflow:auto;">
          <table class="table">
            <thead>
              <tr>
                <th>Matric Number</th>
                <th>Full Name</th>
                <th>Department</th>
                <th>Level</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              ${students
                .map(
                  (s) => `
                <tr>
                  <td class="text-mono">${escapeHtml(s.matric_number)}</td>
                  <td>${escapeHtml(s.full_name)}</td>
                  <td>${escapeHtml(s.department || "—")}</td>
                  <td>${s.level ? escapeHtml(s.level) : "—"}</td>
                  <td><span class="badge ${s.status === "ABSENT" ? "badge--neutral" : "badge--warning"}">${escapeHtml(s.status)}</span></td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`
      : `<div class="empty-state">All enrolled students have submitted this assessment.</div>`;

    openModal({
      title: `Did Not Take — ${label}`,
      bodyHtml,
      size: "lg",
      buttons: [
        { label: "Close", className: "btn btn--primary btn--sm", onClick: ({ close }) => close() },
      ],
    });
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadReports() {
  const alertEl = document.getElementById("reports-alert");
  const tbody = document.getElementById("reports-tbody");
  const tfoot = document.getElementById("reports-tfoot");
  setAlert(alertEl, "");

  try {
    const qs = buildQuery({
      session_id: selectedSessionId,
      semester_id: selectedSemesterId,
    });
    const data = await apiRequest(`/api/admin/reports${qs}`);

    periodLabel = data.period_label || "Semester";
    periodLabelPlural = periodLabel === "Term" ? "Terms" : "Semesters";
    document.getElementById("col-period-label").textContent = periodLabel;

    sessionsCache = data.sessions || [];
    renderSessionOptions();

    const items = data.items || [];
    const totals = data.totals || {};
    renderTotalsCards(totals);
    document.getElementById("reports-count").textContent = `(${items.length})`;

    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="empty-state">No assessments found for the selected filter.</td></tr>`;
      tfoot.innerHTML = "";
      return;
    }

    tbody.innerHTML = items
      .map((row) => {
        const notHeld = Boolean(row.not_yet_held);
        const statusBadge = notHeld
          ? `<span class="badge badge--neutral">Not yet held</span>`
          : `<span class="badge badge--success">Held</span>`;
        const tutorHtml =
          row.tutor_name === "Unclaimed"
            ? `<span class="text-muted">Unclaimed</span>`
            : escapeHtml(row.tutor_name);

        return `
        <tr class="report-row" data-exam-id="${row.exam_id}" data-label="${escapeHtml(`${row.course_code} - ${row.exam_title}`)}" style="cursor:pointer;${notHeld ? "opacity:0.75;" : ""}">
          <td>
            <div>${escapeHtml(row.session_name)}</div>
            <div class="text-muted" style="font-size:0.82rem;">${escapeHtml(row.semester_name)}</div>
          </td>
          <td>
            <div><strong>${escapeHtml(row.course_code)}</strong></div>
            <div class="text-muted" style="font-size:0.82rem;">${escapeHtml(row.course_title)}</div>
          </td>
          <td>
            <div>${escapeHtml(row.exam_title)}</div>
            <div class="text-muted" style="font-size:0.82rem;">${escapeHtml(row.exam_type)}</div>
          </td>
          <td>${tutorHtml}</td>
          <td style="text-align:right;">${escapeHtml(row.enrolled)}</td>
          <td style="text-align:right;">${escapeHtml(row.took_count)}</td>
          <td style="text-align:right;">${escapeHtml(row.did_not_take_count)}</td>
          <td>${statusBadge}</td>
        </tr>`;
      })
      .join("");

    tfoot.innerHTML = `
      <tr style="font-weight:700;background:var(--surface-muted, #f1f5f9);">
        <td colspan="4">Totals (held assessments only; "Not yet held" excluded)</td>
        <td style="text-align:right;">${escapeHtml(totals.enrolled ?? 0)}</td>
        <td style="text-align:right;">${escapeHtml(totals.took_count ?? 0)}</td>
        <td style="text-align:right;">${escapeHtml(totals.did_not_take_count ?? 0)}</td>
        <td></td>
      </tr>`;

    tbody.querySelectorAll(".report-row").forEach((tr) => {
      tr.addEventListener("click", () => {
        const examId = Number(tr.getAttribute("data-exam-id"));
        const label = tr.getAttribute("data-label") || "Assessment";
        openAbsentModal(examId, label);
      });
    });
  } catch (err) {
    setAlert(alertEl, err.message, "error");
    tbody.innerHTML = `<tr><td colspan="8" class="empty-state">Unable to load reports.</td></tr>`;
    tfoot.innerHTML = "";
  }
}

async function init() {
  const shell = await initAdminShell({
    active: "reports",
    title: "Reports",
    subtitle: "Assessment participation summary across courses (no questions shown)",
  });
  if (!shell) return;

  const sessSelect = document.getElementById("filter-session");
  const periodSelect = document.getElementById("filter-period");

  sessSelect.addEventListener("change", () => {
    selectedSessionId = sessSelect.value;
    selectedSemesterId = "";
    renderPeriodOptions();
    loadReports();
  });

  periodSelect.addEventListener("change", () => {
    selectedSemesterId = periodSelect.value;
    loadReports();
  });

  document.getElementById("btn-refresh-reports").addEventListener("click", () => loadReports());

  document.getElementById("btn-download-report").addEventListener("click", async () => {
    try {
      const qs = buildQuery({
        session_id: selectedSessionId,
        semester_id: selectedSemesterId,
      });
      await apiDownload(`/api/admin/reports/export${qs}`, "admin_report.xlsx");
      showToast("Report downloaded.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  await loadReports();
}

init();
