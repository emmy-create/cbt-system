// Admin Dashboard page controller.

import { apiRequest } from "./api.js";
import { initAdminShell, refreshSidebarCounts } from "./shell.js";
import { escapeHtml, formatDate, ICONS, setAlert, showToast, statusBadge } from "./ui.js";

function renderKpis(dash) {
  const tutors = dash.tutors || { total: 0, active: 0, suspended: 0, archived: 0 };
  const inactiveTutors = (tutors.suspended || 0) + (tutors.archived || 0);

  const cards = [
    {
      accent: "card--navy",
      icon: ICONS.users,
      value: tutors.total ?? 0,
      label: "Total Tutors",
      meta: `${tutors.active ?? 0} active · ${inactiveTutors} inactive`,
    },
    {
      accent: "card--green",
      icon: ICONS.book,
      value: dash.courses ?? 0,
      label: "Total Courses",
      meta: `${dash.exams?.total ?? 0} total exams`,
    },
    {
      accent: "card--orange",
      icon: ICONS.graduation,
      value: dash.students_enrolled ?? 0,
      label: "Students Enrolled",
      meta: "Unique enrolled students",
    },
    {
      accent: "card--blue",
      icon: ICONS.checkCircle,
      value: dash.students_took_exam ?? 0,
      label: "Took Exams",
      meta: "Submitted or auto-submitted",
    },
    {
      accent: "card--pink",
      icon: ICONS.clock,
      value: dash.students_not_taken ?? 0,
      label: "Not Taken Exams",
      meta: "Enrolled without submission",
    },
  ];

  const grid = document.getElementById("kpi-grid");
  grid.innerHTML = cards
    .map(
      (c) => `
      <article class="card kpi-card ${c.accent}">
        <div class="kpi-card__icon">${c.icon}</div>
        <div class="kpi-card__body">
          <div class="kpi-card__value">${escapeHtml(c.value)}</div>
          <div class="kpi-card__label">${escapeHtml(c.label)}</div>
          <div class="kpi-card__meta">${escapeHtml(c.meta)}</div>
        </div>
      </article>`
    )
    .join("");
}

function renderStatsTable(dash) {
  const tutors = dash.tutors || { total: 0, active: 0, suspended: 0, archived: 0 };
  const inactive = (tutors.suspended || 0) + (tutors.archived || 0);
  const exams = dash.exams || { total: 0, active: 0, inactive: 0 };

  const rows = [
    [
      "tutors",
      `total: <strong>${tutors.total}</strong> · active: <strong>${tutors.active}</strong> · inactive: <strong>${inactive}</strong> (suspended: ${tutors.suspended}, archived: ${tutors.archived})`,
    ],
    ["courses", `<strong>${dash.courses ?? 0}</strong>`],
    ["students_enrolled", `<strong>${dash.students_enrolled ?? 0}</strong>`],
    ["students_took_exam", `<strong>${dash.students_took_exam ?? 0}</strong>`],
    ["students_not_taken", `<strong>${dash.students_not_taken ?? 0}</strong>`],
    [
      "exams",
      `total: <strong>${exams.total}</strong> · active: <strong>${exams.active}</strong> · inactive: <strong>${exams.inactive}</strong>`,
    ],
  ];

  document.getElementById("stats-body").innerHTML = rows
    .map(([k, v]) => `<tr><td class="stats-key-cell">${escapeHtml(k)}</td><td>${v}</td></tr>`)
    .join("");
}

function renderTutorsPreview(data) {
  document.getElementById("preview-tutors-count").textContent = `(${data.total ?? 0})`;
  const body = document.getElementById("preview-tutors-body");
  const items = data.items || [];
  if (items.length === 0) {
    body.innerHTML = `<tr><td colspan="6" class="empty-state"><strong>No tutors yet</strong>Create your first tutor from the Tutors page.</td></tr>`;
    return;
  }
  body.innerHTML = items
    .map(
      (t) => `
      <tr>
        <td class="cell-strong">${escapeHtml(t.full_name)}</td>
        <td>${escapeHtml(t.email)}</td>
        <td>${escapeHtml(t.department || "—")}</td>
        <td>${escapeHtml(t.phone || "—")}</td>
        <td>${statusBadge(t.status)}</td>
        <td class="text-muted">${escapeHtml(formatDate(t.created_at))}</td>
      </tr>`
    )
    .join("");
}

async function loadAll({ notify = false } = {}) {
  const alertEl = document.getElementById("dashboard-alert");
  setAlert(alertEl, "");
  try {
    const [dash, tutors] = await Promise.all([
      apiRequest("/api/admin/dashboard"),
      apiRequest("/api/admin/tutors?page=1&page_size=10"),
    ]);
    renderKpis(dash);
    renderStatsTable(dash);
    renderTutorsPreview(tutors);
    const badge = document.getElementById("nav-tutors-count");
    if (badge) {
      badge.textContent = String(dash?.tutors?.total ?? 0);
      badge.classList.remove("hidden");
    }
    if (notify) showToast("Statistics refreshed.", "success");
  } catch (err) {
    setAlert(alertEl, err.message, "error");
    if (notify) showToast(err.message, "error");
  }
}

async function init() {
  const ctx = await initAdminShell({
    active: "dashboard",
    title: "Dashboard",
    subtitle: "System overview and statistics",
  });
  if (!ctx) return;

  const refreshBtn = document.getElementById("btn-refresh-stats");
  refreshBtn.innerHTML = `${ICONS.refresh}<span>Refresh Stats</span>`;
  refreshBtn.addEventListener("click", async () => {
    refreshBtn.disabled = true;
    await loadAll({ notify: true });
    await refreshSidebarCounts();
    refreshBtn.disabled = false;
  });

  await loadAll();
}

init();
