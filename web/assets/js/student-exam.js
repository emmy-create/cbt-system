// Student Exam Taking controller (Phase 4, plain ES module).
// Unsent answers are kept ONLY in an in-memory retry map — never written to disk/storage.

import { apiRequest, getToken } from "./api.js";
import { requireStudent } from "./auth.js";
import { confirmDialog, escapeHtml, setAlert } from "./ui.js";

const student = requireStudent();

const nameEl = document.getElementById("exam-student-name");
const matricEl = document.getElementById("exam-student-matric");
const titleEl = document.getElementById("exam-title");
const metaEl = document.getElementById("exam-meta");
const timerBoxEl = document.getElementById("exam-timer");
const timerTextEl = document.getElementById("exam-timer-text");
const saveStatusEl = document.getElementById("save-status");
const alertEl = document.getElementById("exam-alert");
const qNumBadgeEl = document.getElementById("q-number-badge");
const qTypeBadgeEl = document.getElementById("q-type-badge");
const qTextEl = document.getElementById("q-text");
const qOptionsEl = document.getElementById("q-options");
const btnPrev = document.getElementById("btn-prev");
const btnNext = document.getElementById("btn-next");
const btnOpenSubmit = document.getElementById("btn-open-submit");
const progressFillEl = document.getElementById("progress-fill");
const progressTextEl = document.getElementById("progress-text");
const gridEl = document.getElementById("question-grid");
const networkOverlayEl = document.getElementById("network-overlay");

const params = new URLSearchParams(window.location.search);
const attemptId = Number(params.get("attempt"));
const clientBridge = window.cbtClient || null;
const isClientDev = Boolean(clientBridge && clientBridge.isDev);

let examState = null;
let examActive = false;
let currentIndex = 0;
let remainingSeconds = 0;
let timerInterval = null;
let heartbeatInterval = null;
let retryInterval = null;
let submitting = false;
let networkDisconnected = false;
let violationDialogOpen = false;
let lastViolationMs = 0;
let unbindClientViolation = null;
const VIOLATION_DEBOUNCE_MS = 1200;

// In-memory ONLY: confirmed answers from server, pending unsent retries, and blob image cache.
const confirmedAnswers = new Map(); // question_id -> original_option_key
const pendingSelection = new Map(); // question_id -> original_option_key (UI selection waiting for server)
const retryQueue = new Map(); // question_id -> original_option_key (unsent retries)
const imageBlobCache = new Map(); // image_url -> objectURL (in-memory only)

let lightboxEl = null;
let lightboxImgEl = null;

function ensureImageLightbox() {
  if (lightboxEl) return;
  lightboxEl = document.createElement("div");
  lightboxEl.id = "exam-image-lightbox";
  lightboxEl.className = "image-lightbox hidden";
  lightboxEl.setAttribute("role", "dialog");
  lightboxEl.setAttribute("aria-modal", "true");
  lightboxEl.setAttribute("aria-label", "Image preview");
  lightboxEl.innerHTML = `
    <div class="image-lightbox__dialog">
      <button type="button" class="btn btn--secondary btn--sm image-lightbox__close" id="btn-close-lightbox">Close</button>
      <img class="image-lightbox__img" id="lightbox-img" alt="Zoomed image">
    </div>
  `;
  document.body.appendChild(lightboxEl);
  lightboxImgEl = lightboxEl.querySelector("#lightbox-img");

  const closeLightbox = () => {
    lightboxEl.classList.add("hidden");
    lightboxImgEl.removeAttribute("src");
  };

  lightboxEl.querySelector("#btn-close-lightbox").addEventListener("click", (ev) => {
    ev.stopPropagation();
    closeLightbox();
  });
  lightboxEl.addEventListener("click", (ev) => {
    if (ev.target === lightboxEl) closeLightbox();
  });
  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && lightboxEl && !lightboxEl.classList.contains("hidden")) {
      closeLightbox();
    }
  });
}

function openImageLightbox(src, altText = "Zoomed image") {
  if (!src) return;
  ensureImageLightbox();
  lightboxImgEl.src = src;
  lightboxImgEl.alt = altText;
  lightboxEl.classList.remove("hidden");
}

async function getExamImageObjectUrl(url) {
  if (!url) return null;
  if (imageBlobCache.has(url)) return imageBlobCache.get(url);
  const headers = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(url, { headers });
  if (!res.ok) return null;
  const blob = await res.blob();
  const objUrl = URL.createObjectURL(blob);
  imageBlobCache.set(url, objUrl);
  return objUrl;
}

function attachExamImage(imgEl, url, altText) {
  imgEl.alt = altText;
  imgEl.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    if (imgEl.src) openImageLightbox(imgEl.src, altText);
  });
  getExamImageObjectUrl(url)
    .then((objUrl) => {
      if (objUrl) imgEl.src = objUrl;
    })
    .catch(() => {
      imgEl.alt = "Image unavailable (check connection)";
    });
}

function formatTime(totalSec) {
  const safe = Math.max(0, Math.floor(totalSec));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function updateTimerDisplay() {
  timerTextEl.textContent = formatTime(remainingSeconds);
  timerBoxEl.classList.remove("exam-timer--warning", "exam-timer--danger");
  if (remainingSeconds <= 60) {
    timerBoxEl.classList.add("exam-timer--danger");
  } else if (remainingSeconds <= 300) {
    timerBoxEl.classList.add("exam-timer--warning");
  }
}

function setSaveStatus(text, kind = "") {
  saveStatusEl.textContent = text;
  saveStatusEl.className = "exam-save-status" + (kind ? ` exam-save-status--${kind}` : "");
}

function updateProgress() {
  const total = examState ? examState.questions.length : 0;
  const answered = confirmedAnswers.size;
  const pct = total > 0 ? Math.round((answered / total) * 100) : 0;
  progressFillEl.style.width = `${pct}%`;
  progressTextEl.textContent = `${answered} / ${total} answered`;
}

function renderGrid() {
  if (!examState) return;
  gridEl.innerHTML = "";
  examState.questions.forEach((q, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exam-q-num";
    btn.textContent = String(q.number);
    // Outlined/answered ONLY after server confirmation.
    if (confirmedAnswers.has(q.id)) {
      btn.classList.add("is-answered");
    }
    if (idx === currentIndex) {
      btn.classList.add("is-current");
    }
    btn.addEventListener("click", () => {
      currentIndex = idx;
      renderQuestion();
      renderGrid();
    });
    gridEl.appendChild(btn);
  });
}

function formatQuestionType(type) {
  if (type === "CLICK_TO_PLACE") return "Click-to-Place";
  if (type === "HOT_AREA") return "Hot Area";
  return String(type || "MULTIPLE_CHOICE").replaceAll("_", " ");
}

function renderHotAreaQuestion(q) {
  const boxes = Array.isArray(q.boxes) ? q.boxes : [];
  const showOutlines = Boolean(q.show_outlines);
  const chooseCount = q.choose_count && Number(q.choose_count) > 1 ? Number(q.choose_count) : null;

  const pendingVal = pendingSelection.get(q.id);
  const confirmedVal = confirmedAnswers.get(q.id);
  const activeSelected = Array.isArray(pendingVal)
    ? pendingVal
    : Array.isArray(confirmedVal)
      ? confirmedVal
      : [];
  const chosenSet = new Set(activeSelected.map(String));

  const wrap = document.createElement("div");
  wrap.className = "ha-student";

  const controls = document.createElement("div");
  controls.className = "ha-student-controls";

  const infoWrap = document.createElement("div");
  infoWrap.style.display = "flex";
  infoWrap.style.alignItems = "center";
  infoWrap.style.gap = "8px";
  infoWrap.style.flexWrap = "wrap";
  if (chooseCount) {
    const badge = document.createElement("span");
    badge.className = "ha-choose-badge";
    badge.textContent = `Choose ${chooseCount}`;
    infoWrap.appendChild(badge);
  }
  const hint = document.createElement("span");
  hint.className = "text-muted";
  hint.style.fontSize = "0.84rem";
  hint.textContent = `${activeSelected.length} selected \u2022 Click a box to select or unselect`;
  infoWrap.appendChild(hint);
  controls.appendChild(infoWrap);

  let zoomPct = 100;
  const zoomGroup = document.createElement("div");
  zoomGroup.style.display = "flex";
  zoomGroup.style.alignItems = "center";
  zoomGroup.style.gap = "4px";
  const btnOut = document.createElement("button");
  btnOut.type = "button";
  btnOut.className = "btn btn--outline btn--sm";
  btnOut.textContent = "\u2212";
  btnOut.title = "Zoom out";
  const zoomLabel = document.createElement("span");
  zoomLabel.className = "ha-zoom-label";
  zoomLabel.textContent = "100%";
  const btnIn = document.createElement("button");
  btnIn.type = "button";
  btnIn.className = "btn btn--outline btn--sm";
  btnIn.textContent = "+";
  btnIn.title = "Zoom in";
  const btnReset = document.createElement("button");
  btnReset.type = "button";
  btnReset.className = "btn btn--outline btn--sm";
  btnReset.textContent = "Reset";
  zoomGroup.append(btnOut, zoomLabel, btnIn, btnReset);
  controls.appendChild(zoomGroup);
  wrap.appendChild(controls);

  const viewport = document.createElement("div");
  viewport.className = "ha-zoom-viewport";
  const stage = document.createElement("div");
  stage.className = "ha-stage";
  stage.style.width = `${zoomPct}%`;

  const applyZoom = (next) => {
    zoomPct = Math.max(50, Math.min(250, next));
    stage.style.width = `${zoomPct}%`;
    zoomLabel.textContent = `${zoomPct}%`;
  };
  btnOut.addEventListener("click", () => applyZoom(zoomPct - 25));
  btnIn.addEventListener("click", () => applyZoom(zoomPct + 25));
  btnReset.addEventListener("click", () => applyZoom(100));

  const img = document.createElement("img");
  img.className = "ha-stage__img";
  img.alt = `Question ${q.number} screenshot`;
  if (q.image_url) {
    getExamImageObjectUrl(q.image_url)
      .then((objUrl) => {
        if (objUrl) img.src = objUrl;
      })
      .catch(() => {
        img.alt = "Image unavailable (check connection)";
      });
  }
  stage.appendChild(img);

  boxes.forEach((box) => {
    const bid = String(box.id);
    const isChosen = chosenSet.has(bid);
    const el = document.createElement("button");
    el.type = "button";
    el.className = "ha-box ha-box--student";
    if (!showOutlines && !isChosen) {
      el.classList.add("is-hidden-outline");
    }
    if (isChosen) {
      el.classList.add("is-chosen");
    }
    el.setAttribute("aria-pressed", isChosen ? "true" : "false");
    el.style.left = `${(Number(box.x) * 100).toFixed(4)}%`;
    el.style.top = `${(Number(box.y) * 100).toFixed(4)}%`;
    el.style.width = `${(Number(box.w) * 100).toFixed(4)}%`;
    el.style.height = `${(Number(box.h) * 100).toFixed(4)}%`;
    el.addEventListener("click", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const next = chosenSet.has(bid)
        ? activeSelected.filter((id) => String(id) !== bid)
        : [...activeSelected, bid];
      saveHotArea(q.id, next);
    });
    stage.appendChild(el);
  });

  viewport.appendChild(stage);
  wrap.appendChild(viewport);

  qOptionsEl.innerHTML = "";
  qOptionsEl.appendChild(wrap);
}

function renderClickToPlaceQuestion(q) {
  const isCode = q.mode === "CODE_LINES";
  const slotCount = Number(q.slot_count || 0);
  const pool = Array.isArray(q.pool) ? q.pool : [];
  const textById = new Map(pool.map((b) => [String(b.id), String(b.text)]));

  const pendingVal = pendingSelection.get(q.id);
  const confirmedVal = confirmedAnswers.get(q.id);
  const activePlaced = Array.isArray(pendingVal)
    ? pendingVal
    : Array.isArray(confirmedVal)
      ? confirmedVal
      : [];
  const usedSet = new Set(activePlaced.map(String));

  const wrap = document.createElement("div");
  wrap.className = "ctp-student";

  const slotsHead = document.createElement("div");
  slotsHead.className = "ctp-section-head";
  const slotsLabel = document.createElement("span");
  slotsLabel.className = "ctp-section-label";
  slotsLabel.textContent = isCode
    ? `Your code order (${activePlaced.length} / ${slotCount} placed)`
    : `Your answer (${activePlaced.length} / ${slotCount} placed)`;
  const clearBtn = document.createElement("button");
  clearBtn.type = "button";
  clearBtn.className = "btn btn--outline btn--sm";
  clearBtn.textContent = "Clear";
  clearBtn.disabled = activePlaced.length === 0;
  clearBtn.addEventListener("click", () => saveClickToPlace(q.id, []));
  slotsHead.appendChild(slotsLabel);
  slotsHead.appendChild(clearBtn);
  wrap.appendChild(slotsHead);

  const slotsEl = document.createElement("div");
  slotsEl.className = `ctp-slots ${isCode ? "ctp-slots--code" : ""}`;
  for (let i = 0; i < slotCount; i += 1) {
    const pid = activePlaced[i];
    if (pid !== undefined) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `ctp-slot is-filled ${isCode ? "ctp-slot--code" : ""}`;
      btn.title = "Click to return this box";
      btn.textContent = textById.get(String(pid)) ?? "";
      btn.addEventListener("click", () => {
        const next = activePlaced.filter((_, idx) => idx !== i);
        saveClickToPlace(q.id, next);
      });
      slotsEl.appendChild(btn);
    } else {
      const empty = document.createElement("div");
      empty.className = `ctp-slot ${isCode ? "ctp-slot--code" : ""}`;
      empty.textContent = String(i + 1);
      slotsEl.appendChild(empty);
    }
  }
  wrap.appendChild(slotsEl);

  const poolHead = document.createElement("div");
  poolHead.className = "ctp-section-head";
  const poolLabel = document.createElement("span");
  poolLabel.className = "ctp-section-label";
  poolLabel.textContent = "Click a box to place it in the next empty space";
  poolHead.appendChild(poolLabel);
  wrap.appendChild(poolHead);

  const poolEl = document.createElement("div");
  poolEl.className = `ctp-pool ${isCode ? "ctp-pool--code" : ""}`;
  pool.forEach((box) => {
    const bid = String(box.id);
    const isUsed = usedSet.has(bid);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `ctp-pool-btn ${isCode ? "ctp-pool-btn--code" : ""} ${isUsed ? "is-used" : ""}`;
    btn.disabled = isUsed || activePlaced.length >= slotCount;
    btn.textContent = String(box.text);
    btn.addEventListener("click", () => {
      if (usedSet.has(bid) || activePlaced.length >= slotCount) return;
      saveClickToPlace(q.id, [...activePlaced, bid]);
    });
    poolEl.appendChild(btn);
  });
  wrap.appendChild(poolEl);

  qOptionsEl.innerHTML = "";
  qOptionsEl.appendChild(wrap);
}

function renderQuestion() {
  if (!examState || !examState.questions.length) return;
  const q = examState.questions[currentIndex];
  qNumBadgeEl.textContent = `Q${q.number}`;
  qTypeBadgeEl.textContent = formatQuestionType(q.type);
  qTextEl.textContent = q.text;

  // Render optional question image cleanly (click to zoom). Hot Area renders its own interactive stage.
  const existingQImg = document.getElementById("q-image-wrap");
  if (existingQImg) existingQImg.remove();
  if (q.image_url && q.type !== "HOT_AREA") {
    const wrap = document.createElement("div");
    wrap.id = "q-image-wrap";
    wrap.className = "exam-q-image-wrap";
    const img = document.createElement("img");
    img.className = "exam-q-image";
    attachExamImage(img, q.image_url, `Question ${q.number} image`);
    const hint = document.createElement("span");
    hint.className = "exam-img-zoom-hint";
    hint.textContent = "Click image to zoom";
    wrap.appendChild(img);
    wrap.appendChild(hint);
    qTextEl.insertAdjacentElement("afterend", wrap);
  }

  if (q.type === "CLICK_TO_PLACE") {
    renderClickToPlaceQuestion(q);
    btnPrev.disabled = currentIndex === 0;
    btnNext.disabled = currentIndex >= examState.questions.length - 1;
    return;
  }

  if (q.type === "HOT_AREA") {
    renderHotAreaQuestion(q);
    btnPrev.disabled = currentIndex === 0;
    btnNext.disabled = currentIndex >= examState.questions.length - 1;
    return;
  }

  const confirmedKey = confirmedAnswers.get(q.id) || null;
  const pendingKey = pendingSelection.get(q.id) || null;
  const activeKey = pendingKey || confirmedKey;

  qOptionsEl.innerHTML = "";
  q.options.forEach((opt) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exam-option";
    const isSelected = activeKey === opt.key;
    const isConfirmed = confirmedKey === opt.key && !pendingKey;
    if (isSelected) btn.classList.add("is-selected");

    const keySpan = document.createElement("span");
    keySpan.className = "exam-option__key";
    keySpan.textContent = opt.label;
    btn.appendChild(keySpan);

    const contentWrap = document.createElement("span");
    contentWrap.className = "exam-option__content";
    if (opt.text && String(opt.text).trim() !== "") {
      const textSpan = document.createElement("span");
      textSpan.className = "exam-option__text";
      textSpan.textContent = opt.text;
      contentWrap.appendChild(textSpan);
    }
    if (opt.image_url) {
      const img = document.createElement("img");
      img.className = "exam-option__image";
      attachExamImage(img, opt.image_url, `Option ${opt.label} image`);
      contentWrap.appendChild(img);
      const hint = document.createElement("span");
      hint.className = "exam-img-zoom-hint";
      hint.textContent = "Click image to zoom";
      hint.addEventListener("click", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        if (img.src) openImageLightbox(img.src, `Option ${opt.label} image`);
      });
      contentWrap.appendChild(hint);
    }
    btn.appendChild(contentWrap);

    if (isConfirmed) {
      const stateSpan = document.createElement("span");
      stateSpan.className = "exam-option__state";
      stateSpan.textContent = "Saved";
      btn.appendChild(stateSpan);
    } else if (isSelected && pendingKey) {
      const stateSpan = document.createElement("span");
      stateSpan.className = "exam-option__state";
      stateSpan.style.color = "var(--status-warning-text)";
      stateSpan.textContent = "Saving...";
      btn.appendChild(stateSpan);
    }

    btn.addEventListener("click", () => selectOption(q.id, opt.key));
    qOptionsEl.appendChild(btn);
  });

  btnPrev.disabled = currentIndex === 0;
  btnNext.disabled = currentIndex >= examState.questions.length - 1;
}

function isConnectivityError(err) {
  if (!err) return true;
  if (typeof err.status === "number" && err.status > 0) return false;
  return true;
}

function setNetworkDisconnected(disconnected) {
  if (networkDisconnected === disconnected) return;
  networkDisconnected = disconnected;
  if (networkOverlayEl) {
    networkOverlayEl.classList.toggle("hidden", !disconnected);
  }
  if (disconnected) {
    setSaveStatus("Network disconnected — paused", "pending");
  }
}

function setClientExamActive(active) {
  examActive = Boolean(active);
  if (clientBridge && typeof clientBridge.setExamActive === "function") {
    clientBridge.setExamActive(examActive).catch(() => {});
  }
}

async function reportViolation(kind = "FOCUS_LOST") {
  if (!examActive || submitting || !attemptId) return;
  const now = Date.now();
  if (lastViolationMs > 0 && now - lastViolationMs < VIOLATION_DEBOUNCE_MS) {
    return;
  }
  lastViolationMs = now;

  try {
    const res = await apiRequest(`/api/student/attempts/${attemptId}/violations`, {
      method: "POST",
      body: { kind },
    });
    if (res && res.auto_submitted) {
      submitting = true;
      setClientExamActive(false);
      stopLoops();
      window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
      return;
    }
    if (violationDialogOpen || !examActive || submitting) return;
    violationDialogOpen = true;
    const count = res && typeof res.violation_count === "number" ? res.violation_count : "";
    const maxV = res && typeof res.max_violations === "number" ? res.max_violations : 3;
    const shouldSubmit = await confirmDialog({
      title: count ? `Warning (${count}/${maxV})` : "Warning",
      message: "Leaving the exam is not allowed. Do you want to submit your exam?",
      confirmLabel: "Submit",
      cancelLabel: "Return to exam",
      confirmClass: "btn--danger",
    });
    violationDialogOpen = false;
    if (shouldSubmit) {
      await finalizeSubmit();
    }
  } catch (err) {
    if (err && err.status === 409) {
      setClientExamActive(false);
      stopLoops();
      window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
      return;
    }
    if (isConnectivityError(err)) {
      setNetworkDisconnected(true);
    }
  }
}

function shouldBlockExamKey(event) {
  if (!examActive || isClientDev) return false;
  const key = String(event.key || "").toLowerCase();
  const ctrl = Boolean(event.ctrlKey || event.metaKey);
  const shift = Boolean(event.shiftKey);
  const alt = Boolean(event.altKey);

  if (key === "f5" || key === "f11" || key === "f12") return true;
  if (alt && key === "f4") return true;
  if (ctrl && (key === "r" || key === "w" || key === "p")) return true;
  if (ctrl && shift && (key === "i" || key === "j")) return true;
  return false;
}

function installLockdownListeners() {
  const preventWhenActive = (event) => {
    if (examActive && !isClientDev) {
      event.preventDefault();
    }
  };

  document.addEventListener("copy", preventWhenActive);
  document.addEventListener("cut", preventWhenActive);
  document.addEventListener("paste", preventWhenActive);
  document.addEventListener("contextmenu", preventWhenActive);
  document.addEventListener("dragstart", preventWhenActive);
  document.addEventListener("selectstart", preventWhenActive);

  window.addEventListener("beforeprint", preventWhenActive);
  window.addEventListener("keydown", (event) => {
    if (shouldBlockExamKey(event)) {
      event.preventDefault();
      event.stopPropagation();
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      reportViolation("VISIBILITY_LOST");
    }
  });
  window.addEventListener("blur", () => {
    reportViolation("FOCUS_LOST");
  });

  if (clientBridge && typeof clientBridge.onViolation === "function") {
    unbindClientViolation = clientBridge.onViolation((payload) => {
      reportViolation((payload && payload.kind) || "FOCUS_LOST");
    });
  }

  window.addEventListener("pagehide", () => {
    setClientExamActive(false);
    if (unbindClientViolation) {
      unbindClientViolation();
      unbindClientViolation = null;
    }
  });
}

async function sendAnswerToServer(questionId, answerValue) {
  const qObj = examState ? examState.questions.find((item) => item.id === questionId) : null;
  const isHotArea = Boolean(qObj && qObj.type === "HOT_AREA");
  const isList = Array.isArray(answerValue);
  const body = isHotArea
    ? { question_id: questionId, selected_ids: answerValue }
    : isList
      ? { question_id: questionId, placed_ids: answerValue }
      : { question_id: questionId, selected_option: answerValue };
  try {
    const res = await apiRequest(`/api/student/attempts/${attemptId}/answers`, {
      method: "PUT",
      body,
    });
    if (networkDisconnected) {
      setNetworkDisconnected(false);
    }
    if (res && res.saved) {
      retryQueue.delete(questionId);
      const cur = pendingSelection.get(questionId);
      const samePending = isList
        ? Array.isArray(cur) && JSON.stringify(cur) === JSON.stringify(answerValue)
        : cur === answerValue;
      if (samePending || cur === undefined) {
        pendingSelection.delete(questionId);
      }
      if (isHotArea) {
        if (Array.isArray(res.selected_ids) && res.selected_ids.length > 0) {
          confirmedAnswers.set(questionId, res.selected_ids);
        } else {
          confirmedAnswers.delete(questionId);
        }
      } else if (isList) {
        if (Array.isArray(res.placed_ids) && res.placed_ids.length > 0) {
          confirmedAnswers.set(questionId, res.placed_ids);
        } else {
          confirmedAnswers.delete(questionId);
        }
      } else {
        confirmedAnswers.set(questionId, res.selected_option);
      }
      setSaveStatus(retryQueue.size > 0 ? "Retrying save..." : "All changes saved", retryQueue.size > 0 ? "pending" : "saved");
      updateProgress();
      renderGrid();
      renderQuestion();
    }
  } catch (err) {
    if (err.status === 409) {
      setClientExamActive(false);
      stopLoops();
      window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
      return;
    }
    retryQueue.set(questionId, answerValue);
    if (isConnectivityError(err)) {
      setNetworkDisconnected(true);
    } else {
      setSaveStatus("Retrying save...", "pending");
    }
  }
}

async function selectOption(questionId, originalOptionKey) {
  pendingSelection.set(questionId, originalOptionKey);
  setSaveStatus("Saving...", "pending");
  renderQuestion();
  await sendAnswerToServer(questionId, originalOptionKey);
}

async function saveClickToPlace(questionId, placedIds) {
  pendingSelection.set(questionId, placedIds.slice());
  setSaveStatus("Saving...", "pending");
  renderQuestion();
  await sendAnswerToServer(questionId, placedIds.slice());
}

async function saveHotArea(questionId, selectedIds) {
  pendingSelection.set(questionId, selectedIds.slice());
  setSaveStatus("Saving...", "pending");
  renderQuestion();
  await sendAnswerToServer(questionId, selectedIds.slice());
}

async function flushRetries() {
  if (submitting || retryQueue.size === 0) return;
  const entries = Array.from(retryQueue.entries());
  for (const [qid, optKey] of entries) {
    await sendAnswerToServer(qid, optKey);
  }
}

async function sendHeartbeat() {
  if (submitting || !attemptId) return;
  try {
    const res = await apiRequest(`/api/student/attempts/${attemptId}/heartbeat`, {
      method: "POST",
      body: {},
    });
    const wasDisconnected = networkDisconnected;
    if (res.auto_submitted) {
      setNetworkDisconnected(false);
      setClientExamActive(false);
      stopLoops();
      window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
      return;
    }
    if (typeof res.remaining_seconds === "number") {
      remainingSeconds = res.remaining_seconds;
      updateTimerDisplay();
    }
    if (wasDisconnected) {
      setNetworkDisconnected(false);
      setSaveStatus(retryQueue.size > 0 ? "Syncing answers..." : "Reconnected", retryQueue.size > 0 ? "pending" : "saved");
      await flushRetries();
    }
  } catch (err) {
    if (isConnectivityError(err)) {
      setNetworkDisconnected(true);
    }
  }
}

function stopLoops() {
  if (timerInterval) {
    clearInterval(timerInterval);
    timerInterval = null;
  }
  if (heartbeatInterval) {
    clearInterval(heartbeatInterval);
    heartbeatInterval = null;
  }
  if (retryInterval) {
    clearInterval(retryInterval);
    retryInterval = null;
  }
}

async function finalizeSubmit() {
  if (submitting) return;
  submitting = true;
  setClientExamActive(false);
  stopLoops();
  try {
    await apiRequest(`/api/student/attempts/${attemptId}/submit`, {
      method: "POST",
      body: {},
    });
    window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
  } catch (err) {
    submitting = false;
    setClientExamActive(true);
    if (isConnectivityError(err)) {
      setNetworkDisconnected(true);
    } else {
      setAlert(alertEl, err.message, "error");
    }
    startLoops();
  }
}

async function openSubmitDialog() {
  setAlert(alertEl, "");
  if (retryQueue.size > 0) {
    await flushRetries();
  }
  let summary;
  try {
    summary = await apiRequest(`/api/student/attempts/${attemptId}/summary`);
  } catch (err) {
    setAlert(alertEl, err.message, "error");
    return;
  }

  const typeLabel = (examState && examState.exam_type) || "Exam";
  const confirmed = await confirmDialog({
    title: `Submit ${typeLabel}?`,
    message: `You have answered ${summary.answered_count} of ${summary.total_questions} questions. ${summary.unanswered_count} left unanswered.`,
    confirmLabel: "Submit Now",
    cancelLabel: "Review More",
    confirmClass: "btn--success",
  });
  if (!confirmed) return;
  await finalizeSubmit();
}

function startLoops() {
  stopLoops();
  timerInterval = window.setInterval(() => {
    if (networkDisconnected) return;
    if (remainingSeconds > 0) {
      remainingSeconds -= 1;
      updateTimerDisplay();
      if (remainingSeconds === 0) {
        sendHeartbeat();
      }
    }
  }, 1000);

  const hbMs = ((examState && examState.heartbeat_interval_seconds) || 5) * 1000;
  heartbeatInterval = window.setInterval(sendHeartbeat, hbMs);
  retryInterval = window.setInterval(() => {
    if (networkDisconnected) {
      sendHeartbeat();
    } else {
      flushRetries();
    }
  }, 3000);
}

btnPrev.addEventListener("click", () => {
  if (currentIndex > 0) {
    currentIndex -= 1;
    renderQuestion();
    renderGrid();
  }
});

btnNext.addEventListener("click", () => {
  if (examState && currentIndex < examState.questions.length - 1) {
    currentIndex += 1;
    renderQuestion();
    renderGrid();
  }
});

btnOpenSubmit.addEventListener("click", openSubmitDialog);

async function init() {
  if (!student) return;
  if (!attemptId) {
    window.location.href = "/student/dashboard.html";
    return;
  }

  try {
    const data = await apiRequest(`/api/student/attempts/${attemptId}`);
    if (data.status === "SUBMITTED" || data.status === "AUTO_SUBMITTED") {
      window.location.href = `/student/result.html?attempt=${encodeURIComponent(attemptId)}`;
      return;
    }

    examState = data;
    const typeLabel = data.exam_type || "Exam";
    nameEl.textContent = data.student_name;
    matricEl.textContent = data.matric_number;
    titleEl.textContent = `${typeLabel} — ${data.exam_title}`;
    metaEl.textContent = `${typeLabel} · ${data.duration_minutes} min`;
    document.title = `${typeLabel}: ${data.exam_title} | CBT`;
    if (btnOpenSubmit) {
      btnOpenSubmit.textContent = `Submit ${typeLabel}`;
    }

    confirmedAnswers.clear();
    Object.entries(data.answers || {}).forEach(([qid, optKey]) => {
      confirmedAnswers.set(Number(qid), optKey);
    });

    remainingSeconds = data.remaining_seconds;
    updateTimerDisplay();
    updateProgress();
    renderQuestion();
    renderGrid();
    installLockdownListeners();
    setClientExamActive(true);
    startLoops();
  } catch (err) {
    setAlert(alertEl, err.message, "error");
    qTextEl.textContent = "Unable to load exam.";
  }
}

init();
