// Renders the shared Admin portal shell: dark navy sidebar, count badge, user card, topbar.

import { apiRequest } from "./api.js";
import { logoutWithConfirm, requireAdmin, setStoredUser } from "./auth.js";
import { brandLogoUrl, getLogoInitials, loadBranding } from "./branding.js";
import { escapeHtml, ICONS, showToast } from "./ui.js";

const NAV_GROUPS = [
  {
    label: "Overview",
    items: [
      { key: "dashboard", label: "Dashboard", href: "/admin/dashboard.html", icon: ICONS.dashboard },
    ],
  },
  {
    label: "Management",
    items: [
      { key: "tutors", label: "Tutors", href: "/admin/tutors.html", icon: ICONS.users, badgeId: "nav-tutors-count" },
      { key: "departments", label: "Departments", href: "/admin/departments.html", icon: ICONS.book },
      { key: "courses", label: "Course Catalogue", href: "/admin/courses.html", icon: ICONS.clipboard },
      { key: "sessions", label: "Sessions & Semesters", href: "/admin/sessions.html", icon: ICONS.calendar },
      { key: "matric", label: "Matric Tools", href: "/admin/matric.html", icon: ICONS.idCard },
      { key: "reports", label: "Reports", href: "/admin/reports.html", icon: ICONS.barChart || ICONS.clipboard },
      { key: "audit", label: "Audit Log", href: "/admin/audit.html", icon: ICONS.clipboard },
      { key: "network-assist", label: "Network Assist", href: "/admin/network-assist.html", icon: ICONS.shield || ICONS.lock },
    ],
  },
  {
    label: "Account & System",
    items: [
      { key: "backups", label: "Backups", href: "/admin/backups.html", icon: ICONS.database },
      { key: "settings", label: "Settings", href: "/admin/settings.html", icon: ICONS.settings },
    ],
  },
];

export async function refreshSidebarCounts() {
  const badge = document.getElementById("nav-tutors-count");
  if (!badge) return null;
  try {
    const dash = await apiRequest("/api/admin/dashboard");
    badge.textContent = String(dash?.tutors?.total ?? 0);
    badge.classList.remove("hidden");
    return dash;
  } catch (_err) {
    return null;
  }
}

export async function initAdminShell({ active, title, subtitle = "" }) {
  const user = await requireAdmin();
  if (!user) return null;

  const branding = await loadBranding();
  document.title = `${title} | ${branding.institution_name} CBT`;

  const logoSrc = brandLogoUrl(branding);
  const logoHtml = logoSrc
    ? `<img src="${escapeHtml(logoSrc)}" alt="${escapeHtml(branding.institution_name)} logo">`
    : escapeHtml(getLogoInitials(branding.institution_name));

  const periodLabel = branding?.period_label || "Semester";
  const periodLabelPlural = periodLabel === "Term" ? "Terms" : "Semesters";
  const navHtml = NAV_GROUPS.map(
    (group) => `
      <div class="sidebar__group">
        <div class="sidebar__group-label">${escapeHtml(group.label)}</div>
        ${group.items
          .map((item) => {
            const label =
              item.key === "sessions" ? `Sessions & ${periodLabelPlural}` : item.label;
            return `
          <a href="${item.href}" class="sidebar__link ${item.key === active ? "is-active" : ""}">
            <span class="sidebar__link-main">${item.icon}<span>${escapeHtml(label)}</span></span>
            ${
              item.badgeId
                ? `<span class="sidebar__badge hidden" id="${item.badgeId}">0</span>`
                : ""
            }
          </a>`;
          })
          .join("")}
      </div>`
  ).join("");

  const avatarLetter = (user.full_name || user.email || "A").trim().charAt(0).toUpperCase();
  const root = document.getElementById("app-root");
  const pageContent = root.innerHTML;

  root.innerHTML = `
    <div class="app-shell" id="app-shell">
      <div class="sidebar-backdrop" id="sidebar-backdrop"></div>
      <aside class="sidebar" aria-label="Admin navigation">
        <div class="sidebar__brand">
          <div class="sidebar__brand-row">
            <div class="sidebar__logo-box" data-sidebar-logo>${logoHtml}</div>
            <div class="sidebar__brand-name" data-brand-name>${escapeHtml(branding.institution_name)}</div>
          </div>
          <span class="sidebar__role-pill">Admin Portal</span>
        </div>

        <nav class="sidebar__nav">${navHtml}</nav>

        <div class="sidebar__footer">
          <div class="sidebar__bottom-links">
            <button type="button" class="sidebar__link sidebar__link--btn" id="btn-sidebar-logout">
              <span class="sidebar__link-main">${ICONS.logout}<span>Logout</span></span>
            </button>
          </div>
          <div class="user-card mt-2">
            <div class="user-card__avatar">${escapeHtml(avatarLetter)}</div>
            <div class="user-card__meta">
              <div class="user-card__name" title="${escapeHtml(user.email)}">${escapeHtml(user.email)}</div>
              <div class="user-card__role">Admin</div>
            </div>
            <button type="button" class="user-card__logout" id="btn-logout" title="Log out" aria-label="Log out">
              ${ICONS.logout}
            </button>
          </div>
        </div>
      </aside>

      <div class="app-main">
        <header class="topbar">
          <div class="topbar__left">
            <button type="button" class="topbar__menu-btn" id="btn-menu-toggle" aria-label="Toggle navigation">
              ${ICONS.menu}
            </button>
            <div>
              <h1 class="topbar__title">${escapeHtml(title)}</h1>
              ${subtitle ? `<p class="topbar__subtitle">${escapeHtml(subtitle)}</p>` : ""}
            </div>
          </div>
          <div class="topbar__user-pill" title="${escapeHtml(user.email)}">
            ${escapeHtml(user.email)}
          </div>
        </header>

        <main class="app-content">
          <div id="licence-banner-slot"></div>
          <div id="password-prompt-slot"></div>
          <div id="page-content">${pageContent}</div>
        </main>
      </div>
    </div>
  `;

  const shell = document.getElementById("app-shell");
  const toggleBtn = document.getElementById("btn-menu-toggle");
  const backdrop = document.getElementById("sidebar-backdrop");
  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => shell.classList.toggle("is-nav-open"));
  }
  if (backdrop) {
    backdrop.addEventListener("click", () => shell.classList.remove("is-nav-open"));
  }

  document.getElementById("btn-logout").addEventListener("click", () => logoutWithConfirm());
  document.getElementById("btn-sidebar-logout").addEventListener("click", () => logoutWithConfirm());

  if (user.password_prompt_pending && active !== "settings") {
    const slot = document.getElementById("password-prompt-slot");
    slot.innerHTML = `
      <div class="alert alert--warning">
        <div>
          <strong>Password change reminder:</strong> You can update your password now or keep your current password.
        </div>
        <div class="alert__actions">
          <a href="/admin/settings.html" class="btn btn--primary btn--sm">Change password</a>
          <button type="button" class="btn btn--outline btn--sm" id="btn-keep-password">Keep current</button>
        </div>
      </div>
    `;
    document.getElementById("btn-keep-password").addEventListener("click", async () => {
      try {
        await apiRequest("/api/auth/skip-password-prompt", { method: "POST" });
        user.password_prompt_pending = false;
        setStoredUser(user);
        slot.innerHTML = "";
        showToast("Current password kept.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  const initialDashboard = await refreshSidebarCounts();
  await renderAdminLicenceBanner(active);
  return { user, branding, initialDashboard };
}

export async function renderAdminLicenceBanner(active = "") {
  const slot = document.getElementById("licence-banner-slot");
  if (!slot) return null;
  try {
    const lic = await apiRequest("/api/licence/status");
    const shouldShow = !lic.allows_writes || lic.warn_expiring;
    if (!shouldShow) {
      slot.innerHTML = "";
      return lic;
    }
    const kind = lic.allows_writes ? "alert--warning" : "alert--error";
    const heading = lic.allows_writes ? "Licence expiring soon:" : `Licence ${escapeHtml(lic.status_label)}:`;
    slot.innerHTML = `
      <div class="alert ${kind}" id="licence-banner" role="alert">
        <div>
          <strong>${heading}</strong> ${escapeHtml(lic.message)}
        </div>
      </div>
    `;
    return lic;
  } catch (_err) {
    slot.innerHTML = "";
    return null;
  }
}

export function updateSidebarLogo(branding) {
  const box = document.querySelector("[data-sidebar-logo]");
  if (!box) return;
  const src = brandLogoUrl(branding);
  box.innerHTML = src
    ? `<img src="${escapeHtml(src)}" alt="${escapeHtml(branding.institution_name)} logo">`
    : escapeHtml(getLogoInitials(branding.institution_name));
}
