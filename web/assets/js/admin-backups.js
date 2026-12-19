// Admin portal Backups page (Phase 8A): list, Backup now, Download, Restore, Delete.
// In-page dialogs only (no browser alert, confirm, or prompt).

import { apiDownload, apiRequest } from "./api.js";
import { initAdminShell } from "./shell.js";
import { confirmDialog, escapeHtml, formatDateTime, ICONS, setAlert, showToast } from "./ui.js";

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function kindBadge(kind) {
  const k = String(kind || "").toUpperCase();
  if (k === "AUTO") return `<span class="badge badge--active">Auto</span>`;
  if (k === "SAFETY") return `<span class="badge badge--suspended">Safety</span>`;
  return `<span class="badge badge--neutral">Manual</span>`;
}

async function init() {
  const shell = await initAdminShell({
    active: "backups",
    title: "Backups",
    subtitle: "Local database snapshots and restore controls",
  });
  if (!shell) return;

  const cloudIcon = document.getElementById("cloud-icon");
  if (cloudIcon) cloudIcon.innerHTML = ICONS.cloud;

  const alertEl = document.getElementById("backups-alert");
  const metaEl = document.getElementById("backups-meta");
  const bannerEl = document.getElementById("active-exam-banner");
  const tbody = document.getElementById("backups-tbody");
  const btnRefresh = document.getElementById("btn-refresh-backups");
  const btnBackupNow = document.getElementById("btn-backup-now");

  let activeExamInProgress = false;

  async function loadBackups() {
    setAlert(alertEl, "");
    try {
      const data = await apiRequest("/api/admin/backups");
      const items = Array.isArray(data?.backups) ? data.backups : [];
      activeExamInProgress = Boolean(data?.active_exam_in_progress);
      bannerEl.classList.toggle("hidden", !activeExamInProgress);

      if (metaEl) {
        const keep = data?.keep_count ?? 14;
        metaEl.textContent = `Keeping the last ${keep} snapshots in ${data?.backups_dir || "backups/"}.`;
      }

      if (items.length === 0) {
        tbody.innerHTML = `
          <tr>
            <td colspan="6" style="text-align: center; padding: 24px;">
              No backups yet. Click <strong>Backup now</strong> to create your first snapshot.
            </td>
          </tr>`;
        return;
      }

      tbody.innerHTML = items
        .map(
          (item, index) => `
          <tr>
            <td>${index + 1}</td>
            <td><code>${escapeHtml(item.name)}</code>${item.exists ? "" : ' <span class="badge badge--suspended">Missing</span>'}</td>
            <td>${kindBadge(item.kind)}</td>
            <td>${escapeHtml(formatDateTime(item.created_at))}</td>
            <td>${escapeHtml(formatBytes(item.size_bytes))}</td>
            <td style="text-align: right; white-space: nowrap;">
              <button
                type="button"
                class="btn btn--outline-primary btn--sm"
                data-action="download"
                data-id="${item.id}"
                data-name="${escapeHtml(item.name)}"
                ${item.exists ? "" : "disabled"}
              >Download</button>
              <button
                type="button"
                class="btn btn--navy btn--sm"
                data-action="restore"
                data-id="${item.id}"
                data-name="${escapeHtml(item.name)}"
                ${item.exists ? "" : "disabled"}
              >Restore</button>
              <button
                type="button"
                class="btn btn--danger btn--sm"
                data-action="delete"
                data-id="${item.id}"
                data-name="${escapeHtml(item.name)}"
              >Delete</button>
            </td>
          </tr>`
        )
        .join("");
    } catch (err) {
      setAlert(alertEl, err?.message || "Failed to load backups.", "error");
    }
  }

  btnRefresh.addEventListener("click", loadBackups);

  btnBackupNow.addEventListener("click", async () => {
    btnBackupNow.disabled = true;
    setAlert(alertEl, "");
    try {
      const res = await apiRequest("/api/admin/backups", { method: "POST" });
      showToast(res?.message || "Backup created.", "success");
      await loadBackups();
    } catch (err) {
      setAlert(alertEl, err?.message || "Backup failed.", "error");
    } finally {
      btnBackupNow.disabled = false;
    }
  });

  tbody.addEventListener("click", async (event) => {
    const btn = event.target.closest("button[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    const id = Number(btn.dataset.id);
    const name = btn.dataset.name || `backup #${id}`;

    if (action === "download") {
      try {
        await apiDownload(`/api/admin/backups/${id}/download`, name);
      } catch (err) {
        setAlert(alertEl, err?.message || "Download failed.", "error");
      }
      return;
    }

    if (action === "restore") {
      if (activeExamInProgress) {
        setAlert(
          alertEl,
          "Restore is blocked while a student is in an active exam session.",
          "error"
        );
        return;
      }
      const confirmed = await confirmDialog({
        title: "Restore Database Backup",
        message:
          `This will REPLACE the current live database with "${name}". ` +
          `A safety backup of the current database will be created first. Continue?`,
        confirmLabel: "Restore Backup",
        cancelLabel: "Cancel",
      });
      if (!confirmed) return;

      btn.disabled = true;
      try {
        const res = await apiRequest(`/api/admin/backups/${id}/restore`, { method: "POST" });
        showToast(res?.message || "Database restored.", "success");
        await loadBackups();
      } catch (err) {
        setAlert(alertEl, err?.message || "Restore failed.", "error");
      } finally {
        btn.disabled = false;
      }
      return;
    }

    if (action === "delete") {
      const confirmed = await confirmDialog({
        title: "Delete Backup",
        message: `Delete "${name}" permanently? This cannot be undone.`,
        confirmLabel: "Delete",
        cancelLabel: "Cancel",
      });
      if (!confirmed) return;

      btn.disabled = true;
      try {
        const res = await apiRequest(`/api/admin/backups/${id}`, { method: "DELETE" });
        showToast(res?.message || "Backup deleted.", "success");
        await loadBackups();
      } catch (err) {
        setAlert(alertEl, err?.message || "Delete failed.", "error");
      } finally {
        btn.disabled = false;
      }
    }
  });

  await loadBackups();
}

init();
