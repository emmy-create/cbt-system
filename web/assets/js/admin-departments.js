// Admin Departments page controller: list, add, rename, delete (blocked while in use).

import { apiRequest } from "./api.js";
import { initAdminShell } from "./shell.js";
import { confirmDialog, escapeHtml, openModal, setAlert, showToast } from "./ui.js";

let departments = [];

function renderTable() {
  const countEl = document.getElementById("dept-count");
  const tbody = document.getElementById("dept-tbody");
  countEl.textContent = `(${departments.length})`;

  if (!departments.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state"><strong>No departments yet</strong>Add one above (e.g. Computer Science).</td></tr>`;
    return;
  }

  tbody.innerHTML = departments
    .map((d, idx) => {
      const u = d.usage || { users: 0, courses: 0, students: 0, total: 0 };
      const inUse = u.total > 0;
      return `
        <tr>
          <td>${idx + 1}</td>
          <td><strong>${escapeHtml(d.name)}</strong></td>
          <td>${u.users}</td>
          <td>${u.courses}</td>
          <td>${u.students}</td>
          <td style="text-align:right;white-space:nowrap;">
            <button type="button" class="btn btn--outline btn--sm" data-rename="${d.id}">Rename</button>
            <button type="button" class="btn btn--danger btn--sm" data-delete="${d.id}" ${inUse ? 'title="In use by tutors, courses, or students"' : ""}>Delete</button>
          </td>
        </tr>`;
    })
    .join("");

  tbody.querySelectorAll("[data-rename]").forEach((btn) => {
    btn.addEventListener("click", () => openRenameModal(Number(btn.dataset.rename)));
  });
  tbody.querySelectorAll("[data-delete]").forEach((btn) => {
    btn.addEventListener("click", () => handleDelete(Number(btn.dataset.delete)));
  });
}

async function loadDepartments() {
  const alertEl = document.getElementById("dept-alert");
  setAlert(alertEl, "");
  try {
    const res = await apiRequest("/api/admin/departments");
    departments = res.items || [];
    renderTable();
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

function openRenameModal(deptId) {
  const dept = departments.find((d) => d.id === deptId);
  if (!dept) return;

  openModal({
    title: "Rename Department",
    size: "sm",
    bodyHtml: `
      <div class="field">
        <label class="field__label" for="rename-dept-input">Department Name</label>
        <input class="input" type="text" id="rename-dept-input" value="${escapeHtml(dept.name)}" placeholder="e.g. Computer Science" required>
        <div class="field__hint">Matching tutor, course, and student records will update to this name.</div>
      </div>`,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Save Name",
        className: "btn--primary",
        onClick: async (api, btn) => {
          api.clearError();
          const name = api.bodyEl.querySelector("#rename-dept-input").value.trim();
          if (!name) {
            api.setError("Department name is required.");
            return;
          }
          btn.disabled = true;
          try {
            await apiRequest(`/api/admin/departments/${dept.id}`, {
              method: "PATCH",
              body: { name },
            });
            api.close();
            showToast("Department renamed.", "success");
            await loadDepartments();
          } catch (err) {
            api.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

async function handleDelete(deptId) {
  const dept = departments.find((d) => d.id === deptId);
  if (!dept) return;
  const ok = await confirmDialog({
    title: "Delete Department",
    message: `Delete "${dept.name}"? Departments still in use cannot be deleted.`,
    confirmLabel: "Delete",
    confirmClass: "btn--danger",
  });
  if (!ok) return;

  const alertEl = document.getElementById("dept-alert");
  setAlert(alertEl, "");
  try {
    await apiRequest(`/api/admin/departments/${dept.id}`, { method: "DELETE" });
    showToast(`Deleted "${dept.name}".`, "success");
    await loadDepartments();
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

async function init() {
  const ctx = await initAdminShell({
    active: "departments",
    title: "Departments",
    subtitle: "Manage the shared list of departments used across tutors, courses, and students",
  });
  if (!ctx) return;

  document.getElementById("btn-refresh-depts").addEventListener("click", loadDepartments);
  document.getElementById("form-add-dept").addEventListener("submit", async (e) => {
    e.preventDefault();
    const alertEl = document.getElementById("dept-alert");
    const input = document.getElementById("new-dept-name");
    const btn = document.getElementById("btn-add-dept");
    const name = input.value.trim();
    setAlert(alertEl, "");
    if (!name) {
      setAlert(alertEl, "Department name is required.", "error");
      return;
    }
    btn.disabled = true;
    try {
      await apiRequest("/api/admin/departments", { method: "POST", body: { name } });
      input.value = "";
      showToast("Department added.", "success");
      await loadDepartments();
    } catch (err) {
      setAlert(alertEl, err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  await loadDepartments();
}

init();
