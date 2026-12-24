// Shared Tutor portal shell: sidebar, Additional Role banner, query helpers.

import { apiRequest, buildQuery } from "./api.js";
import { logoutWithConfirm, requireTutor, setStoredUser } from "./auth.js";
import { brandLogoUrl, getLogoInitials, loadBranding } from "./branding.js";
import { escapeHtml, ICONS, showToast } from "./ui.js";

const LAST_SEM_PREFIX = "cbt_tutor_last_sem_";

export function getAccountIdFromUrl() {
  const sp = new URLSearchParams(window.location.search);
  const raw = sp.get("account_id");
  if (!raw) return null;
  const parsed = Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

export function getQueryParam(name) {
  const sp = new URLSearchParams(window.location.search);
  const val = sp.get(name);
  return val && val.trim() ? val.trim() : null;
}

export function tutorUrl(path, params = {}) {
  const accountId = params.account_id !== undefined ? params.account_id : getAccountIdFromUrl();
  const merged = { ...params };
  if (accountId) {
    merged.account_id = accountId;
  } else {
    delete merged.account_id;
  }
  return `${path}${buildQuery(merged)}`;
}

export function getStoredSemesterId(accountId = null) {
  const key = `${LAST_SEM_PREFIX}${accountId || "self"}`;
  const raw = localStorage.getItem(key);
  if (!raw) return null;
  const parsed = Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

export function setStoredSemesterId(semesterId, accountId = null) {
  const key = `${LAST_SEM_PREFIX}${accountId || "self"}`;
  if (semesterId) {
    localStorage.setItem(key, String(semesterId));
  } else {
    localStorage.removeItem(key);
  }
}

export function renderAdditionalRoleBanner(workingAs) {
  const slot = document.getElementById("additional-role-slot");
  if (!slot) return;
  if (!workingAs || !workingAs.is_additional_role) {
    slot.innerHTML = "";
    return;
  }
  slot.innerHTML = `
    <div class="role-banner" role="status">
      <div class="role-banner__text">
        <strong>You are working in:</strong> ${escapeHtml(workingAs.full_name)}
        <span class="text-muted">(${escapeHtml(workingAs.email)})</span>
      </div>
      <a href="/tutor/dashboard.html" class="btn btn--outline btn--sm">&larr; Back to my account</a>
    </div>
  `;
}

export async function initTutorShell({ active, title, subtitle = "" }) {
  const user = await requireTutor();
  if (!user) return null;

  const accountId = getAccountIdFromUrl();
  const branding = await loadBranding();
  window.__cbtPeriodLabel = branding?.period_label || "Semester";
  document.title = `${title} | ${branding.institution_name} CBT`;

  const logoSrc = brandLogoUrl(branding);
  const logoHtml = logoSrc
    ? `<img src="${escapeHtml(logoSrc)}" alt="${escapeHtml(branding.institution_name)} logo">`
    : escapeHtml(getLogoInitials(branding.institution_name));

  const mainItems = [
    { key: "dashboard", label: "Dashboard", href: tutorUrl("/tutor/dashboard.html", { account_id: accountId }), icon: ICONS.dashboard },
    { key: "exams", label: "Exams", href: tutorUrl("/tutor/exams.html", { account_id: accountId }), icon: ICONS.clipboard },
    { key: "monitor", label: "Live Monitor", href: tutorUrl("/tutor/monitor.html", { account_id: accountId }), icon: ICONS.activity || ICONS.dashboard },
    { key: "students", label: "Students", href: tutorUrl("/tutor/students.html", { account_id: accountId }), icon: ICONS.graduation },
    { key: "results", label: "Results", href: tutorUrl("/tutor/results.html", { account_id: accountId }), icon: ICONS.checkCircle },
    { key: "network-assist", label: "Network Assist", href: tutorUrl("/tutor/network-assist.html", { account_id: accountId }), icon: ICONS.shield || ICONS.lock },
  ];

  const accountItems = [
    { key: "profile", label: "My Profile", href: "/tutor/profile.html", icon: ICONS.idCard },
    { key: "password", label: "Change Password", href: "/tutor/password.html", icon: ICONS.lock },
  ];

  const renderLinks = (items) =>
    items
      .map(
        (item) => `
        <a href="${item.href}" class="sidebar__link ${item.key === active ? "is-active" : ""}">
          <span class="sidebar__link-main">${item.icon}<span>${escapeHtml(item.label)}</span></span>
        </a>`
      )
      .join("");

  const avatarLetter = (user.full_name || user.email || "T").trim().charAt(0).toUpperCase();
  const root = document.getElementById("app-root");
  const pageContent = root.innerHTML;

  root.innerHTML = `
    <div class="app-shell" id="app-shell">
      <div class="sidebar-backdrop" id="sidebar-backdrop"></div>
      <aside class="sidebar" aria-label="Tutor navigation">
        <div class="sidebar__brand">
          <div class="sidebar__brand-row">
            <div class="sidebar__logo-box" data-sidebar-logo>${logoHtml}</div>
            <div class="sidebar__brand-name" data-brand-name>${escapeHtml(branding.institution_name)}</div>
          </div>
          <span class="sidebar__role-pill">${accountId ? "Additional Role" : "Tutor Portal"}</span>
        </div>

        <nav class="sidebar__nav">
          <div class="sidebar__group">
            <div class="sidebar__group-label">Teaching</div>
            ${renderLinks(mainItems)}
          </div>
        </nav>

        <div class="sidebar__footer">
          <div class="sidebar__bottom-links">
            ${renderLinks(accountItems)}
            <button type="button" class="sidebar__link sidebar__link--btn" id="btn-sidebar-logout">
              <span class="sidebar__link-main">${ICONS.logout}<span>Logout</span></span>
            </button>
          </div>
          <div class="user-card mt-2">
            <div class="user-card__avatar">${escapeHtml(avatarLetter)}</div>
            <div class="user-card__meta">
              <div class="user-card__name" title="${escapeHtml(user.full_name || user.email)}">${escapeHtml(user.full_name || user.email)}</div>
              <div class="user-card__role">Tutor</div>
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
          <div id="additional-role-slot"></div>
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

  if (user.password_prompt_pending && active !== "password") {
    const slot = document.getElementById("password-prompt-slot");
    slot.innerHTML = `
      <div class="alert alert--warning">
        <div>
          <strong>Welcome!</strong> Would you like to change your password now or keep your current password?
        </div>
        <div class="alert__actions">
          <a href="/tutor/password.html" class="btn btn--primary btn--sm">Change password now</a>
          <button type="button" class="btn btn--outline btn--sm" id="btn-keep-password">Keep current password</button>
        </div>
      </div>
    `;
    document.getElementById("btn-keep-password").addEventListener("click", async () => {
      try {
        await apiRequest("/api/tutor/dismiss-password-prompt", { method: "POST" });
        user.password_prompt_pending = false;
        setStoredUser(user);
        slot.innerHTML = "";
        showToast("Current password kept.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  try {
    const lic = await apiRequest("/api/licence/status");
    const slot = document.getElementById("licence-banner-slot");
    if (slot && !lic.allows_writes) {
      slot.innerHTML = `
        <div class="alert alert--error" id="licence-banner" role="alert">
          <div>
            <strong>Licence ${escapeHtml(lic.status_label)}:</strong> ${escapeHtml(lic.message)}
          </div>
        </div>
      `;
    }
  } catch (_err) {
    // Non-fatal: keep tutor shell usable.
  }

  return { user, branding, accountId };
}
