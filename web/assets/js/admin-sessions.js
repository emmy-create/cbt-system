// Sessions & Semesters page controller.
// Clicking a session expands it to show First and Second Semesters with assigned tutors and "Assign Tutor".

import { apiRequest } from "./api.js";
import { initAdminShell } from "./shell.js";
import {
  confirmDialog,
  escapeHtml,
  formatDate,
  ICONS,
  openModal,
  setAlert,
  showToast,
} from "./ui.js";

let periodLabel = "Semester";
let periodLabelPlural = "Semesters";
let sessions = [];
let activeTutors = [];
const expandedSessionIds = new Set();
const semesterTutorsCache = new Map();

function alertBox() {
  return document.getElementById("sessions-alert");
}

async function fetchActiveTutors() {
  const data = await apiRequest("/api/admin/tutors?status=ACTIVE&page=1&page_size=200");
  activeTutors = data.items || [];
}

async function fetchSemesterTutors(semesterId, { force = false } = {}) {
  if (!force && semesterTutorsCache.has(semesterId)) {
    return semesterTutorsCache.get(semesterId);
  }
  const data = await apiRequest(`/api/admin/semesters/${semesterId}/tutors`);
  const list = data.items || [];
  semesterTutorsCache.set(semesterId, list);
  return list;
}

async function createSessionByName(name) {
  const cleaned = String(name || "").trim();
  if (!cleaned) {
    throw new Error("Please enter a session name (e.g. 2025/2026).");
  }
  const created = await apiRequest("/api/admin/sessions", {
    method: "POST",
    body: { name: cleaned },
  });
  expandedSessionIds.add(created.id);
  const createdNames = (created.semesters || []).map((s) => s.name).join(", ");
  showToast(`Session "${created.name}" created${createdNames ? ` with ${createdNames}` : ""}.`, "success");
  await loadSessions();
}

function openNewSessionModal() {
  openModal({
    title: "Create Academic Session",
    subtitle: "Periods are created automatically based on your active Period Type setting (Semester or Term).",
    size: "sm",
    bodyHtml: `
      <form id="modal-session-form">
        <div class="field">
          <label class="field__label" for="modal-session-name">Session Name <span class="field__req">*</span></label>
          <input class="input" type="text" id="modal-session-name" placeholder="e.g. 2025/2026" autocomplete="off" required>
        </div>
      </form>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Create Session",
        className: "btn--primary",
        onClick: async (modal, btn) => {
          modal.clearError();
          const name = modal.bodyEl.querySelector("#modal-session-name").value;
          btn.disabled = true;
          try {
            await createSessionByName(name);
            modal.close();
          } catch (err) {
            modal.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

function openRenameSessionModal(session) {
  openModal({
    title: "Rename Session",
    subtitle: `Current name: ${session.name}`,
    size: "sm",
    bodyHtml: `
      <div class="field">
        <label class="field__label" for="rename-session-name">Session Name <span class="field__req">*</span></label>
        <input class="input" type="text" id="rename-session-name" value="${escapeHtml(session.name)}" placeholder="e.g. 2025/2026" required>
      </div>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Save Name",
        className: "btn--primary",
        onClick: async (modal, btn) => {
          modal.clearError();
          const name = modal.bodyEl.querySelector("#rename-session-name").value.trim();
          if (!name) {
            modal.setError("Session name cannot be empty.");
            return;
          }
          btn.disabled = true;
          try {
            await apiRequest(`/api/admin/sessions/${session.id}`, {
              method: "PATCH",
              body: { name },
            });
            showToast("Session renamed.", "success");
            modal.close();
            await loadSessions();
          } catch (err) {
            modal.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

async function openAssignTutorModal(session, semester) {
  try {
    await fetchActiveTutors();
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
    return;
  }
  const assigned = await fetchSemesterTutors(semester.id, { force: true });
  const assignedIds = new Set(assigned.map((t) => t.id));
  const available = activeTutors.filter((t) => !assignedIds.has(t.id));

  if (available.length === 0) {
    openModal({
      title: "Assign Tutor",
      subtitle: `${session.name} — ${semester.name}`,
      size: "sm",
      bodyHtml: `<p class="text-secondary" style="margin:0;">All active tutors are already assigned to this ${escapeHtml(periodLabel.toLowerCase())}, or no active tutors exist yet.</p>`,
      buttons: [{ label: "Close", className: "btn--primary" }],
    });
    return;
  }

  const optionsHtml = available
    .map(
      (t) =>
        `<option value="${t.id}">${escapeHtml(t.full_name)} (${escapeHtml(t.email)})</option>`
    )
    .join("");

  openModal({
    title: "Assign Tutor",
    subtitle: `${session.name} — ${semester.name}`,
    size: "sm",
    bodyHtml: `
      <div class="field">
        <label class="field__label" for="assign-tutor-select">Select Active Tutor</label>
        <select class="select" id="assign-tutor-select">${optionsHtml}</select>
        <span class="field__hint">Assigned tutors can open this session and ${escapeHtml(periodLabel.toLowerCase())} in their portal.</span>
      </div>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Assign Tutor",
        className: "btn--primary",
        onClick: async (modal, btn) => {
          modal.clearError();
          const tutorId = Number(modal.bodyEl.querySelector("#assign-tutor-select").value);
          btn.disabled = true;
          try {
            await apiRequest(`/api/admin/semesters/${semester.id}/tutors`, {
              method: "POST",
              body: { tutor_id: tutorId },
            });
            semesterTutorsCache.delete(semester.id);
            showToast(`Tutor assigned to ${session.name} (${semester.name}).`, "success");
            modal.close();
            await loadSessions();
          } catch (err) {
            modal.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

function renderSemesterBox(session, semester, isSecond) {
  const tutors = semesterTutorsCache.get(semester.id);
  let tutorsHtml = `<div class="text-muted" style="font-size:0.84rem;">Loading assigned tutors...</div>`;
  if (Array.isArray(tutors)) {
    if (tutors.length === 0) {
      tutorsHtml = `<div class="text-muted" style="font-size:0.84rem;">No tutors assigned yet.</div>`;
    } else {
      tutorsHtml = `<div class="assigned-list">${tutors
        .map(
          (t) => `
          <div class="assigned-item">
            <div>
              <div class="assigned-item__name">${escapeHtml(t.full_name)}</div>
              <div class="assigned-item__email">${escapeHtml(t.email)}</div>
            </div>
            <button
              type="button"
              class="btn btn--danger-outline btn--sm"
              data-unassign
              data-semester-id="${semester.id}"
              data-tutor-id="${t.id}"
              data-tutor-name="${escapeHtml(t.full_name)}"
              data-session-name="${escapeHtml(session.name)}"
              data-semester-name="${escapeHtml(semester.name)}"
            >Remove</button>
          </div>`
        )
        .join("")}</div>`;
    }
  }

  return `
    <div class="semester-box ${isSecond ? "semester-box--second" : ""}">
      <div class="semester-box__header">
        <div>
          <h3 class="semester-box__title">${escapeHtml(semester.name)}</h3>
          <div class="text-muted" style="font-size:0.78rem;">
            ${escapeHtml(semester.course_count)} course(s) · ${escapeHtml(semester.tutor_count)} tutor(s)
          </div>
        </div>
        <button
          type="button"
          class="btn btn--primary btn--sm"
          data-assign
          data-session-id="${session.id}"
          data-semester-id="${semester.id}"
        >
          ${ICONS.plus}<span>Assign Tutor</span>
        </button>
      </div>
      ${tutorsHtml}
    </div>
  `;
}

function renderSessions() {
  document.getElementById("sessions-count").textContent = `(${sessions.length})`;
  const container = document.getElementById("sessions-list");

  if (sessions.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <strong>No academic sessions yet</strong>
        Create a session above (e.g. 2025/2026). ${escapeHtml(periodLabelPlural)} are added automatically based on your Settings.
      </div>
    `;
    return;
  }

  container.innerHTML = sessions
    .map((session) => {
      const expanded = expandedSessionIds.has(session.id);
      const totalCourses = (session.semesters || []).reduce((sum, s) => sum + (s.course_count || 0), 0);
      const semHtml = (session.semesters || [])
        .map((sem, idx) => renderSemesterBox(session, sem, idx === 1))
        .join("");

      return `
        <article class="session-card ${expanded ? "is-expanded" : ""}" data-session-card="${session.id}">
          <div class="session-card__header" data-toggle-session="${session.id}" role="button" tabindex="0" aria-expanded="${expanded}">
            <div class="session-card__toggle">
              <span class="session-card__chevron">${ICONS.chevronRight}</span>
              <div>
                <div class="session-card__name">${escapeHtml(session.name)}</div>
                <div class="session-card__meta">
                  <span>${(session.semesters || []).length} ${escapeHtml(((session.semesters || []).length === 1 ? periodLabel : periodLabelPlural).toLowerCase())}</span>
                  <span>&bull;</span>
                  <span>${totalCourses} course(s)</span>
                  <span>&bull;</span>
                  <span>Created ${escapeHtml(formatDate(session.created_at))}</span>
                </div>
              </div>
            </div>
            <div class="cell-actions">
              <button type="button" class="btn btn--outline btn--sm" data-rename-session="${session.id}">Rename</button>
              <button type="button" class="btn btn--danger-outline btn--sm" data-delete-session="${session.id}">Delete</button>
            </div>
          </div>
          <div class="session-card__body">
            <div class="semesters-grid">${semHtml}</div>
          </div>
        </article>
      `;
    })
    .join("");

  container.querySelectorAll("[data-toggle-session]").forEach((header) => {
    const toggle = async () => {
      const sessionId = Number(header.dataset.toggleSession);
      if (expandedSessionIds.has(sessionId)) {
        expandedSessionIds.delete(sessionId);
        renderSessions();
        return;
      }
      expandedSessionIds.add(sessionId);
      renderSessions();
      const session = sessions.find((s) => s.id === sessionId);
      if (session) {
        await Promise.all(
          (session.semesters || []).map((sem) => fetchSemesterTutors(sem.id, { force: true }))
        );
        renderSessions();
      }
    };
    header.addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      toggle();
    });
    header.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        toggle();
      }
    });
  });

  container.querySelectorAll("[data-rename-session]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const session = sessions.find((s) => s.id === Number(btn.dataset.renameSession));
      if (session) openRenameSessionModal(session);
    });
  });

  container.querySelectorAll("[data-delete-session]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const session = sessions.find((s) => s.id === Number(btn.dataset.deleteSession));
      if (!session) return;
      const ok = await confirmDialog({
        title: `Delete session "${session.name}"?`,
        message: "Sessions containing courses cannot be deleted.",
        confirmLabel: "Delete",
        cancelLabel: "Cancel",
        confirmClass: "btn--danger",
      });
      if (!ok) return;
      try {
        await apiRequest(`/api/admin/sessions/${session.id}`, { method: "DELETE" });
        expandedSessionIds.delete(session.id);
        showToast(`Session "${session.name}" deleted.`, "success");
        await loadSessions();
      } catch (err) {
        setAlert(alertBox(), err.message, "error");
      }
    });
  });

  container.querySelectorAll("[data-assign]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const session = sessions.find((s) => s.id === Number(btn.dataset.sessionId));
      const semester = session?.semesters?.find((sm) => sm.id === Number(btn.dataset.semesterId));
      if (session && semester) openAssignTutorModal(session, semester);
    });
  });

  container.querySelectorAll("[data-unassign]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const { semesterId, tutorId, tutorName, sessionName, semesterName } = btn.dataset;
      const ok = await confirmDialog({
        title: `Remove tutor from ${periodLabel.toLowerCase()}?`,
        message: `Remove ${tutorName} from ${sessionName} (${semesterName})?`,
        confirmLabel: "Remove",
        cancelLabel: "Cancel",
        confirmClass: "btn--danger",
      });
      if (!ok) return;
      try {
        await apiRequest(`/api/admin/semesters/${semesterId}/tutors/${tutorId}`, {
          method: "DELETE",
        });
        semesterTutorsCache.delete(Number(semesterId));
        showToast(`Tutor removed from ${periodLabel.toLowerCase()}.`, "success");
        await loadSessions();
      } catch (err) {
        setAlert(alertBox(), err.message, "error");
      }
    });
  });
}

async function loadSessions({ notify = false } = {}) {
  setAlert(alertBox(), "");
  try {
    const data = await apiRequest("/api/admin/sessions");
    sessions = data.items || [];
    const expandedToLoad = [];
    for (const s of sessions) {
      if (expandedSessionIds.has(s.id)) {
        for (const sem of s.semesters || []) {
          expandedToLoad.push(fetchSemesterTutors(sem.id, { force: true }));
        }
      }
    }
    if (expandedToLoad.length > 0) {
      await Promise.all(expandedToLoad);
    }
    renderSessions();
    if (notify) showToast("Sessions refreshed.", "success");
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
  }
}

async function init() {
  const ctx = await initAdminShell({
    active: "sessions",
    title: "Sessions & Periods",
    subtitle: "Create academic sessions and assign tutors to each period",
  });
  if (!ctx) return;

  periodLabel = ctx.branding?.period_label || "Semester";
  periodLabelPlural = periodLabel === "Term" ? "Terms" : "Semesters";
  const topTitle = document.querySelector(".topbar__title");
  if (topTitle) topTitle.textContent = `Sessions & ${periodLabelPlural}`;
  const topSub = document.querySelector(".topbar__subtitle");
  if (topSub) topSub.textContent = `Create academic sessions and assign tutors to ${periodLabelPlural.toLowerCase()}`;
  document.title = `Sessions & ${periodLabelPlural} | ${ctx.branding.institution_name} CBT`;

  const refreshBtn = document.getElementById("btn-refresh-sessions");
  refreshBtn.innerHTML = `${ICONS.refresh}<span>Refresh</span>`;
  refreshBtn.addEventListener("click", () => loadSessions({ notify: true }));

  const newBtn = document.getElementById("btn-new-session");
  newBtn.innerHTML = `${ICONS.plus}<span>New Session</span>`;
  newBtn.addEventListener("click", openNewSessionModal);

  document.getElementById("form-quick-session").addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlert(alertBox(), "");
    const input = document.getElementById("quick-session-name");
    try {
      await createSessionByName(input.value);
      input.value = "";
    } catch (err) {
      setAlert(alertBox(), err.message, "error");
    }
  });

  await loadSessions();
}

init();
