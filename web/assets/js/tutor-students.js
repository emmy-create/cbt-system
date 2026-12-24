// Tutor Students page controller: filters, counters, Excel upload, edit, single/bulk/all delete, registration toggle.

import { apiDownload, apiRequest, buildQuery } from "./api.js";
import {
  getAccountIdFromUrl,
  getQueryParam,
  getStoredSemesterId,
  initTutorShell,
  renderAdditionalRoleBanner,
} from "./tutor-shell.js";
import { confirmDialog, escapeHtml, openModal, setAlert, showToast } from "./ui.js";

const accountId = getAccountIdFromUrl();
const semesterIdFromUrl = getQueryParam("semester_id");
const initialCourseId = getQueryParam("course_id");
let activeSemesterId = semesterIdFromUrl ? Number(semesterIdFromUrl) : getStoredSemesterId(accountId);
let selectedCourseId = null;
let selectedIds = new Set();

function updateSelectionUi() {
  const btn = document.getElementById("btn-delete-selected");
  btn.textContent = `Delete selected (${selectedIds.size})`;
  btn.disabled = selectedIds.size === 0;
}

function renderLevelCounters(levelCounts = {}) {
  const el = document.getElementById("students-level-counters");
  el.innerHTML = ["100", "200", "300", "400", "500"]
    .map((lvl) => `<span class="level-pill">${lvl}L: <strong>${escapeHtml(levelCounts[lvl] ?? 0)}</strong></span>`)
    .join("");
}

function renderStudents(data) {
  const totalEl = document.getElementById("students-total-count");
  const tbody = document.getElementById("students-body");
  const regToggle = document.getElementById("toggle-registration-open");
  const selectAll = document.getElementById("select-all-students");
  const items = data.items || [];

  totalEl.textContent = `(${data.total_count ?? 0} total, ${data.filtered_count ?? items.length} shown)`;
  regToggle.checked = Boolean(data.registration_open);
  renderLevelCounters(data.level_counts || {});

  selectedIds.clear();
  selectAll.checked = false;
  updateSelectionUi();

  if (!items.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">No students match the current filter.</td></tr>`;
    return;
  }

  tbody.innerHTML = items
    .map(
      (s, idx) => `
      <tr>
        <td><input type="checkbox" class="student-check" data-student-id="${s.id}" aria-label="Select ${escapeHtml(s.matric_number)}"></td>
        <td>${idx + 1}</td>
        <td class="text-mono">${escapeHtml(s.matric_number)}</td>
        <td>${escapeHtml(s.full_name)}</td>
        <td>${escapeHtml(s.department || "—")}</td>
        <td>${escapeHtml(s.level ?? "—")}</td>
        <td>
          <div style="display:flex; gap:6px;">
            <button type="button" class="btn btn--outline btn--sm" data-edit-student="${s.id}">Edit</button>
            <button type="button" class="btn btn--danger btn--sm" data-remove-student="${s.id}" data-matric="${escapeHtml(s.matric_number)}">Remove</button>
          </div>
        </td>
      </tr>`
    )
    .join("");

  tbody.querySelectorAll(".student-check").forEach((cb) => {
    cb.addEventListener("change", () => {
      const id = Number(cb.getAttribute("data-student-id"));
      if (cb.checked) selectedIds.add(id);
      else selectedIds.delete(id);
      selectAll.checked = items.length > 0 && selectedIds.size === items.length;
      updateSelectionUi();
    });
  });

  tbody.querySelectorAll("[data-edit-student]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.getAttribute("data-edit-student"));
      const student = items.find((x) => x.id === id);
      if (student) openEditStudentModal(student);
    });
  });

  tbody.querySelectorAll("[data-remove-student]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.getAttribute("data-remove-student"));
      const matric = btn.getAttribute("data-matric");
      const ok = await confirmDialog({
        title: `Remove ${matric}?`,
        message: "This removes the student's enrollment from this course only.",
        confirmLabel: "Remove",
        cancelLabel: "Cancel",
      });
      if (!ok) return;
      try {
        await apiRequest(
          `/api/tutor/courses/${selectedCourseId}/students/${id}${buildQuery({ account_id: accountId })}`,
          { method: "DELETE" }
        );
        showToast(`Removed ${matric} from this course.`, "success");
        await loadStudents();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

function openEditStudentModal(student) {
  openModal({
    title: "Edit Student",
    subtitle: "Changes apply to the student's record across courses.",
    bodyHtml: `
      <form id="form-edit-student">
        <div class="field">
          <label class="field__label" for="stu-matric">Matric Number</label>
          <input class="input" id="stu-matric" type="text" value="${escapeHtml(student.matric_number)}" placeholder="00/ABC00/000" required>
        </div>
        <div class="field">
          <label class="field__label" for="stu-name">Full Name</label>
          <input class="input" id="stu-name" type="text" value="${escapeHtml(student.full_name)}" required>
        </div>
        <div class="form-grid">
          <div class="field">
            <label class="field__label" for="stu-dept">Department</label>
            <input class="input" id="stu-dept" type="text" value="${escapeHtml(student.department || "")}" placeholder="e.g. Computer Science">
          </div>
          <div class="field">
            <label class="field__label" for="stu-level">Level</label>
            <select class="select" id="stu-level">
              <option value="">Unspecified</option>
              ${[100, 200, 300, 400, 500]
                .map((lvl) => `<option value="${lvl}" ${Number(student.level) === lvl ? "selected" : ""}>${lvl}</option>`)
                .join("")}
            </select>
          </div>
        </div>
      </form>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline", onClick: ({ close }) => close() },
      {
        label: "Save Changes",
        className: "btn--primary",
        onClick: async ({ close, errorEl, buttonEl }) => {
          const levelVal = document.getElementById("stu-level").value;
          const payload = {
            matric_number: document.getElementById("stu-matric").value.trim(),
            full_name: document.getElementById("stu-name").value.trim(),
            department: document.getElementById("stu-dept").value.trim() || null,
            level: levelVal ? Number(levelVal) : null,
          };
          if (!payload.matric_number || !payload.full_name) {
            setAlert(errorEl, "Matric number and full name are required.", "error");
            return;
          }
          buttonEl.disabled = true;
          try {
            await apiRequest(
              `/api/tutor/courses/${selectedCourseId}/students/${student.id}${buildQuery({ account_id: accountId })}`,
              { method: "PUT", body: payload }
            );
            showToast("Student updated.", "success");
            close();
            await loadStudents();
          } catch (err) {
            setAlert(errorEl, err.message, "error");
          } finally {
            buttonEl.disabled = false;
          }
        },
      },
    ],
  });
}

function openUploadStudentsModal() {
  if (!selectedCourseId) {
    showToast("Please select a course first.", "error");
    return;
  }
  openModal({
    title: "Upload Students (Excel)",
    subtitle: "Required columns: Matric Number, Full Name, Department, Level.",
    bodyHtml: `
      <div class="field">
        <label class="field__label" for="stu-upload-file">Choose .xlsx file</label>
        <input class="input" id="stu-upload-file" type="file" accept=".xlsx" required>
      </div>
      <label class="toggle-row mt-2">
        <input type="checkbox" id="stu-skip-duplicates" checked>
        Skip duplicate matric numbers
      </label>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline", onClick: ({ close }) => close() },
      {
        label: "Upload",
        className: "btn--primary",
        onClick: async ({ close, errorEl, buttonEl }) => {
          const file = document.getElementById("stu-upload-file").files?.[0];
          if (!file) {
            setAlert(errorEl, "Please choose an .xlsx file.", "error");
            return;
          }
          const fd = new FormData();
          fd.append("file", file);
          fd.append("skip_duplicates", document.getElementById("stu-skip-duplicates").checked ? "true" : "false");
          buttonEl.disabled = true;
          try {
            const res = await apiRequest(
              `/api/tutor/courses/${selectedCourseId}/students/upload-excel${buildQuery({ account_id: accountId })}`,
              { method: "POST", body: fd }
            );
            const addedDepts = Array.isArray(res.departments_added) ? res.departments_added : [];
            const deptNote =
              addedDepts.length > 0 ? ` New department(s) added: ${addedDepts.join(", ")}.` : "";
            showToast(`Added ${res.added} student(s), skipped ${res.skipped}.${deptNote}`, "success");
            close();
            await loadStudents();
          } catch (err) {
            setAlert(errorEl, err.message, "error");
          } finally {
            buttonEl.disabled = false;
          }
        },
      },
    ],
  });
}

async function loadStudents() {
  const alertEl = document.getElementById("students-alert");
  setAlert(alertEl, "");
  if (!selectedCourseId) return;

  const search = document.getElementById("students-search").value.trim();
  const level = document.getElementById("students-level-filter").value;
  try {
    const data = await apiRequest(
      `/api/tutor/courses/${selectedCourseId}/students${buildQuery({ search, level, account_id: accountId })}`
    );
    renderStudents(data);
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

async function init() {
  const shell = await initTutorShell({
    active: "students",
    title: "Students",
    subtitle: "Enroll, search, filter, and manage students per course",
  });
  if (!shell) return;

  const alertEl = document.getElementById("students-alert");
  const selectEl = document.getElementById("students-course-select");

  try {
    const dash = await apiRequest(
      `/api/tutor/dashboard${buildQuery({ semester_id: activeSemesterId, account_id: accountId })}`
    );
    renderAdditionalRoleBanner(dash.working_as);
    activeSemesterId = dash.selected_semester_id || null;
    const courses = dash.courses || [];

    if (!courses.length) {
      selectEl.innerHTML = `<option value="">No courses available</option>`;
      document.getElementById("students-body").innerHTML =
        `<tr><td colspan="7" class="empty-state">Create a course on the Dashboard first.</td></tr>`;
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
      loadStudents();
    });

    let searchTimer = null;
    document.getElementById("students-search").addEventListener("input", () => {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(loadStudents, 220);
    });
    document.getElementById("students-level-filter").addEventListener("change", loadStudents);

    document.getElementById("toggle-registration-open").addEventListener("change", async (e) => {
      try {
        await apiRequest(
          `/api/tutor/courses/${selectedCourseId}/registration${buildQuery({ account_id: accountId })}`,
          { method: "PATCH", body: { registration_open: e.target.checked } }
        );
        showToast(e.target.checked ? "Registration opened." : "Registration closed.", "success");
      } catch (err) {
        e.target.checked = !e.target.checked;
        showToast(err.message, "error");
      }
    });

    document.getElementById("select-all-students").addEventListener("change", (e) => {
      const checked = e.target.checked;
      selectedIds.clear();
      document.querySelectorAll(".student-check").forEach((cb) => {
        cb.checked = checked;
        if (checked) selectedIds.add(Number(cb.getAttribute("data-student-id")));
      });
      updateSelectionUi();
    });

    document.getElementById("btn-download-students-template").addEventListener("click", async () => {
      try {
        await apiDownload("/api/tutor/students/template.xlsx", "students_template.xlsx");
        showToast("Template downloaded.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btn-upload-students").addEventListener("click", openUploadStudentsModal);

    document.getElementById("btn-delete-selected").addEventListener("click", async () => {
      const ids = Array.from(selectedIds);
      if (!ids.length) return;
      const ok = await confirmDialog({
        title: `Delete ${ids.length} selected student(s)?`,
        message: "This removes their enrollments from this course only.",
        confirmLabel: "Delete Selected",
        cancelLabel: "Cancel",
      });
      if (!ok) return;
      try {
        const res = await apiRequest(
          `/api/tutor/courses/${selectedCourseId}/students/bulk-delete${buildQuery({ account_id: accountId })}`,
          { method: "POST", body: { student_ids: ids } }
        );
        showToast(`Removed ${res.removed} student(s).`, "success");
        await loadStudents();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btn-delete-all").addEventListener("click", async () => {
      if (!selectedCourseId) return;
      const ok = await confirmDialog({
        title: "Delete all students in this course?",
        message: "This removes every student enrollment from the selected course. Student records remain in the system.",
        confirmLabel: "Delete All",
        cancelLabel: "Cancel",
      });
      if (!ok) return;
      try {
        const res = await apiRequest(
          `/api/tutor/courses/${selectedCourseId}/students${buildQuery({ account_id: accountId })}`,
          { method: "DELETE" }
        );
        showToast(`Removed ${res.removed} enrollment(s).`, "success");
        await loadStudents();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    await loadStudents();
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

init();
