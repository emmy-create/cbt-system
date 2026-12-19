// Audit Log page controller: filterable, paginated table of all staff write actions.

import { apiRequest, buildQuery } from "./api.js";
import { initAdminShell } from "./shell.js";
import { escapeHtml, formatDateTime, ICONS, renderPagination, setAlert, showToast } from "./ui.js";

const PAGE_SIZE = 30;
let currentPage = 1;

function alertBox() {
  return document.getElementById("audit-alert");
}

function actionBadge(action) {
  const text = String(action || "");
  let cls = "badge--neutral";
  if (text.includes("FAILURE") || text.includes("LOCKED") || text.includes("DELETED")) {
    cls = "badge--danger";
  } else if (text.includes("CREATED") || text.includes("SUCCESS") || text.includes("RESTORED") || text.includes("UNLOCKED")) {
    cls = "badge--active";
  } else if (text.includes("ARCHIVED") || text.includes("RESET")) {
    cls = "badge--suspended";
  } else if (text.includes("TRANSFERRED") || text.includes("REASSIGNED") || text.includes("ASSIGNED") || text.includes("EDITED") || text.includes("UPDATED") || text.includes("CORRECTED")) {
    cls = "badge--info";
  }
  return `<span class="badge ${cls}">${escapeHtml(text || "—")}</span>`;
}

function readFilters() {
  return {
    user: document.getElementById("audit-user").value.trim(),
    action: document.getElementById("audit-action").value,
    date_from: document.getElementById("audit-from").value,
    date_to: document.getElementById("audit-to").value,
  };
}

function renderAudit(data) {
  document.getElementById("audit-count").textContent = `(${data.total ?? 0})`;
  const body = document.getElementById("audit-body");
  const items = data.items || [];

  if (items.length === 0) {
    body.innerHTML = `<tr><td colspan="6" class="empty-state"><strong>No audit entries found</strong>Try clearing or adjusting your filters.</td></tr>`;
  } else {
    body.innerHTML = items
      .map((entry) => {
        const who = entry.user_name
          ? `<div class="cell-strong">${escapeHtml(entry.user_name)}</div><div class="cell-sub">${escapeHtml(entry.user_email || "")}</div>`
          : `<span class="text-muted">${escapeHtml(entry.user_email || "System / Unknown")}</span>`;
        return `
          <tr>
            <td>${who}</td>
            <td>${actionBadge(entry.action)}</td>
            <td class="text-mono">${escapeHtml(entry.target || "—")}</td>
            <td>${escapeHtml(entry.detail || "—")}</td>
            <td class="text-muted" style="white-space:nowrap;">${escapeHtml(formatDateTime(entry.at))}</td>
            <td class="text-mono text-muted">${escapeHtml(entry.ip || "—")}</td>
          </tr>
        `;
      })
      .join("");
  }

  renderPagination(document.getElementById("audit-pagination"), {
    page: data.page || 1,
    pages: data.pages || 1,
    total: data.total || 0,
    pageSize: data.page_size || PAGE_SIZE,
    onPage: (nextPage) => {
      currentPage = nextPage;
      loadAudit();
    },
  });
}

async function loadAudit({ notify = false } = {}) {
  setAlert(alertBox(), "");
  const qs = buildQuery({
    ...readFilters(),
    page: currentPage,
    page_size: PAGE_SIZE,
  });
  try {
    const data = await apiRequest(`/api/admin/audit${qs}`);
    renderAudit(data);
    if (notify) showToast("Audit log refreshed.", "success");
  } catch (err) {
    setAlert(alertBox(), err.message, "error");
  }
}

async function init() {
  const ctx = await initAdminShell({
    active: "audit",
    title: "Audit Log",
    subtitle: "Review who performed each action, target, details, and timestamp",
  });
  if (!ctx) return;

  const refreshBtn = document.getElementById("btn-refresh-audit");
  refreshBtn.innerHTML = `${ICONS.refresh}<span>Refresh</span>`;
  refreshBtn.addEventListener("click", () => loadAudit({ notify: true }));

  document.getElementById("audit-filter-form").addEventListener("submit", (e) => {
    e.preventDefault();
    currentPage = 1;
    loadAudit();
  });

  document.getElementById("btn-clear-audit").addEventListener("click", () => {
    document.getElementById("audit-user").value = "";
    document.getElementById("audit-action").value = "";
    document.getElementById("audit-from").value = "";
    document.getElementById("audit-to").value = "";
    currentPage = 1;
    loadAudit();
  });

  await loadAudit();
}

init();
