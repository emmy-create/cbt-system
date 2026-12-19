// Backups placeholder page (Phases 8 and 9).

import { initAdminShell } from "./shell.js";
import { ICONS } from "./ui.js";

async function init() {
  const ctx = await initAdminShell({
    active: "backups",
    title: "Backups",
    subtitle: "Local database snapshots and cloud sync",
  });
  if (!ctx) return;

  document.getElementById("backups-icon").innerHTML = ICONS.database;
  document.getElementById("cloud-icon").innerHTML = ICONS.cloud;
}

init();
