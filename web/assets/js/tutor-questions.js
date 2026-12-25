// Tutor Questions page controller: CRUD, Excel template/upload, TXT upload, Bulk Create.

import { apiDownload, apiRequest, buildQuery, getToken } from "./api.js";
import {
  getAccountIdFromUrl,
  getQueryParam,
  initTutorShell,
  renderAdditionalRoleBanner,
  tutorUrl,
} from "./tutor-shell.js";
import { confirmDialog, escapeHtml, openModal, setAlert, showToast } from "./ui.js";

const accountId = getAccountIdFromUrl();
const examId = Number(getQueryParam("exam_id") || 0);
const courseId = getQueryParam("course_id");
const semesterId = getQueryParam("semester_id");

const TXT_SAMPLE = `TYPE: MULTIPLE_CHOICE
QUESTION: What is 2 + 2?
A: 3
B: 4
C: 5
D: 6
ANSWER: B
MARKS: 1

TYPE: TRUE_FALSE
QUESTION: Python is a programming language.
A: True
B: False
ANSWER: A
MARKS: 1`;

const MAX_IMAGE_BYTES = 2 * 1024 * 1024;
let cardBlobUrls = [];

function revokeCardBlobUrls() {
  cardBlobUrls.forEach((u) => URL.revokeObjectURL(u));
  cardBlobUrls = [];
}

async function fetchAuthImageObjectUrl(url) {
  const headers = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(url, { headers });
  if (!res.ok) return null;
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

function hydrateCardImages(container) {
  container.querySelectorAll("img[data-auth-src]").forEach(async (img) => {
    const src = img.getAttribute("data-auth-src");
    if (!src) return;
    try {
      const objUrl = await fetchAuthImageObjectUrl(src);
      if (objUrl) {
        cardBlobUrls.push(objUrl);
        img.src = objUrl;
      } else {
        img.alt = "Image unavailable";
      }
    } catch (_err) {
      img.alt = "Image unavailable";
    }
  });
}

function validateClientImageFile(file) {
  if (!file) return "Please choose an image file.";
  const name = (file.name || "").toLowerCase();
  const type = (file.type || "").toLowerCase();
  const okExt = name.endsWith(".png") || name.endsWith(".jpg") || name.endsWith(".jpeg");
  const okMime = !type || type === "image/png" || type === "image/jpeg";
  if (!okExt && !okMime) {
    return "Only PNG or JPG images are allowed.";
  }
  if (file.size === 0) {
    return "Selected image file is empty.";
  }
  if (file.size > MAX_IMAGE_BYTES) {
    return "Image file exceeds the 2 MB maximum size.";
  }
  return "";
}

function buildImageEditorHtml(slot, label) {
  return `
    <div class="q-img-editor" data-img-slot="${slot}">
      <input class="hidden" type="file" accept=".png,.jpg,.jpeg,image/png,image/jpeg" data-img-input="${slot}">
      <div class="q-img-editor__preview hidden" data-img-preview="${slot}">
        <img alt="${escapeHtml(label)} preview" data-img-el="${slot}">
      </div>
      <div class="q-img-editor__actions">
        <button type="button" class="btn btn--outline btn--sm" data-img-pick="${slot}">Upload Image</button>
        <button type="button" class="btn btn--danger btn--sm hidden" data-img-remove="${slot}">Remove Image</button>
        <span class="q-img-editor__hint">PNG/JPG, max 2 MB</span>
      </div>
    </div>
  `;
}

function renderQuestions(data) {
  const totalsEl = document.getElementById("questions-totals");
  const listEl = document.getElementById("questions-list");
  const items = data.items || [];
  revokeCardBlobUrls();

  totalsEl.textContent = `${data.total_questions ?? items.length} question(s) \u2022 ${data.total_marks ?? 0} marks total`;

  if (!items.length) {
    listEl.innerHTML = `<div class="empty-state">No questions in this exam yet. Add one manually, bulk-create, or upload Excel/TXT.</div>`;
    return;
  }

  listEl.innerHTML = items
    .map((q, idx) => {
      const opts = [
        { key: "A", val: q.option_a, img: q.option_a_image_url },
        { key: "B", val: q.option_b, img: q.option_b_image_url },
        { key: "C", val: q.option_c, img: q.option_c_image_url },
        { key: "D", val: q.option_d, img: q.option_d_image_url },
      ].filter(
        (o) =>
          (o.val !== null && o.val !== undefined && String(o.val).trim() !== "") ||
          Boolean(o.img)
      );

      return `
      <article class="question-card">
        <div class="question-card__top">
          <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
            <span class="badge badge--neutral">Q${idx + 1}</span>
            <span class="badge badge--active">${escapeHtml(q.type === "TRUE_FALSE" ? "True / False" : "Multiple Choice")}</span>
            <span class="text-muted" style="font-size:0.84rem; font-weight:600;">${escapeHtml(q.marks)} mark(s)</span>
          </div>
          <div style="display:flex; gap:6px;">
            <button type="button" class="btn btn--outline btn--sm" data-edit-q="${q.id}">Edit</button>
            <button type="button" class="btn btn--danger btn--sm" data-delete-q="${q.id}">Delete</button>
          </div>
        </div>
        <p class="question-card__text">${escapeHtml(q.text)}</p>
        ${q.image_url ? `<img class="q-img-thumb" alt="Question image" data-auth-src="${escapeHtml(q.image_url)}">` : ""}
        <div class="question-options" style="${q.image_url ? "margin-top:10px;" : ""}">
          ${opts
            .map(
              (o) => `
              <div class="question-option ${q.correct_option === o.key ? "is-correct" : ""}">
                <div>
                  <strong>${o.key}:</strong> ${o.val ? escapeHtml(o.val) : `<span class="text-muted">(image only)</span>`}
                  ${q.correct_option === o.key ? "&#10003;" : ""}
                </div>
                ${o.img ? `<img class="q-img-thumb q-img-thumb--option" alt="Option ${o.key} image" data-auth-src="${escapeHtml(o.img)}">` : ""}
              </div>`
            )
            .join("")}
        </div>
      </article>`;
    })
    .join("");

  hydrateCardImages(listEl);

  listEl.querySelectorAll("[data-edit-q]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.getAttribute("data-edit-q"));
      const q = items.find((x) => x.id === id);
      if (q) openQuestionModal(q);
    });
  });

  listEl.querySelectorAll("[data-delete-q]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.getAttribute("data-delete-q"));
      const ok = await confirmDialog({
        title: "Delete question?",
        message: "This question will be permanently removed from the exam.",
        confirmLabel: "Delete",
        cancelLabel: "Cancel",
      });
      if (!ok) return;
      try {
        await apiRequest(`/api/tutor/questions/${id}${buildQuery({ account_id: accountId })}`, {
          method: "DELETE",
        });
        showToast("Question deleted.", "success");
        await loadQuestions();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

function openQuestionModal(q = null) {
  const isEdit = Boolean(q);
  const currentType = q?.type || "MULTIPLE_CHOICE";
  const imageSlots = ["question", "a", "b", "c", "d"];
  const existingUrls = {
    question: q?.image_url || null,
    a: q?.option_a_image_url || null,
    b: q?.option_b_image_url || null,
    c: q?.option_c_image_url || null,
    d: q?.option_d_image_url || null,
  };
  const pendingFiles = { question: null, a: null, b: null, c: null, d: null };
  const removedSlots = { question: false, a: false, b: false, c: false, d: false };
  const modalBlobUrls = [];

  const cleanupModalBlobs = () => {
    modalBlobUrls.forEach((u) => URL.revokeObjectURL(u));
    modalBlobUrls.length = 0;
  };

  const hasImageForSlot = (slot) => {
    if (pendingFiles[slot]) return true;
    if (removedSlots[slot]) return false;
    return Boolean(existingUrls[slot]);
  };

  const modal = openModal({
    title: isEdit ? "Edit Question" : "Add Question",
    size: "lg",
    bodyHtml: `
      <form id="form-question">
        <div class="form-grid">
          <div class="field">
            <label class="field__label" for="q-type">Type</label>
            <select class="select" id="q-type">
              <option value="MULTIPLE_CHOICE" ${currentType === "MULTIPLE_CHOICE" ? "selected" : ""}>Multiple Choice</option>
              <option value="TRUE_FALSE" ${currentType === "TRUE_FALSE" ? "selected" : ""}>True / False</option>
            </select>
          </div>
          <div class="field">
            <label class="field__label" for="q-marks">Marks</label>
            <input class="input" id="q-marks" type="number" min="0.5" step="0.5" value="${escapeHtml(q?.marks ?? 1)}" required>
          </div>
        </div>
        <div class="field">
          <label class="field__label" for="q-text">Question Text</label>
          <textarea class="textarea" id="q-text" rows="3" placeholder="Enter question text..." required>${escapeHtml(q?.text || "")}</textarea>
          ${buildImageEditorHtml("question", "Question")}
        </div>
        <div class="form-grid" id="q-options-grid">
          <div class="field">
            <label class="field__label" for="q-opt-a">Option A (text, image, or both)</label>
            <input class="input" id="q-opt-a" type="text" value="${escapeHtml(q?.option_a ?? (currentType === "TRUE_FALSE" ? "True" : ""))}">
            ${buildImageEditorHtml("a", "Option A")}
          </div>
          <div class="field">
            <label class="field__label" for="q-opt-b">Option B (text, image, or both)</label>
            <input class="input" id="q-opt-b" type="text" value="${escapeHtml(q?.option_b ?? (currentType === "TRUE_FALSE" ? "False" : ""))}">
            ${buildImageEditorHtml("b", "Option B")}
          </div>
          <div class="field" data-mc-only>
            <label class="field__label" for="q-opt-c">Option C (optional)</label>
            <input class="input" id="q-opt-c" type="text" value="${escapeHtml(q?.option_c || "")}">
            ${buildImageEditorHtml("c", "Option C")}
          </div>
          <div class="field" data-mc-only>
            <label class="field__label" for="q-opt-d">Option D (optional)</label>
            <input class="input" id="q-opt-d" type="text" value="${escapeHtml(q?.option_d || "")}">
            ${buildImageEditorHtml("d", "Option D")}
          </div>
        </div>
        <div class="field">
          <label class="field__label" for="q-correct">Correct Answer</label>
          <select class="select" id="q-correct">
            <option value="A" ${(q?.correct_option || "A") === "A" ? "selected" : ""}>A</option>
            <option value="B" ${q?.correct_option === "B" ? "selected" : ""}>B</option>
            <option value="C" ${q?.correct_option === "C" ? "selected" : ""}>C</option>
            <option value="D" ${q?.correct_option === "D" ? "selected" : ""}>D</option>
          </select>
        </div>
      </form>
    `,
    buttons: [
      {
        label: "Cancel",
        className: "btn--outline",
        onClick: ({ close }) => {
          cleanupModalBlobs();
          close();
        },
      },
      {
        label: isEdit ? "Save Changes" : "Add Question",
        className: "btn--primary",
        onClick: async ({ close, errorEl, buttonEl }) => {
          const type = document.getElementById("q-type").value;
          const optA = document.getElementById("q-opt-a").value.trim();
          const optB = document.getElementById("q-opt-b").value.trim();
          const optC = type === "TRUE_FALSE" ? "" : document.getElementById("q-opt-c").value.trim();
          const optD = type === "TRUE_FALSE" ? "" : document.getElementById("q-opt-d").value.trim();
          const correctOption = document.getElementById("q-correct").value;

          const payload = {
            type,
            text: document.getElementById("q-text").value.trim(),
            option_a: optA,
            option_b: optB,
            option_c: type === "TRUE_FALSE" ? null : optC || null,
            option_d: type === "TRUE_FALSE" ? null : optD || null,
            correct_option: correctOption,
            marks: Number(document.getElementById("q-marks").value),
          };
          if (!payload.text) {
            setAlert(errorEl, "Question text is required.", "error");
            return;
          }
          if (type === "MULTIPLE_CHOICE") {
            if (!optA && !hasImageForSlot("a")) {
              setAlert(errorEl, "Option A needs text or an image.", "error");
              return;
            }
            if (!optB && !hasImageForSlot("b")) {
              setAlert(errorEl, "Option B needs text or an image.", "error");
              return;
            }
            if (correctOption === "C" && !optC && !hasImageForSlot("c")) {
              setAlert(errorEl, "Option C is the correct answer, so it needs text or an image.", "error");
              return;
            }
            if (correctOption === "D" && !optD && !hasImageForSlot("d")) {
              setAlert(errorEl, "Option D is the correct answer, so it needs text or an image.", "error");
              return;
            }
          }

          buttonEl.disabled = true;
          try {
            let targetQuestionId = q?.id;
            if (isEdit) {
              // Upload new images BEFORE clearing text-only checks if an option is switching to image-only.
              for (const slot of imageSlots) {
                if (type === "TRUE_FALSE" && (slot === "c" || slot === "d")) continue;
                if (pendingFiles[slot]) {
                  const fd = new FormData();
                  fd.append("file", pendingFiles[slot]);
                  await apiRequest(
                    `/api/tutor/questions/${targetQuestionId}/images/${slot}${buildQuery({ account_id: accountId })}`,
                    { method: "POST", body: fd }
                  );
                }
              }
              await apiRequest(`/api/tutor/questions/${targetQuestionId}${buildQuery({ account_id: accountId })}`, {
                method: "PUT",
                body: payload,
              });
              for (const slot of imageSlots) {
                if (removedSlots[slot] && !pendingFiles[slot] && existingUrls[slot]) {
                  await apiRequest(
                    `/api/tutor/questions/${targetQuestionId}/images/${slot}${buildQuery({ account_id: accountId })}`,
                    { method: "DELETE" }
                  );
                }
              }
              showToast("Question updated.", "success");
            } else {
              // For brand new questions that have image-only options, send a placeholder space
              // only if needed, then immediately upload images and update to clean empty text.
              const tempPayload = { ...payload };
              const imageOnlySlots = [];
              if (type === "MULTIPLE_CHOICE") {
                for (const key of ["a", "b"]) {
                  if (!tempPayload[`option_${key}`] && pendingFiles[key]) {
                    tempPayload[`option_${key}`] = "(image)";
                    imageOnlySlots.push(key);
                  }
                }
                if (correctOption === "C" && !tempPayload.option_c && pendingFiles.c) {
                  tempPayload.option_c = "(image)";
                  imageOnlySlots.push("c");
                }
                if (correctOption === "D" && !tempPayload.option_d && pendingFiles.d) {
                  tempPayload.option_d = "(image)";
                  imageOnlySlots.push("d");
                }
              }

              const created = await apiRequest(
                `/api/tutor/exams/${examId}/questions${buildQuery({ account_id: accountId })}`,
                { method: "POST", body: tempPayload }
              );
              targetQuestionId = created.id;

              for (const slot of imageSlots) {
                if (type === "TRUE_FALSE" && (slot === "c" || slot === "d")) continue;
                if (pendingFiles[slot]) {
                  const fd = new FormData();
                  fd.append("file", pendingFiles[slot]);
                  await apiRequest(
                    `/api/tutor/questions/${targetQuestionId}/images/${slot}${buildQuery({ account_id: accountId })}`,
                    { method: "POST", body: fd }
                  );
                }
              }

              if (imageOnlySlots.length > 0) {
                await apiRequest(
                  `/api/tutor/questions/${targetQuestionId}${buildQuery({ account_id: accountId })}`,
                  { method: "PUT", body: payload }
                );
              }
              showToast("Question added.", "success");
            }
            cleanupModalBlobs();
            close();
            await loadQuestions();
          } catch (err) {
            setAlert(errorEl, err.message, "error");
          } finally {
            buttonEl.disabled = false;
          }
        },
      },
    ],
  });

  const syncSlotUi = (slot, objectUrl = null) => {
    const previewWrap = modal.bodyEl.querySelector(`[data-img-preview="${slot}"]`);
    const imgEl = modal.bodyEl.querySelector(`[data-img-el="${slot}"]`);
    const pickBtn = modal.bodyEl.querySelector(`[data-img-pick="${slot}"]`);
    const removeBtn = modal.bodyEl.querySelector(`[data-img-remove="${slot}"]`);
    const hasImg = hasImageForSlot(slot);

    if (hasImg) {
      if (objectUrl) imgEl.src = objectUrl;
      previewWrap.classList.remove("hidden");
      removeBtn.classList.remove("hidden");
      pickBtn.textContent = "Replace Image";
    } else {
      imgEl.removeAttribute("src");
      previewWrap.classList.add("hidden");
      removeBtn.classList.add("hidden");
      pickBtn.textContent = "Upload Image";
    }
  };

  imageSlots.forEach((slot) => {
    const input = modal.bodyEl.querySelector(`[data-img-input="${slot}"]`);
    const pickBtn = modal.bodyEl.querySelector(`[data-img-pick="${slot}"]`);
    const removeBtn = modal.bodyEl.querySelector(`[data-img-remove="${slot}"]`);

    pickBtn.addEventListener("click", () => input.click());
    input.addEventListener("change", () => {
      const file = input.files?.[0];
      if (!file) return;
      const errMsg = validateClientImageFile(file);
      if (errMsg) {
        input.value = "";
        showToast(errMsg, "error");
        return;
      }
      pendingFiles[slot] = file;
      removedSlots[slot] = false;
      const objUrl = URL.createObjectURL(file);
      modalBlobUrls.push(objUrl);
      syncSlotUi(slot, objUrl);
    });
    removeBtn.addEventListener("click", () => {
      pendingFiles[slot] = null;
      removedSlots[slot] = true;
      input.value = "";
      syncSlotUi(slot);
    });

    if (existingUrls[slot]) {
      fetchAuthImageObjectUrl(existingUrls[slot])
        .then((objUrl) => {
          if (objUrl && !removedSlots[slot] && !pendingFiles[slot]) {
            modalBlobUrls.push(objUrl);
            syncSlotUi(slot, objUrl);
          }
        })
        .catch(() => {});
    }
  });

  const typeSelect = modal.bodyEl.querySelector("#q-type");
  const syncTypeUi = () => {
    const isTf = typeSelect.value === "TRUE_FALSE";
    modal.bodyEl.querySelectorAll("[data-mc-only]").forEach((el) => el.classList.toggle("hidden", isTf));
    const corrSel = modal.bodyEl.querySelector("#q-correct");
    Array.from(corrSel.options).forEach((opt) => {
      if (opt.value === "C" || opt.value === "D") opt.disabled = isTf;
    });
    if (isTf && (corrSel.value === "C" || corrSel.value === "D")) corrSel.value = "A";
    if (isTf) {
      const a = modal.bodyEl.querySelector("#q-opt-a");
      const b = modal.bodyEl.querySelector("#q-opt-b");
      if (!a.value.trim()) a.value = "True";
      if (!b.value.trim()) b.value = "False";
    }
  };
  typeSelect.addEventListener("change", syncTypeUi);
  syncTypeUi();
}

function openUploadModal(kind) {
  const isExcel = kind === "excel";
  openModal({
    title: isExcel ? "Upload Questions (Excel)" : "Upload Questions (TXT)",
    subtitle: isExcel
      ? "Required columns: Question Text, Type, Option A, Option B, Option C, Option D, Correct Answer, Marks."
      : "Upload a UTF-8 .txt file with blocks separated by a blank line.",
    bodyHtml: `
      <div class="field">
        <label class="field__label" for="q-upload-file">Choose ${isExcel ? ".xlsx" : ".txt"} file</label>
        <input class="input" id="q-upload-file" type="file" accept="${isExcel ? ".xlsx" : ".txt"}" required>
      </div>
      ${isExcel ? "" : `<div class="code-sample">${escapeHtml(TXT_SAMPLE)}</div>`}
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline", onClick: ({ close }) => close() },
      {
        label: "Upload",
        className: "btn--primary",
        onClick: async ({ close, errorEl, buttonEl }) => {
          const input = document.getElementById("q-upload-file");
          const file = input.files?.[0];
          if (!file) {
            setAlert(errorEl, "Please choose a file to upload.", "error");
            return;
          }
          const fd = new FormData();
          fd.append("file", file);
          const endpoint = isExcel ? "upload-excel" : "upload-txt";
          buttonEl.disabled = true;
          try {
            const res = await apiRequest(
              `/api/tutor/exams/${examId}/questions/${endpoint}${buildQuery({ account_id: accountId })}`,
              { method: "POST", body: fd }
            );
            showToast(`Added ${res.created} question(s).`, "success");
            close();
            await loadQuestions();
          } catch (err) {
            setAlert(errorEl, err.message, "error");
          } finally {
            buttonEl.disabled = false;
          }
        },
      },
    ],
  });
}

function openBulkCreateModal() {
  openModal({
    title: "Bulk Create Questions",
    subtitle: "Paste question blocks separated by a blank line.",
    size: "lg",
    bodyHtml: `
      <div class="code-sample">${escapeHtml(TXT_SAMPLE)}</div>
      <div class="field">
        <label class="field__label" for="bulk-q-text">Questions</label>
        <textarea class="textarea" id="bulk-q-text" rows="10" placeholder="Paste question blocks here..."></textarea>
      </div>
    `,
    buttons: [
      { label: "Cancel", className: "btn--outline", onClick: ({ close }) => close() },
      {
        label: "Create Questions",
        className: "btn--primary",
        onClick: async ({ close, errorEl, buttonEl }) => {
          const text = document.getElementById("bulk-q-text").value.trim();
          if (!text) {
            setAlert(errorEl, "Please paste at least one question block.", "error");
            return;
          }
          buttonEl.disabled = true;
          try {
            const res = await apiRequest(
              `/api/tutor/exams/${examId}/questions/bulk${buildQuery({ account_id: accountId })}`,
              { method: "POST", body: { text } }
            );
            showToast(`Created ${res.created} question(s).`, "success");
            close();
            await loadQuestions();
          } catch (err) {
            setAlert(errorEl, err.message, "error");
          } finally {
            buttonEl.disabled = false;
          }
        },
      },
    ],
  });
}

async function loadQuestions() {
  const alertEl = document.getElementById("questions-alert");
  setAlert(alertEl, "");
  try {
    const data = await apiRequest(
      `/api/tutor/exams/${examId}/questions${buildQuery({ account_id: accountId })}`
    );
    renderQuestions(data);
  } catch (err) {
    setAlert(alertEl, err.message, "error");
  }
}

async function init() {
  const shell = await initTutorShell({
    active: "exams",
    title: "Questions",
    subtitle: "Add, edit, or import questions for this exam",
  });
  if (!shell) return;

  const backBtn = document.getElementById("btn-back-exams");
  backBtn.href = tutorUrl("/tutor/exams.html", {
    account_id: accountId,
    course_id: courseId,
    semester_id: semesterId,
  });

  if (!examId) {
    setAlert(document.getElementById("questions-alert"), "Missing exam ID. Please open Questions from the Exams page.", "error");
    document.getElementById("questions-list").innerHTML = "";
    return;
  }

  try {
    const dash = await apiRequest(`/api/tutor/dashboard${buildQuery({ semester_id: semesterId, account_id: accountId })}`);
    renderAdditionalRoleBanner(dash.working_as);
  } catch (_err) {
    // Non-fatal for banner.
  }

  try {
    const examsRes = await apiRequest(
      `/api/tutor/exams${buildQuery({ course_id: courseId, semester_id: semesterId, account_id: accountId })}`
    );
    const exam = (examsRes.items || []).find((e) => e.id === examId);
    if (exam) {
      document.getElementById("questions-exam-title").textContent = `${exam.course_code} \u2014 ${exam.title}`;
    }
  } catch (_err) {
    // Non-fatal for header label.
  }

  document.getElementById("btn-refresh-questions").addEventListener("click", loadQuestions);
  document.getElementById("btn-add-question").addEventListener("click", () => openQuestionModal(null));
  document.getElementById("btn-upload-excel").addEventListener("click", () => openUploadModal("excel"));
  document.getElementById("btn-upload-txt").addEventListener("click", () => openUploadModal("txt"));
  document.getElementById("btn-bulk-create").addEventListener("click", openBulkCreateModal);
  document.getElementById("btn-download-q-template").addEventListener("click", async () => {
    try {
      await apiDownload("/api/tutor/questions/template.xlsx", "questions_template.xlsx");
      showToast("Template downloaded.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  await loadQuestions();
}

init();
