// Matric Tools page controller: search any student, edit/correct matric number, or delete.

import { apiRequest, buildQuery } from "./api.js";
import { initAdminShell } from "./shell.js";
import {
  confirmDialog,
  escapeHtml,
  ICONS,
  openModal,
  renderPagination,
  setAlert,
  showToast,
} from "./ui.js";

const PAGE_SIZE = 25;
let currentPage = 1;
let currentQuery = "";
let lastItems = [];

function alertBox() {
  return document.getElementById("matric-alert");
}

function renderStudents(data) {
  lastItems = data.items || [];
  document.getElementById("students-count").textContent = `(${data.total ?? 0})`;
  const body = document.getElementById("students-body");

  if (lastItems.length === 0) {
    body.innerHTML = `<tr><td colspan="9" class="empty-state"><strong>No students found</strong>Try a different matric number or name search.</td></tr>`;
  } else {
    body.innerHTML = lastItems
      .map((s, idx) => {
        const rowNum = (data.page - 1) * data.page_size + idx + 1;
        return `
          <tr>
            <td class="text-muted">${rowNum}</td>
            <td class="text-mono cell-strong">${escapeHtml(s.matric_number)}</td>
            <td>${escapeHtml(s.surname)}</td>
            <td>${escapeHtml(s.other_names)}</td>
            <td>${escapeHtml(s.department || "—")}</td>
            <td>${escapeHtml(s.level ?? "—")}</td>
            <td>${escapeHtml(s.courses_enrolled)}</td>
            <td>${escapeHtml(s.attempts)}</td>
            <td>
              <div class="cell-actions">
                <button type="button" class="btn btn--outline btn--sm" data-action="edit" data-id="${s.id}">Edit</button>
                <button type="button" class="btn btn--danger-outline btn--sm" data-action="delete" data-id="${s.id}">Delete</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  renderPagination(document.getElementById("students-pagination"), {
    page: data.page || 1,
    pages: data.pages || 1,
    total: data.total || 0,
    pageSize: data.page_size || PAGE_SIZE,
    onPage: (nextPage) => {
      currentPage = nextPage;
      loadStudents();
    },
  });

  body.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const student = lastItems.find((s) => s.id === Number(btn.dataset.id));
      if (!student) return;
      if (btn.dataset.action === "edit") openEditModal(student);
      else handleDelete(student);
    });
  });
}

async function loadStudents({ notify = false } = {}) {
  setAlert(alertBox(), "");
  const qs = buildQuery({ q: currentQuery, page: currentPage, page_size: PAGE_SIZE });
  try {
    const data = await apiRequest(`/api/admin/students${qs}`);
    renderStudents(data);
    if (notify) showToast("Student list refreshed.", "success");
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
  }
}

function openEditModal(student) {
  const levels = ["", 100, 200, 300, 400, 500];
  const levelOptions = levels
    .map((lvl) => {
      const selected = (student.level ?? "") === lvl ? "selected" : "";
      const label = lvl === "" ? "Not set" : `${lvl} Level`;
      return `<option value="${lvl}" ${selected}>${label}</option>`;
    })
    .join("");

  openModal({
    title: "Edit Student / Matric Number",
    subtitle: `Current matric: ${student.matric_number}`,
    bodyHtml: `
      <div class="form-grid">
        <div class="field form-grid__full">
          <label class="field__label" for="edit-matric">Matric Number <span class="field__req">*</span></label>
          <input
            class="input text-mono"
            type="text"
            id="edit-matric"
            value="${escapeHtml(student.matric_number)}"
            placeholder="00/ABC00/000"
            autocomplete="off"
          >
          <span class="field__hint">Any format is accepted; spaces are trimmed and letters are converted to upper-case.</span>
        </div>
        <div class="field">
          <label class="field__label" for="edit-surname">Surname <span class="field__req">*</span></label>
          <input class="input" type="text" id="edit-surname" value="${escapeHtml(student.surname)}" placeholder="Surname">
        </div>
        <div class="field">
          <label class="field__label" for="edit-other-names">Other Names <span class="field__req">*</span></label>
          <input class="input" type="text" id="edit-other-names" value="${escapeHtml(student.other_names)}" placeholder="Other names">
        </div>
        <div class="field">
          <label class="field__label" for="edit-dept">Department</label>
          <input class="input" type="text" id="edit-dept" value="${escapeHtml(student.department || "")}" placeholder="e.g. Computer Science">
        </div>
        <div class="field">
          <label class="field__label" for="edit-level">Level</label>
          <select class="select" id="edit-level">${levelOptions}</select>
        </div>
      </div>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Save Changes",
        className: "btn--primary",
        onClick: async (modal, btn) => {
          modal.clearError();
          const matricInput = modal.bodyEl.querySelector("#edit-matric");
          const matric_number = matricInput.value.trim().toUpperCase();
          matricInput.value = matric_number;
          const surname = modal.bodyEl.querySelector("#edit-surname").value.trim();
          const other_names = modal.bodyEl.querySelector("#edit-other-names").value.trim();
          const department = modal.bodyEl.querySelector("#edit-dept").value.trim();
          const rawLevel = modal.bodyEl.querySelector("#edit-level").value;

          if (!matric_number || !surname || !other_names) {
            modal.setError("Matric number, surname, and other names are required.");
            return;
          }

          btn.disabled = true;
          try {
            await apiRequest(`/api/admin/students/${student.id}`, {
              method: "PATCH",
              body: {
                matric_number,
                surname,
                other_names,
                department,
                level: rawLevel ? Number(rawLevel) : null,
              },
            });
            showToast(`Updated record for ${matric_number}.`, "success");
            modal.close();
            await loadStudents();
          } catch (err) {
            modal.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

async function handleDelete(student) {
  const confirmed = await confirmDialog({
    title: `Delete student ${student.matric_number}?`,
    message: `This removes ${student.surname} ${student.other_names} and their ${student.courses_enrolled} course enrollment(s).`,
    confirmLabel: "Delete",
    cancelLabel: "Cancel",
    confirmClass: "btn--danger",
  });
  if (!confirmed) return;

  try {
    await apiRequest(`/api/admin/students/${student.id}`, { method: "DELETE" });
    showToast(`Deleted student ${student.matric_number}.`, "success");
    await loadStudents();
  } catch (err) {
    if (err.status === 409) {
      const forceOk = await confirmDialog({
        title: "Student has exam attempts",
        message: `${err.message} Do you still want to permanently delete ${student.matric_number} and all their results?`,
        confirmLabel: "Delete Anyway",
        cancelLabel: "Cancel",
        confirmClass: "btn--danger",
      });
      if (!forceOk) return;
      try {
        await apiRequest(`/api/admin/students/${student.id}?force=true`, { method: "DELETE" });
        showToast(`Deleted student ${student.matric_number}.`, "success");
        await loadStudents();
      } catch (err2) {
        setAlert(alertBox(), err2.message, "error");
      }
      return;
    }
    setAlert(alertBox(), err.message, "error");
  }
}

async function init() {
  const ctx = await initAdminShell({
    active: "matric",
    title: "Matric Tools",
    subtitle: "Search students and correct or delete matric numbers across the system",
  });
  if (!ctx) return;

  const refreshBtn = document.getElementById("btn-refresh-students");
  refreshBtn.innerHTML = `${ICONS.refresh}<span>Refresh</span>`;
  refreshBtn.addEventListener("click", () => loadStudents({ notify: true }));

  let timer = null;
  document.getElementById("student-search").addEventListener("input", (e) => {
    currentQuery = e.target.value;
    currentPage = 1;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => loadStudents(), 240);
  });

  await loadStudents();
}

init();
