// Loads institution branding from /api/branding and applies CSS tokens + titles.

import { apiRequest } from "./api.js";

const DEFAULT_BRANDING = {
  institution_name: "NEW HORIZONS",
  logo_url: null,
  primary_colour: "#1d4ed8",
  accent_colour: "#ffffff",
  setup_complete: true,
};

let cachedBranding = null;

function darkenHex(hex, factor = 0.16) {
  const clean = String(hex || "").replace("#", "").trim();
  const full =
    clean.length === 3
      ? clean
          .split("")
          .map((c) => c + c)
          .join("")
      : clean;
  if (!/^[0-9a-fA-F]{6}$/.test(full)) {
    return null;
  }
  const r = Math.max(0, Math.round(parseInt(full.slice(0, 2), 16) * (1 - factor)));
  const g = Math.max(0, Math.round(parseInt(full.slice(2, 4), 16) * (1 - factor)));
  const b = Math.max(0, Math.round(parseInt(full.slice(4, 6), 16) * (1 - factor)));
  return `#${[r, g, b].map((n) => n.toString(16).padStart(2, "0")).join("")}`;
}

export function applyBrandingTokens(branding) {
  const data = { ...DEFAULT_BRANDING, ...(branding || {}) };
  cachedBranding = data;

  const root = document.documentElement;
  if (data.primary_colour && /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(data.primary_colour)) {
    root.style.setProperty("--color-primary", data.primary_colour);
    root.style.setProperty("--sidebar-active-start", data.primary_colour);
    root.style.setProperty("--sidebar-active-end", data.primary_colour);
    root.style.setProperty("--border-focus", data.primary_colour);
    root.style.setProperty("--auth-grad-end", data.primary_colour);
    const darker = darkenHex(data.primary_colour, 0.18);
    if (darker) {
      root.style.setProperty("--color-primary-hover", darker);
    }
  }
  if (data.accent_colour && /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(data.accent_colour)) {
    root.style.setProperty("--color-accent", data.accent_colour);
  }

  document.querySelectorAll("[data-brand-name]").forEach((el) => {
    el.textContent = data.institution_name;
  });

  document.querySelectorAll("[data-brand-year]").forEach((el) => {
    el.textContent = `${data.institution_name} © ${new Date().getFullYear()}`;
  });

  return data;
}

export async function loadBranding({ force = false } = {}) {
  if (cachedBranding && !force) {
    return applyBrandingTokens(cachedBranding);
  }
  try {
    const data = await apiRequest("/api/branding", { auth: false, redirectOn401: false });
    return applyBrandingTokens(data);
  } catch (_err) {
    return applyBrandingTokens(DEFAULT_BRANDING);
  }
}

export function getLogoInitials(name) {
  const words = String(name || "CBT")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (words.length >= 2) {
    return (words[0][0] + words[1][0]).toUpperCase();
  }
  return (words[0] || "C").slice(0, 2).toUpperCase();
}

export function brandLogoUrl(branding) {
  if (!branding || !branding.logo_url) return null;
  return `${branding.logo_url}?v=${Date.now()}`;
}
