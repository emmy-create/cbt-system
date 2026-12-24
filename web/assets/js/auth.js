// Authentication session helpers for staff/admin pages.

import { apiRequest, getToken, setToken } from "./api.js";
import { confirmDialog } from "./ui.js";

const USER_KEY = "cbt_user";

export function getStoredUser() {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (_err) {
    return null;
  }
}

export function setStoredUser(user) {
  if (user) {
    localStorage.setItem(USER_KEY, JSON.stringify(user));
  } else {
    localStorage.removeItem(USER_KEY);
  }
}

export function clearSession() {
  sessionStorage.removeItem("cbt_owner_token");
  setToken("");
  setStoredUser(null);
}

export async function requireAdmin() {
  if (!getToken()) {
    window.location.href = "/auth/login.html";
    return null;
  }
  try {
    const me = await apiRequest("/api/auth/me");
    if (!me || me.role !== "ADMIN") {
      clearSession();
      window.location.href = "/auth/login.html";
      return null;
    }
    setStoredUser(me);
    return me;
  } catch (_err) {
    clearSession();
    window.location.href = "/auth/login.html";
    return null;
  }
}

export async function requireTutor() {
  if (!getToken()) {
    window.location.href = "/auth/login.html";
    return null;
  }
  try {
    const me = await apiRequest("/api/auth/me");
    if (!me || me.role !== "TUTOR") {
      clearSession();
      window.location.href = "/auth/login.html";
      return null;
    }
    setStoredUser(me);
    return me;
  } catch (_err) {
    clearSession();
    window.location.href = "/auth/login.html";
    return null;
  }
}

export function requireStudent() {
  const user = getStoredUser();
  if (!getToken() || !user || user.role !== "STUDENT") {
    clearSession();
    window.location.href = "/auth/login.html";
    return null;
  }
  return user;
}

export async function studentLogout() {
  try {
    await apiRequest("/api/student/logout", { method: "POST", redirectOn401: false });
  } catch (_err) {
    // Still clear local session even if server is unreachable.
  }
  clearSession();
  window.location.href = "/auth/login.html";
}

export async function logoutWithConfirm() {
  const confirmed = await confirmDialog({
    title: "Log out?",
    message: "You will be returned to the login screen.",
    confirmLabel: "OK",
    cancelLabel: "Cancel",
    confirmClass: "btn--primary",
  });
  if (!confirmed) return;
  try {
    if (getToken()) {
      await apiRequest("/api/owner/close", { method: "POST", redirectOn401: false });
    }
  } catch (_err) {
    // Ignore errors closing owner session during logout.
  }
  clearSession();
  window.location.href = "/auth/login.html";
}
