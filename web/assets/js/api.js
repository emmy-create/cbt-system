// Shared HTTP API client for the CBT System web UI.

const TOKEN_KEY = "cbt_access_token";

export class ApiError extends Error {
  constructor(message, status, payload = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function setToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export function buildQuery(params = {}) {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && String(value).trim() !== "") {
      sp.set(key, String(value));
    }
  });
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

function extractErrorMessage(payload, status) {
  if (payload) {
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return payload.detail;
    }
    if (Array.isArray(payload.detail) && payload.detail.length > 0) {
      return payload.detail
        .map((item) => item.msg || item.message || JSON.stringify(item))
        .join("; ");
    }
    if (typeof payload.message === "string" && payload.message.trim()) {
      return payload.message;
    }
  }
  return `Request failed (HTTP ${status}).`;
}

export async function apiRequest(path, options = {}) {
  const {
    method = "GET",
    body = undefined,
    auth = true,
    redirectOn401 = true,
  } = options;

  const headers = { Accept: "application/json" };
  let fetchBody;

  if (body instanceof FormData) {
    fetchBody = body;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    fetchBody = JSON.stringify(body);
  }

  if (auth) {
    const token = getToken();
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
  }

  let response;
  try {
    response = await fetch(path, { method, headers, body: fetchBody });
  } catch (_err) {
    throw new ApiError("Cannot reach the server. Check your connection and try again.", 0);
  }

  let payload = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    try {
      payload = await response.json();
    } catch (_err) {
      payload = null;
    }
  }

  if (!response.ok) {
    if (response.status === 401 && redirectOn401 && auth) {
      setToken("");
      localStorage.removeItem("cbt_user");
      window.location.href = "/auth/login.html";
    }
    throw new ApiError(extractErrorMessage(payload, response.status), response.status, payload);
  }

  return payload;
}

export async function apiDownload(path, fallbackFilename = "download.xlsx") {
  const headers = {};
  const token = getToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  let response;
  try {
    response = await fetch(path, { method: "GET", headers });
  } catch (_err) {
    throw new ApiError("Cannot reach the server. Check your connection and try again.", 0);
  }

  if (!response.ok) {
    let payload = null;
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      try {
        payload = await response.json();
      } catch (_err) {
        payload = null;
      }
    }
    if (response.status === 401) {
      setToken("");
      localStorage.removeItem("cbt_user");
      window.location.href = "/auth/login.html";
    }
    throw new ApiError(extractErrorMessage(payload, response.status), response.status, payload);
  }

  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") || "";
  const match = disposition.match(/filename\*?=(?:UTF-8'')?"?([^";]+)"?/i);
  const filename = match ? decodeURIComponent(match[1].trim()) : fallbackFilename;

  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  return filename;
}
