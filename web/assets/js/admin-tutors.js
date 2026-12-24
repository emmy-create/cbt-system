// Tutors management page controller: list/search/filter, create, view, edit,
// reset password, unlock, archive, restore, transfer/reassign, and delete (transfer-first).

import { apiRequest, buildQuery } from "./api.js";
import { initAdminShell, refreshSidebarCounts } from "./shell.js";
import {
  confirmDialog,
  escapeHtml,
  formatDate,
  ICONS,
  openModal,
  renderPagination,
  setAlert,
  showToast,
  statusBadge,
} from "./ui.js";

const PAGE_SIZE = 20;
let currentPage = 1;
let currentSearch = "";
let currentStatus = "";
let lastItems = [];

function alertBox() {
  return document.getElementById("tutors-alert");
}

function renderRows(data) {
  lastItems = data.items || [];
  document.getElementById("tutors-count").textContent = `(${data.total ?? 0})`;
  const body = document.getElementById("tutors-body");

  if (lastItems.length === 0) {
    body.innerHTML = `<tr><td colspan="8" class="empty-state"><strong>No tutors found</strong>Try changing your search or filter, or click "+ New Tutor".</td></tr>`;
  } else {
    body.innerHTML = lastItems
      .map((t, index) => {
        const rowNum = (data.page - 1) * data.page_size + index + 1;
        const badges = [statusBadge(t.status)];
        if (t.locked) badges.push(`<span class="badge badge--danger">Locked</span>`);
        if (t.transferred_to) {
          badges.push(
            `<span class="badge badge--info" title="Held by ${escapeHtml(t.transferred_to.holder_name)}">Transferred</span>`
          );
        }

        const archiveOrRestore =
          t.status === "SUSPENDED"
            ? `<button type="button" class="btn btn--warning-outline btn--sm" data-action="archive" data-id="${t.id}">Archive</button>`
            : t.status === "ARCHIVED"
              ? `<button type="button" class="btn btn--success-outline btn--sm" data-action="restore" data-id="${t.id}">Restore</button>`
              : "";

        const transferLabel = t.transferred_to ? "Re-assign" : "Transfer";
        const unlockBtn = t.locked
          ? `<button type="button" class="btn btn--success-outline btn--sm" data-action="unlock" data-id="${t.id}">Unlock</button>`
          : "";

        return `
          <tr>
            <td class="text-muted">${rowNum}</td>
            <td>
              <div class="cell-strong">${escapeHtml(t.full_name)}</div>
              ${t.course_count > 0 ? `<div class="cell-sub">${t.course_count} course(s)</div>` : ""}
            </td>
            <td>${escapeHtml(t.email)}</td>
            <td>${escapeHtml(t.department || "—")}</td>
            <td>${escapeHtml(t.phone || "—")}</td>
            <td><div style="display:flex;flex-wrap:wrap;gap:4px;">${badges.join("")}</div></td>
            <td class="text-muted">${escapeHtml(formatDate(t.created_at))}</td>
            <td>
              <div class="cell-actions">
                <button type="button" class="btn btn--outline btn--sm" data-action="view" data-id="${t.id}">View</button>
                <button type="button" class="btn btn--outline btn--sm" data-action="edit" data-id="${t.id}">Edit</button>
                <button type="button" class="btn btn--outline btn--sm" data-action="reset-pw" data-id="${t.id}">Reset Password</button>
                <button type="button" class="btn btn--soft btn--sm" data-action="transfer" data-id="${t.id}">${transferLabel}</button>
                ${unlockBtn}
                ${archiveOrRestore}
                <button type="button" class="btn btn--danger-outline btn--sm" data-action="delete" data-id="${t.id}">Delete</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  renderPagination(document.getElementById("tutors-pagination"), {
    page: data.page || 1,
    pages: data.pages || 1,
    total: data.total || 0,
    pageSize: data.page_size || PAGE_SIZE,
    onPage: (nextPage) => {
      currentPage = nextPage;
      loadTutors();
    },
  });

  body.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tutor = lastItems.find((x) => x.id === Number(btn.dataset.id));
      if (!tutor) return;
      const action = btn.dataset.action;
      if (action === "view") openViewModal(tutor.id);
      else if (action === "edit") openEditModal(tutor);
      else if (action === "reset-pw") openResetPasswordModal(tutor);
      else if (action === "transfer") openTransferModal(tutor);
      else if (action === "archive") handleArchive(tutor);
      else if (action === "restore") handleRestore(tutor);
      else if (action === "unlock") handleUnlock(tutor);
      else if (action === "delete") openDeleteModal(tutor);
    });
  });
}

async function loadTutors({ notify = false } = {}) {
  setAlert(alertBox(), "");
  const qs = buildQuery({
    q: currentSearch,
    status: currentStatus,
    page: currentPage,
    page_size: PAGE_SIZE,
  });
  try {
    const data = await apiRequest(`/api/admin/tutors${qs}`);
    renderRows(data);
    await refreshSidebarCounts();
    if (notify) showToast("Tutor list refreshed.", "success");
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
  }
}

async function fetchDepartmentOptions(selected = "") {
  let items = [];
  try {
    const res = await apiRequest("/api/departments");
    items = res.items || [];
  } catch (_err) {
    items = [];
  }
  const normalizedSelected = String(selected || "").trim().toLowerCase();
  const hasSelected =
    selected && items.some((d) => String(d.name).trim().toLowerCase() === normalizedSelected);
  const opts = [`<option value="">Select department (e.g. Computer Science)</option>`];
  if (selected && !hasSelected) {
    opts.push(`<option value="${escapeHtml(selected)}" selected>${escapeHtml(selected)}</option>`);
  }
  for (const d of items) {
    const isSel = selected && String(d.name).trim().toLowerCase() === normalizedSelected;
    opts.push(`<option value="${escapeHtml(d.name)}" ${isSel ? "selected" : ""}>${escapeHtml(d.name)}</option>`);
  }
  return opts.join("");
}

async function openCreateModal() {
  const deptOptions = await fetchDepartmentOptions("");
  openModal({
    title: "Create Tutor Account",
    subtitle: "New tutor will be able to create courses and manage exams",
    bodyHtml: `
      <div class="form-grid">
        <div class="field">
          <label class="field__label" for="new-full-name">Full Name <span class="field__req">*</span></label>
          <input class="input" type="text" id="new-full-name" placeholder="Full name" required>
        </div>
        <div class="field">
          <label class="field__label" for="new-email">Email Address <span class="field__req">*</span></label>
          <input class="input" type="text" id="new-email" placeholder="example@nh.com" autocomplete="off" required>
        </div>
        <div class="field form-grid__full">
          <label class="field__label" for="new-password">Password <span class="field__req">*</span></label>
          <input class="input" type="password" id="new-password" placeholder="Minimum 9 characters" autocomplete="new-password" required>
        </div>
        <div class="field">
          <label class="field__label" for="new-department">Department</label>
          <select class="select" id="new-department" data-placeholder="e.g. Computer Science">${deptOptions}</select>
        </div>
        <div class="field">
          <label class="field__label" for="new-phone">Phone Number</label>
          <input class="input" type="text" id="new-phone" placeholder="e.g. 000-0000-0000">
        </div>
      </div>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Create Account",
        className: "btn--primary",
        onClick: async (modal, btn) => {
          modal.clearError();
          const full_name = modal.bodyEl.querySelector("#new-full-name").value.trim();
          const email = modal.bodyEl.querySelector("#new-email").value.trim();
          const password = modal.bodyEl.querySelector("#new-password").value;
          const department = modal.bodyEl.querySelector("#new-department").value.trim();
          const phone = modal.bodyEl.querySelector("#new-phone").value.trim();

          if (!full_name || !email || !password) {
            modal.setError("Full name, login email, and password are required.");
            return;
          }
          btn.disabled = true;
          try {
            await apiRequest("/api/admin/tutors", {
              method: "POST",
              body: { full_name, email, password, department: department || null, phone: phone || null },
            });
            showToast(`Tutor "${full_name}" created.`, "success");
            modal.close();
            await loadTutors();
          } catch (err) {
            modal.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

async function openViewModal(tutorId) {
  let detail;
  try {
    detail = await apiRequest(`/api/admin/tutors/${tutorId}`);
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
    return;
  }

  const semestersHtml =
    detail.semesters && detail.semesters.length > 0
      ? detail.semesters
          .map(
            (s) =>
              `<span class="badge badge--info">${escapeHtml(s.session)} · ${escapeHtml(s.semester)}</span>`
          )
          .join(" ")
      : `<span class="text-muted">Not assigned to any semester yet.</span>`;

  const transferHtml = detail.transferred_to
    ? `<div class="preview-box preview-box--warning">
         <strong>Additional Role Active:</strong> This account is currently open to
         <strong>${escapeHtml(detail.transferred_to.holder_name)}</strong>.
       </div>`
    : "";

  const holdingHtml =
    detail.holding && detail.holding.length > 0
      ? `<div class="preview-box"><strong>Holds Additional Role account(s):</strong> ${detail.holding.length} transferred account(s).</div>`
      : "";

  openModal({
    title: detail.full_name,
    subtitle: detail.email,
    bodyHtml: `
      <div class="detail-grid">
        <div class="detail-item">
          <div class="detail-item__label">Status</div>
          <div class="detail-item__value">${statusBadge(detail.status)} ${detail.locked ? '<span class="badge badge--danger">Locked</span>' : ""}</div>
        </div>
        <div class="detail-item">
          <div class="detail-item__label">Courses Owned</div>
          <div class="detail-item__value">${escapeHtml(detail.course_count)}</div>
        </div>
        <div class="detail-item">
          <div class="detail-item__label">Department</div>
          <div class="detail-item__value">${escapeHtml(detail.department || "—")}</div>
        </div>
        <div class="detail-item">
          <div class="detail-item__label">Phone</div>
          <div class="detail-item__value">${escapeHtml(detail.phone || "—")}</div>
        </div>
        <div class="detail-item">
          <div class="detail-item__label">Joined</div>
          <div class="detail-item__value">${escapeHtml(formatDate(detail.created_at))}</div>
        </div>
        <div class="detail-item">
          <div class="detail-item__label">Failed Attempts</div>
          <div class="detail-item__value">${escapeHtml(detail.failed_attempts)}</div>
        </div>
      </div>
      <div class="field">
        <div class="field__label">Assigned Sessions &amp; Semesters</div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;">${semestersHtml}</div>
      </div>
      ${transferHtml}
      ${holdingHtml}
    `,
    buttons: [{ label: "Close", className: "btn--primary" }],
  });
}

async function openEditModal(tutor) {
  const isArchived = tutor.status === "ARCHIVED";
  const deptOptions = await fetchDepartmentOptions(tutor.department || "");
  openModal({
    title: "Edit Tutor",
    subtitle: `Editing: ${tutor.email}`,
    bodyHtml: `
      <div class="form-grid">
        <div class="field form-grid__full">
          <label class="field__label" for="edit-full-name">Full Name</label>
          <input class="input" type="text" id="edit-full-name" value="${escapeHtml(tutor.full_name)}" placeholder="Full name">
        </div>
        <div class="field form-grid__full">
          <label class="field__label" for="edit-email">Login Email</label>
          <input class="input" type="text" id="edit-email" value="${escapeHtml(tutor.email)}" placeholder="example@nh.com">
        </div>
        <div class="field">
          <label class="field__label" for="edit-department">Department</label>
          <select class="select" id="edit-department" data-placeholder="e.g. Computer Science">${deptOptions}</select>
        </div>
        <div class="field">
          <label class="field__label" for="edit-phone">Phone Number</label>
          <input class="input" type="text" id="edit-phone" value="${escapeHtml(tutor.phone || "")}" placeholder="e.g. 000-0000-0000">
        </div>
        <div class="field form-grid__full">
          <label class="field__label" for="edit-status">Account Status</label>
          ${
            isArchived
              ? `<div class="alert alert--warning" style="margin:0;">This account is archived. Restore it before changing status.</div>`
              : `<select class="select" id="edit-status">
                   <option value="ACTIVE" ${tutor.status === "ACTIVE" ? "selected" : ""}>Active</option>
                   <option value="SUSPENDED" ${tutor.status === "SUSPENDED" ? "selected" : ""}>Inactive (Suspended)</option>
                 </select>`
          }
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
          const payload = {
            full_name: modal.bodyEl.querySelector("#edit-full-name").value.trim(),
            email: modal.bodyEl.querySelector("#edit-email").value.trim(),
            department: modal.bodyEl.querySelector("#edit-department").value.trim(),
            phone: modal.bodyEl.querySelector("#edit-phone").value.trim(),
          };
          const statusEl = modal.bodyEl.querySelector("#edit-status");
          if (statusEl) payload.status = statusEl.value;

          btn.disabled = true;
          try {
            await apiRequest(`/api/admin/tutors/${tutor.id}`, {
              method: "PATCH",
              body: payload,
            });
            showToast("Tutor account updated.", "success");
            modal.close();
            await loadTutors();
          } catch (err) {
            modal.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

function openResetPasswordModal(tutor) {
  const modal = openModal({
    title: "Reset Tutor Password",
    subtitle: `${tutor.full_name} (${tutor.email})`,
    size: "sm",
    bodyHtml: `
      <div class="field">
        <label class="field__label" for="reset-mode">Password Method</label>
        <select class="select" id="reset-mode">
          <option value="manual">Set a custom password</option>
          <option value="generate">Generate a random password</option>
        </select>
      </div>
      <div class="field" id="reset-manual-wrap">
        <label class="field__label" for="reset-password-input">New Password</label>
        <input class="input" type="password" id="reset-password-input" placeholder="Minimum 9 characters" autocomplete="new-password">
      </div>
      <div id="reset-result-slot"></div>
      <p class="field__hint mt-2">The tutor will see an optional prompt to change this password on next login.</p>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Reset Password",
        className: "btn--primary",
        onClick: async (api, btn) => {
          api.clearError();
          const mode = api.bodyEl.querySelector("#reset-mode").value;
          const body =
            mode === "generate"
              ? { generate: true }
              : { new_password: api.bodyEl.querySelector("#reset-password-input").value };
          btn.disabled = true;
          try {
            const res = await apiRequest(`/api/admin/tutors/${tutor.id}/reset-password`, {
              method: "POST",
              body,
            });
            showToast("Password reset successfully.", "success");
            if (res.generated_password) {
              api.bodyEl.querySelector("#reset-result-slot").innerHTML = `
                <div class="preview-box">
                  <div class="field__label mb-3">Generated Password (copy now):</div>
                  <div class="password-reveal">${escapeHtml(res.generated_password)}</div>
                </div>
              `;
              api.footerEl.innerHTML = "";
              const closeBtn = document.createElement("button");
              closeBtn.type = "button";
              closeBtn.className = "btn btn--primary";
              closeBtn.textContent = "Done";
              closeBtn.addEventListener("click", () => api.close());
              api.footerEl.appendChild(closeBtn);
            } else {
              api.close();
            }
            await loadTutors();
          } catch (err) {
            api.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });

  const modeSel = modal.bodyEl.querySelector("#reset-mode");
  const manualWrap = modal.bodyEl.querySelector("#reset-manual-wrap");
  modeSel.addEventListener("change", () => {
    manualWrap.classList.toggle("hidden", modeSel.value === "generate");
  });
}

async function openTransferModal(tutor) {
  const isReassign = Boolean(tutor.transferred_to);
  let activeData;
  try {
    activeData = await apiRequest("/api/admin/tutors?status=ACTIVE&page=1&page_size=200");
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
    return;
  }

  const excludedIds = new Set([tutor.id]);
  if (isReassign && tutor.transferred_to.holder_id) {
    excludedIds.add(tutor.transferred_to.holder_id);
  }
  const candidates = (activeData.items || []).filter((t) => !excludedIds.has(t.id));

  if (candidates.length === 0) {
    openModal({
      title: isReassign ? "Re-assign Account" : "Transfer Tutor Account",
      subtitle: `${tutor.full_name} (${tutor.email})`,
      size: "sm",
      bodyHtml: `<p class="text-secondary" style="margin:0;">There are no other ACTIVE tutors available to receive this account.</p>`,
      buttons: [{ label: "Close", className: "btn--primary" }],
    });
    return;
  }

  const optionsHtml = candidates
    .map((c) => `<option value="${c.id}">${escapeHtml(c.full_name)} (${escapeHtml(c.email)})</option>`)
    .join("");

  const modal = openModal({
    title: isReassign ? "Re-assign Transferred Account" : "Transfer Tutor Account",
    subtitle: `${tutor.full_name} (${tutor.email})`,
    bodyHtml: `
      ${
        isReassign
          ? `<div class="alert alert--info">Currently held as an Additional Role by <strong>${escapeHtml(tutor.transferred_to.holder_name)}</strong>. Re-assigning ends their access.</div>`
          : ""
      }
      <div class="field">
        <label class="field__label" for="transfer-target">Receiving Tutor</label>
        <select class="select" id="transfer-target">${optionsHtml}</select>
      </div>
      <div id="transfer-preview-slot">
        <div class="text-muted" style="font-size:0.86rem;">Checking transfer mode...</div>
      </div>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: isReassign ? "Confirm Re-assign" : "Confirm Transfer",
        className: "btn--primary",
        onClick: async (api, btn) => {
          api.clearError();
          const toTutorId = Number(api.bodyEl.querySelector("#transfer-target").value);
          btn.disabled = true;
          try {
            if (isReassign) {
              await apiRequest(`/api/admin/transfers/${tutor.transferred_to.transfer_id}/reassign`, {
                method: "POST",
                body: { to_tutor_id: toTutorId },
              });
              showToast("Account re-assigned successfully.", "success");
            } else {
              await apiRequest(`/api/admin/tutors/${tutor.id}/transfer`, {
                method: "POST",
                body: { to_tutor_id: toTutorId },
              });
              showToast("Account transferred successfully.", "success");
            }
            api.close();
            await loadTutors();
          } catch (err) {
            api.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });

  const selectEl = modal.bodyEl.querySelector("#transfer-target");
  const previewSlot = modal.bodyEl.querySelector("#transfer-preview-slot");

  async function refreshPreview() {
    previewSlot.innerHTML = `<div class="text-muted" style="font-size:0.86rem;">Checking transfer mode...</div>`;
    try {
      const p = await apiRequest(
        `/api/admin/tutors/${tutor.id}/transfer-preview?to=${encodeURIComponent(selectEl.value)}`
      );
      const isAdditional = p.mode === "ADDITIONAL_ROLE";
      const modeTitle = isAdditional
        ? "Mode: Additional Role Box"
        : "Mode: Records Become New Tutor's Own Account";
      previewSlot.innerHTML = `
        <div class="preview-box ${isAdditional ? "" : "preview-box--warning"}">
          <div style="font-weight:700;color:var(--color-navy);margin-bottom:4px;">${escapeHtml(modeTitle)}</div>
          <div style="font-size:0.88rem;color:var(--text-secondary);">${escapeHtml(p.explanation)}</div>
          <div style="font-size:0.8rem;color:var(--text-muted);margin-top:8px;">
            Content: <strong>${p.content.courses}</strong> course(s),
            <strong>${p.content.students}</strong> student(s),
            <strong>${p.content.exams}</strong> exam(s),
            <strong>${p.content.questions}</strong> question(s).
          </div>
          <div style="font-size:0.8rem;color:var(--status-danger-text);margin-top:6px;">
            The previous holder's login (${escapeHtml(p.source.email)}) will be closed (archived).
          </div>
        </div>
      `;
    } catch (err) {
      previewSlot.innerHTML = `<div class="alert alert--error" style="margin:0;">${escapeHtml(err.message)}</div>`;
    }
  }

  selectEl.addEventListener("change", refreshPreview);
  await refreshPreview();
}

async function handleArchive(tutor) {
  const ok = await confirmDialog({
    title: "Archive tutor?",
    message: `Archive ${tutor.full_name} (${tutor.email})? Their data is kept and the account can be restored later.`,
    confirmLabel: "Archive",
    cancelLabel: "Cancel",
    confirmClass: "btn--warning-outline",
  });
  if (!ok) return;
  try {
    await apiRequest(`/api/admin/tutors/${tutor.id}/archive`, { method: "POST" });
    showToast("Tutor archived.", "success");
    await loadTutors();
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
  }
}

async function handleRestore(tutor) {
  const ok = await confirmDialog({
    title: "Restore tutor?",
    message: `Restore ${tutor.full_name} (${tutor.email}) to Active status?`,
    confirmLabel: "Restore",
    cancelLabel: "Cancel",
    confirmClass: "btn--primary",
  });
  if (!ok) return;
  try {
    const res = await apiRequest(`/api/admin/tutors/${tutor.id}/restore`, { method: "POST" });
    showToast("Tutor restored to Active.", "success");
    if (res.warning) {
      setAlert(alertBox(), res.warning, "warning");
    }
    await loadTutors();
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
  }
}

async function handleUnlock(tutor) {
  try {
    await apiRequest(`/api/admin/users/${tutor.id}/unlock`, { method: "POST" });
    showToast(`Unlocked ${tutor.full_name}.`, "success");
    await loadTutors();
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
  }
}

function openDeleteModal(tutor) {
  const hasCourses = (tutor.course_count || 0) > 0;

  if (!hasCourses) {
    openModal({
      title: "Delete Tutor Account?",
      subtitle: `${tutor.full_name} (${tutor.email})`,
      size: "sm",
      bodyHtml: `<p style="margin:0;color:var(--text-secondary);">This tutor has no courses. Deleting permanently removes the account.</p>`,
      buttons: [
        { label: "Cancel", className: "btn--outline" },
        {
          label: "Delete Tutor",
          className: "btn--danger",
          onClick: async (api, btn) => {
            api.clearError();
            btn.disabled = true;
            try {
              await apiRequest(`/api/admin/tutors/${tutor.id}`, { method: "DELETE" });
              showToast("Tutor deleted.", "success");
              api.close();
              await loadTutors();
            } catch (err) {
              api.setError(err.message);
              btn.disabled = false;
            }
          },
        },
      ],
    });
    return;
  }

  const delModal = openModal({
    title: "Transfer Before Deleting",
    subtitle: `${tutor.full_name} owns ${tutor.course_count} course(s)`,
    bodyHtml: `
      <div class="alert alert--warning">
        This tutor has courses and records. Transferring the account to another tutor first keeps all courses, students, exams, and results intact.
      </div>
      <div style="margin-bottom:var(--space-4);">
        <button type="button" class="btn btn--primary" id="btn-delete-transfer-first">
          Transfer Account First
        </button>
      </div>
      <hr style="border:0;border-top:1px solid var(--border-subtle);margin:var(--space-4) 0;">
      <div class="field">
        <label class="field__label" for="delete-confirm-email">
          Or type <strong>${escapeHtml(tutor.email)}</strong> to permanently delete the tutor and ALL their content:
        </label>
        <input class="input" type="text" id="delete-confirm-email" placeholder="${escapeHtml(tutor.email)}" autocomplete="off">
      </div>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline" },
      {
        label: "Delete With All Content",
        className: "btn--danger",
        onClick: async (api, btn) => {
          api.clearError();
          const confirmEmail = api.bodyEl.querySelector("#delete-confirm-email").value.trim();
          btn.disabled = true;
          try {
            const qs = buildQuery({ delete_content: "true", confirm: confirmEmail });
            await apiRequest(`/api/admin/tutors/${tutor.id}${qs}`, { method: "DELETE" });
            showToast("Tutor and content deleted.", "success");
            api.close();
            await loadTutors();
          } catch (err) {
            api.setError(err.message);
            btn.disabled = false;
          }
        },
      },
    ],
  });
  delModal.bodyEl.querySelector("#btn-delete-transfer-first").addEventListener("click", () => {
    delModal.close();
    openTransferModal(tutor);
  });
}

async function init() {
  const ctx = await initAdminShell({
    active: "tutors",
    title: "Tutor Accounts",
    subtitle: "Manage tutor credentials, assignments, and access",
  });
  if (!ctx) return;

  document.getElementById("btn-refresh-tutors").innerHTML = `${ICONS.refresh}<span>Refresh</span>`;
  document.getElementById("btn-open-sessions").innerHTML = `${ICONS.calendar}<span>Sessions/Semesters</span>`;
  document.getElementById("btn-new-tutor").innerHTML = `${ICONS.plus}<span>New Tutor</span>`;

  document.getElementById("btn-refresh-tutors").addEventListener("click", () => loadTutors({ notify: true }));
  document.getElementById("btn-new-tutor").addEventListener("click", openCreateModal);

  let searchTimer = null;
  document.getElementById("tutor-search").addEventListener("input", (e) => {
    currentSearch = e.target.value;
    currentPage = 1;
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => loadTutors(), 240);
  });

  document.getElementById("tutor-status-filter").addEventListener("change", (e) => {
    currentStatus = e.target.value;
    currentPage = 1;
    loadTutors();
  });

  await loadTutors();
}

init();
