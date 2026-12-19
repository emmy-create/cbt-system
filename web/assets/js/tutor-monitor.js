// Tutor Live Monitor page: 5s flicker-free polling and audited invigilator actions.

import { apiRequest, buildQuery } from "./api.js";
import {
  getQueryParam,
  initTutorShell,
  renderAdditionalRoleBanner,
} from "./tutor-shell.js";
import { confirmDialog, escapeHtml, openModal, showToast } from "./ui.js";

const REFRESH_MS = 5000;

let ctx = null;
let selectedExamId = null;
let lastStudents = [];
let pollTimer = null;
let isFetching = false;

function formatSeconds(sec) {
  const safe = Math.max(0, Number(sec) || 0);
  const h = Math.floor(safe / 3600);
  const m = Math.floor((safe % 3600) / 60);
  const s = safe % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

function statusBadgeClass(status) {
  if (status === "ONLINE") return "badge--success";
  if (status === "PAUSED") return "badge--warning";
  if (status === "SUBMITTED") return "badge--navy";
  return "badge--muted";
}

function updateSummary(summary) {
  const set = (id, val) => {
    const el = document.getElementById(id);
    if (el && el.textContent !== String(val)) {
      el.textContent = String(val);
    }
  };
  set("stat-online", summary.online || 0);
  set("stat-paused", summary.paused || 0);
  set("stat-submitted", summary.submitted || 0);
  set("stat-not-started", summary.not_started || 0);
}

function buildRowHtml(row) {
  const actions = [];
  if (row.attempt_id) {
    if (row.can_release) {
      actions.push(
        `<button type="button" class="btn btn--outline btn--sm" data-action="release" data-attempt="${row.attempt_id}" data-matric="${escapeHtml(row.matric_number)}" data-name="${escapeHtml(row.full_name)}">Release</button>`
      );
    }
    if (row.can_extend) {
      actions.push(
        `<button type="button" class="btn btn--outline-primary btn--sm" data-action="extend" data-attempt="${row.attempt_id}" data-matric="${escapeHtml(row.matric_number)}" data-name="${escapeHtml(row.full_name)}">+ Time</button>`
      );
    }
    if (row.can_pause) {
      actions.push(
        `<button type="button" class="btn btn--warning btn--sm" data-action="pause" data-attempt="${row.attempt_id}" data-matric="${escapeHtml(row.matric_number)}" data-name="${escapeHtml(row.full_name)}">Pause</button>`
      );
    }
    if (row.can_resume) {
      actions.push(
        `<button type="button" class="btn btn--success btn--sm" data-action="resume" data-attempt="${row.attempt_id}" data-matric="${escapeHtml(row.matric_number)}" data-name="${escapeHtml(row.full_name)}">Resume</button>`
      );
    }
  }
  const violClass = row.violation_count > 0 ? "badge badge--danger" : "text-muted";
  return `
    <td><strong>${escapeHtml(row.full_name)}</strong></td>
    <td><code>${escapeHtml(row.matric_number)}</code></td>
    <td><span class="badge ${statusBadgeClass(row.status)}">${escapeHtml(row.status_label)}</span></td>
    <td>${row.answered_count} / ${row.total_questions}</td>
    <td><code>${formatSeconds(row.remaining_seconds)}</code></td>
    <td><span class="${violClass}">${row.violation_count}</span></td>
    <td>${escapeHtml(row.ip_address || "-")}</td>
    <td>${escapeHtml(row.computer_name || "-")}</td>
    <td style="text-align: right; white-space: nowrap;">
      <div class="btn-group" style="justify-content: flex-end; gap: 0.35rem; display: inline-flex;">
        ${actions.join("") || '<span class="text-muted">-</span>'}
      </div>
    </td>
  `;
}

function renderTableRows(students) {
  const tbody = document.getElementById("monitor-table-body");
  if (!tbody) return;

  const query = (document.getElementById("monitor-search")?.value || "").trim().toUpperCase();
  const filtered = query
    ? students.filter(
        (s) =>
          (s.full_name || "").toUpperCase().includes(query) ||
          (s.matric_number || "").toUpperCase().includes(query)
      )
    : students;

  if (!selectedExamId) {
    tbody.innerHTML = `<tr><td colspan="9" class="text-center text-muted" style="padding: 2rem;">No active exam selected.</td></tr>`;
    return;
  }

  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="9" class="text-center text-muted" style="padding: 2rem;">No matching students found.</td></tr>`;
    return;
  }

  // Targeted DOM reconciliation so the table updates without flicker.
  const existingRows = new Map();
  for (const tr of tbody.querySelectorAll("tr[data-student-id]")) {
    existingRows.set(tr.getAttribute("data-student-id"), tr);
  }

  if (existingRows.size === 0 && tbody.children.length > 0) {
    tbody.innerHTML = "";
  }

  const keepIds = new Set();
  filtered.forEach((row, index) => {
    const key = String(row.student_id);
    keepIds.add(key);
    const html = buildRowHtml(row);
    let tr = existingRows.get(key);
    if (!tr) {
      tr = document.createElement("tr");
      tr.setAttribute("data-student-id", key);
      tr.innerHTML = html;
      tbody.appendChild(tr);
    } else if (tr.dataset.snapshot !== html) {
      tr.innerHTML = html;
    }
    tr.dataset.snapshot = html;

    if (tbody.children[index] !== tr) {
      tbody.insertBefore(tr, tbody.children[index] || null);
    }
  });

  for (const [key, tr] of existingRows.entries()) {
    if (!keepIds.has(key)) {
      tr.remove();
    }
  }
}

async function loadExams() {
  const qs = buildQuery({ account_id: ctx.accountId });
  const data = await apiRequest(`/api/tutor/monitor/exams${qs}`);
  renderAdditionalRoleBanner(data.working_as);

  const select = document.getElementById("monitor-exam-select");
  const exams = data.exams || [];
  if (exams.length === 0) {
    select.innerHTML = `<option value="">No active exams</option>`;
    selectedExamId = null;
    updateSummary({ online: 0, paused: 0, submitted: 0, not_started: 0 });
    renderTableRows([]);
    return;
  }

  select.innerHTML = exams
    .map(
      (e) =>
        `<option value="${e.id}">${escapeHtml(e.course_code)} - ${escapeHtml(e.title)} (${escapeHtml(e.type)})</option>`
    )
    .join("");

  const fromUrl = Number(getQueryParam("exam_id"));
  const validFromUrl = exams.some((e) => e.id === fromUrl) ? fromUrl : null;
  selectedExamId = validFromUrl || (exams.some((e) => e.id === selectedExamId) ? selectedExamId : exams[0].id);
  select.value = String(selectedExamId);
}

async function refreshMonitor() {
  if (!selectedExamId || isFetching) return;
  isFetching = true;
  try {
    const qs = buildQuery({ account_id: ctx.accountId });
    const data = await apiRequest(`/api/tutor/exams/${selectedExamId}/monitor${qs}`);
    renderAdditionalRoleBanner(data.working_as);

    const titleEl = document.getElementById("monitor-exam-title");
    const metaEl = document.getElementById("monitor-exam-meta");
    if (titleEl && data.exam) {
      titleEl.textContent = `${data.exam.course_code} - ${data.exam.title}`;
    }
    if (metaEl && data.exam) {
      metaEl.textContent = `${data.exam.type} • ${data.exam.duration_minutes} mins • ${(data.students || []).length} enrolled`;
    }

    updateSummary(data.summary || {});
    lastStudents = data.students || [];
    renderTableRows(lastStudents);

    const stamp = document.getElementById("monitor-last-updated");
    if (stamp) {
      stamp.textContent = `Updated ${new Date().toLocaleTimeString()} (auto 5s)`;
    }
  } catch (err) {
    showToast(err.message || "Failed to refresh monitor.", "error");
  } finally {
    isFetching = false;
  }
}

async function handleActionClick(btn) {
  const action = btn.getAttribute("data-action");
  const attemptId = btn.getAttribute("data-attempt");
  const matric = btn.getAttribute("data-matric") || "";
  const name = btn.getAttribute("data-name") || "";
  const qs = buildQuery({ account_id: ctx.accountId });

  if (action === "release") {
    const ok = await confirmDialog({
      title: "Release Login",
      message: `Release the active login session for ${name} (${matric})? They will be able to log in again and resume from their saved answers.`,
      confirmText: "Release Login",
      cancelText: "Cancel",
    });
    if (!ok) return;
    try {
      await apiRequest(`/api/tutor/attempts/${attemptId}/release-login${qs}`, { method: "POST" });
      showToast(`Login released for ${matric}.`, "success");
      await refreshMonitor();
    } catch (err) {
      showToast(err.message, "error");
    }
    return;
  }

  if (action === "pause") {
    const ok = await confirmDialog({
      title: "Pause Student Exam",
      message: `Pause ${name} (${matric})? Their exam timer will stop until you resume them.`,
      confirmText: "Pause",
      cancelText: "Cancel",
    });
    if (!ok) return;
    try {
      await apiRequest(`/api/tutor/attempts/${attemptId}/pause${qs}`, { method: "POST" });
      showToast(`Paused ${matric}.`, "success");
      await refreshMonitor();
    } catch (err) {
      showToast(err.message, "error");
    }
    return;
  }

  if (action === "resume") {
    const ok = await confirmDialog({
      title: "Resume Student Exam",
      message: `Resume ${name} (${matric})? Their exam timer will continue counting down.`,
      confirmText: "Resume",
      cancelText: "Cancel",
    });
    if (!ok) return;
    try {
      await apiRequest(`/api/tutor/attempts/${attemptId}/resume${qs}`, { method: "POST" });
      showToast(`Resumed ${matric}.`, "success");
      await refreshMonitor();
    } catch (err) {
      showToast(err.message, "error");
    }
    return;
  }

  if (action === "extend") {
    const minutes = await promptExtendMinutes(name, matric);
    if (!minutes) return;
    try {
      await apiRequest(`/api/tutor/attempts/${attemptId}/extend-time${qs}`, {
        method: "POST",
        body: { minutes },
      });
      showToast(`Added ${minutes} minute(s) for ${matric}.`, "success");
      await refreshMonitor();
    } catch (err) {
      showToast(err.message, "error");
    }
  }
}

function promptExtendMinutes(name, matric) {
  return new Promise((resolve) => {
    const { overlay, close } = openModal({
      title: "Extend Time",
      bodyHtml: `
        <p style="margin-top: 0;">Add extra minutes for <strong>${escapeHtml(name)}</strong> (<code>${escapeHtml(matric)}</code>).</p>
        <div class="field mt-2">
          <label class="field__label" for="extend-minutes-input">Minutes to add (1 - 240)</label>
          <input type="number" id="extend-minutes-input" class="input" min="1" max="240" value="5">
        </div>
      `,
      footerHtml: `
        <button type="button" class="btn btn--outline" data-modal-cancel>Cancel</button>
        <button type="button" class="btn btn--primary" data-modal-confirm>Add Time</button>
      `,
      onClose: () => resolve(null),
    });

    const input = overlay.querySelector("#extend-minutes-input");
    const cancelBtn = overlay.querySelector("[data-modal-cancel]");
    const confirmBtn = overlay.querySelector("[data-modal-confirm]");
    if (input) input.focus();

    cancelBtn.addEventListener("click", () => {
      close();
      resolve(null);
    });
    confirmBtn.addEventListener("click", () => {
      const val = Number(input.value);
      if (!Number.isInteger(val) || val < 1 || val > 240) {
        showToast("Enter a whole number between 1 and 240.", "error");
        return;
      }
      close();
      resolve(val);
    });
  });
}

async function main() {
  ctx = await initTutorShell({
    active: "monitor",
    title: "Live Monitor",
    subtitle: "Watch active exams in real time and manage student sessions",
  });
  if (!ctx) return;

  await loadExams();
  await refreshMonitor();

  document.getElementById("monitor-exam-select").addEventListener("change", async (e) => {
    selectedExamId = Number(e.target.value) || null;
    await refreshMonitor();
  });

  document.getElementById("monitor-search").addEventListener("input", () => {
    renderTableRows(lastStudents);
  });

  document.getElementById("btn-monitor-refresh").addEventListener("click", () => {
    refreshMonitor();
  });

  document.getElementById("monitor-table-body").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-action]");
    if (btn) handleActionClick(btn);
  });

  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(() => {
    if (!document.hidden && selectedExamId) {
      refreshMonitor();
    }
  }, REFRESH_MS);
}

main();
