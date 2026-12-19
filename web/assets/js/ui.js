// Shared UI helpers: inline SVG icons, escaping, dates, toasts, modals, confirm dialogs, pagination.
// Never uses browser alert(), confirm(), or prompt().

export const ICONS = {
  dashboard: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>`,
  calendar: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>`,
  users: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>`,
  book: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>`,
  graduation: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 10 12 5 2 10l10 5 10-5z"/><path d="M6 12v5c3 3 9 3 12 0v-5"/></svg>`,
  checkCircle: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="m9 12 2 2 4-4"/></svg>`,
  clock: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 15"/></svg>`,
  idCard: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="20" height="14" rx="2"/><line x1="2" y1="10" x2="22" y2="10"/><line x1="7" y1="15" x2="11" y2="15"/></svg>`,
  clipboard: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><rect x="8" y="2" width="8" height="4" rx="1"/><line x1="8" y1="12" x2="16" y2="12"/><line x1="8" y1="16" x2="13" y2="16"/></svg>`,
  database: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/><path d="M3 12c0 1.66 4 3 9 3s9-1.34 9-3"/></svg>`,
  settings: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 0 1 0 4h-.09c-.66 0-1.25.4-1.51 1z"/></svg>`,
  logout: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></svg>`,
  refresh: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>`,
  plus: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>`,
  chevronRight: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>`,
  menu: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></svg>`,
  arrowRight: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="5" y1="12" x2="19" y2="12"/><polyline points="12 5 19 12 12 19"/></svg>`,
  cloud: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z"/></svg>`,
  lock: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>`,
  palette: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="13.5" cy="6.5" r="0.5"/><circle cx="17.5" cy="10.5" r="0.5"/><circle cx="8.5" cy="7.5" r="0.5"/><circle cx="6.5" cy="12.5" r="0.5"/><path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.926 0 1.648-.746 1.648-1.688 0-.437-.18-.835-.437-1.125-.29-.289-.438-.652-.438-1.125a1.64 1.64 0 0 1 1.668-1.668h1.996c3.051 0 5.555-2.503 5.555-5.554C21.965 6.012 17.461 2 12 2z"/></svg>`,
};

export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function formatDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export function formatDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function statusBadge(status) {
  const s = String(status || "").toUpperCase();
  if (s === "ACTIVE") return `<span class="badge badge--active">Active</span>`;
  if (s === "SUSPENDED") return `<span class="badge badge--suspended">Suspended</span>`;
  if (s === "ARCHIVED") return `<span class="badge badge--archived">Archived</span>`;
  return `<span class="badge badge--neutral">${escapeHtml(s || "—")}</span>`;
}

function getToastContainer() {
  let el = document.getElementById("toast-container");
  if (!el) {
    el = document.createElement("div");
    el.id = "toast-container";
    el.className = "toast-container";
    el.setAttribute("aria-live", "polite");
    document.body.appendChild(el);
  }
  return el;
}

export function showToast(message, type = "info", durationMs = 3800) {
  const container = getToastContainer();
  const toast = document.createElement("div");
  toast.className = `toast toast--${type}`;
  toast.textContent = message;
  container.appendChild(toast);
  window.setTimeout(() => {
    toast.remove();
  }, durationMs);
}

export function setAlert(el, message, type = "error") {
  if (!el) return;
  if (!message) {
    el.className = "alert hidden";
    el.textContent = "";
    return;
  }
  el.className = `alert alert--${type}`;
  el.textContent = message;
}

/**
 * Open an accessible in-page modal dialog.
 * Returns { close, bodyEl, errorEl, footerEl, modalEl }.
 */
export function openModal({
  title,
  subtitle = "",
  bodyHtml = "",
  size = "",
  buttons = [],
  closeOnBackdrop = true,
}) {
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.setAttribute("role", "dialog");
  backdrop.setAttribute("aria-modal", "true");

  const sizeClass = size === "sm" ? "modal--sm" : size === "lg" ? "modal--lg" : "";
  backdrop.innerHTML = `
    <div class="modal ${sizeClass}">
      <div class="modal__header">
        <div>
          <h3 class="modal__title">${escapeHtml(title)}</h3>
          ${subtitle ? `<p class="modal__subtitle">${escapeHtml(subtitle)}</p>` : ""}
        </div>
        <button type="button" class="modal__close" aria-label="Close">&times;</button>
      </div>
      <div class="modal__body">
        <div class="alert hidden" data-modal-error role="alert"></div>
        <div data-modal-body>${bodyHtml}</div>
      </div>
      <div class="modal__footer" data-modal-footer></div>
    </div>
  `;

  const modalEl = backdrop.querySelector(".modal");
  const bodyEl = backdrop.querySelector("[data-modal-body]");
  const errorEl = backdrop.querySelector("[data-modal-error]");
  const footerEl = backdrop.querySelector("[data-modal-footer]");
  const closeBtn = backdrop.querySelector(".modal__close");

  let closed = false;
  function onKeyDown(e) {
    if (e.key === "Escape") {
      close();
    }
  }
  function close() {
    if (closed) return;
    closed = true;
    document.removeEventListener("keydown", onKeyDown);
    backdrop.remove();
  }

  closeBtn.addEventListener("click", close);
  if (closeOnBackdrop) {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) close();
    });
  }
  document.addEventListener("keydown", onKeyDown);

  const api = {
    close,
    modalEl,
    bodyEl,
    errorEl,
    footerEl,
    setError: (msg) => setAlert(errorEl, msg, "error"),
    clearError: () => setAlert(errorEl, ""),
  };

  if (buttons.length === 0) {
    footerEl.classList.add("hidden");
  } else {
    buttons.forEach((btnCfg) => {
      const btn = document.createElement("button");
      btn.type = btnCfg.type || "button";
      btn.className = `btn ${btnCfg.className || "btn--outline"}`;
      btn.textContent = btnCfg.label;
      if (btnCfg.disabled) btn.disabled = true;
      btn.addEventListener("click", async () => {
        if (typeof btnCfg.onClick === "function") {
          await btnCfg.onClick(api, btn);
        } else if (btnCfg.closes !== false) {
          close();
        }
      });
      footerEl.appendChild(btn);
    });
  }

  document.body.appendChild(backdrop);
  const firstInput = bodyEl.querySelector("input, select, textarea");
  if (firstInput) {
    window.setTimeout(() => firstInput.focus(), 20);
  }
  return api;
}

export function confirmDialog({
  title,
  message,
  confirmLabel = "OK",
  cancelLabel = "Cancel",
  confirmClass = "btn--primary",
}) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (val, modalApi) => {
      if (settled) return;
      settled = true;
      if (modalApi) modalApi.close();
      resolve(val);
    };
    const modal = openModal({
      title,
      size: "sm",
      bodyHtml: `<p style="margin:0;color:var(--text-secondary);font-size:0.93rem;">${escapeHtml(message)}</p>`,
      closeOnBackdrop: false,
      buttons: [
        {
          label: cancelLabel,
          className: "btn--outline",
          onClick: (api) => finish(false, api),
        },
        {
          label: confirmLabel,
          className: confirmClass,
          onClick: (api) => finish(true, api),
        },
      ],
    });
    modal.modalEl.querySelector(".modal__close").addEventListener("click", () => finish(false));
  });
}

export function renderPagination(container, { page, pages, total, pageSize, onPage }) {
  if (!container) return;
  const safeTotal = Number(total || 0);
  const safePages = Math.max(Number(pages || 0), 1);
  const start = safeTotal === 0 ? 0 : (page - 1) * pageSize + 1;
  const end = Math.min(page * pageSize, safeTotal);

  container.innerHTML = `
    <div>Showing <strong>${start}–${end}</strong> of <strong>${safeTotal}</strong></div>
    <div class="pagination">
      <button type="button" class="btn btn--outline btn--sm" data-prev ${page <= 1 ? "disabled" : ""}>Previous</button>
      <span class="text-muted">Page <strong>${page}</strong> of <strong>${safePages}</strong></span>
      <button type="button" class="btn btn--outline btn--sm" data-next ${page >= safePages ? "disabled" : ""}>Next</button>
    </div>
  `;

  const prev = container.querySelector("[data-prev]");
  const next = container.querySelector("[data-next]");
  if (prev) prev.addEventListener("click", () => onPage(page - 1));
  if (next) next.addEventListener("click", () => onPage(page + 1));
}
