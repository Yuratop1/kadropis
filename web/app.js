"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("lesson-form");
const budget = form.elements.namedItem("budget");
const mode = form.elements.namedItem("mode");
const videoDrop = byId("video-drop");
const video = byId("lesson-video");
const sections = byId("sections");
const formatButtons = [...document.querySelectorAll("[data-export]")];
const fileFields = ["video", "subtitles", "material"];
const budgetRules = {
  slides: (budget.dataset.budgetSlides || "1,100,1,3").split(",").map(Number),
  words: (budget.dataset.budgetWords || "1,20000,1,300").split(",").map(Number),
};
const editedBudgets = {};
const stepNames = { upload: "Новый урок", progress: "Обработка", editor: "Редактор" };
const draftStorageKey = "kadropis.lesson-draft.v1";

let activeMode = mode.value;
let job = null;
let draft = readDraft();
let exporting = false;
let submitting = false;
let dragDepth = 0;

function readDraft() {
  try {
    const saved = JSON.parse(localStorage.getItem(draftStorageKey));
    if (typeof saved?.id === "string" && saved.id && saved.variants && typeof saved.variants === "object") {
      return saved;
    }
  } catch {
    // Storage can be blocked or contain data from a damaged browser session.
  }
  return null;
}

function writeDraft(next) {
  draft = next;
  try {
    if (next) localStorage.setItem(draftStorageKey, JSON.stringify(next));
    else localStorage.removeItem(draftStorageKey);
  } catch {
    // Editing and downloading still work with browser storage unavailable.
  }
}

function draftVariant(result) {
  return `${result.mode}:${result.budget}`;
}

function showScreen(step, moveFocus = true) {
  for (const name of Object.keys(stepNames)) {
    byId(`${name}-screen`).hidden = name !== step;
  }
  for (const item of document.querySelectorAll("[data-step]")) {
    if (item.dataset.step === step) {
      item.setAttribute("aria-current", "step");
    } else {
      item.removeAttribute("aria-current");
    }
  }
  if (moveFocus) byId(`${step}-title`)?.focus();
}

function setMessage(id, message) {
  const element = byId(id);
  element.textContent = message;
  element.hidden = !message;
}

function syncBudgetButtons() {
  const [min, max] = budgetRules[activeMode];
  byId("budget-minus").disabled = budget.valueAsNumber <= min;
  byId("budget-plus").disabled = budget.valueAsNumber >= max;
  updateUploadPreset();
}

function updateUploadPreset() {
  const language = byId("language");
  const caption = language.value === "auto" ? "Язык автоматически" : language.selectedOptions[0].textContent;
  const unit = activeMode === "slides" ? "слайдов" : "слов";
  byId("upload-preset").textContent = budget.value ? `${caption} · до ${budget.value} ${unit}` : caption;
}

function setBudgetMode(selectedMode) {
  const [min, max, , initial] = budgetRules[selectedMode];
  activeMode = selectedMode;
  budget.min = min;
  budget.max = max;
  budget.step = 1;
  budget.value = editedBudgets[selectedMode] ?? initial;
  byId("budget-label").textContent = selectedMode === "slides" ? "Максимум слайдов" : "Максимум слов";
  syncBudgetButtons();
}

function adjustBudget(direction) {
  const [min, max, increment, initial] = budgetRules[activeMode];
  const current = Number.isInteger(budget.valueAsNumber) ? budget.valueAsNumber : initial;
  budget.value = Math.min(max, Math.max(min, current + direction * increment));
  syncBudgetButtons();
}

function updateFile(name) {
  const field = byId(name);
  const filename = byId(`${name}-filename`);
  const file = field.files[0];
  filename.textContent = file ? file.name : (filename.dataset.empty ?? "");
  const clear = document.querySelector(`[data-clear-file="${name}"]`);
  if (clear) clear.hidden = !file;
  if (name === "video") videoDrop.classList.toggle("has-file", Boolean(file));
  if (name === "subtitles") {
    byId("transcript-hint").textContent = file
      ? "Для расшифровки будут использованы субтитры."
      : "Для видео без субтитров нужна разовая настройка распознавания. Инструкция в «Справке».";
  }
}

function serverError(data, fallback) {
  return typeof data?.error === "string" && data.error.trim() ? data.error : fallback;
}

async function request(url, options, fallback) {
  try {
    return await fetch(url, options);
  } catch {
    throw new Error(fallback);
  }
}

async function requestJSON(url, options, fallback) {
  const response = await request(url, options, fallback);
  const data = await response.json().catch(() => null);
  if (!response.ok || !data || data.error) {
    const error = new Error(serverError(data, fallback));
    error.status = response.status;
    throw error;
  }
  return data;
}

function setProgress(message, value, record = true) {
  const bar = byId("progress-bar");
  const history = byId("progress-history");
  if (value === null) {
    bar.removeAttribute("value");
    byId("progress-value").textContent = "—";
  } else {
    bar.value = value;
    byId("progress-value").textContent = `${value}%`;
  }
  if (byId("progress-message").textContent !== message) {
    byId("progress-message").textContent = message;
  }
  const last = history.lastElementChild;
  if (!record || value === null || last?.textContent === message) return;
  const phase = message.replace(/:\s*\d+\s*\/\s*\d+\s*$/, "");
  if (last?.dataset.phase === phase) {
    last.textContent = message;
  } else {
    const row = makeElement("li", "", message);
    row.dataset.phase = phase;
    history.append(row);
  }
}

async function pollJob(id) {
  const messages = {
    queued: "Задание в очереди",
    running: "Обработка урока",
    ready: "Материал готов",
    error: "Обработка остановлена",
  };
  while (true) {
    const result = await requestJSON(`/api/jobs/${encodeURIComponent(id)}`, { cache: "no-store" },
      "Не удалось получить состояние задания. Проверьте, запущено ли приложение.");
    if (!Object.hasOwn(messages, result.status)
      || typeof result.progress !== "number" || !Number.isFinite(result.progress)) {
      throw new Error("Сервер прислал неверное состояние задания.");
    }
    const message = result.message || messages[result.status];
    setProgress(message, Math.min(100, Math.max(0, result.progress)), result.status !== "error");
    byId("progress-screen").dataset.status = result.status;
    if (result.status === "ready") return result;
    if (result.status === "error") {
      writeDraft(null);
      throw new Error(message);
    }
    await new Promise((resolve) => window.setTimeout(resolve, 700));
  }
}

function showProgressError(error) {
  byId("progress-screen").dataset.status = "error";
  byId("progress-message").textContent = error.message;
  const bar = byId("progress-bar");
  if (!bar.hasAttribute("value")) bar.value = 0;
  byId("retry-button").hidden = false;
  byId("retry-button").focus();
}

async function openJob(id) {
  try {
    renderEditor(await pollJob(id));
  } catch (error) {
    if (error.status === 404) {
      writeDraft(null);
      setMessage("form-error", "Сохранённый урок больше недоступен. Начните новый урок.");
      showScreen("upload");
      return;
    }
    showProgressError(error);
  }
}

async function submitLesson(demo) {
  if (submitting) return;
  setMessage("form-error", "");
  const [min, max] = budgetRules[activeMode];
  if (!Number.isInteger(budget.valueAsNumber) || budget.valueAsNumber < min || budget.valueAsNumber > max) {
    setMessage("form-error", `Введите целое число от ${min} до ${max}.`);
    byId("upload-options").open = true;
    budget.focus();
    return;
  }
  if (!demo && !byId("video").files.length) {
    setMessage("form-error", "Выберите видео для обработки.");
    byId("video").focus();
    return;
  }
  const material = byId("material").files[0];
  if (!demo && material && !/\.txt$/i.test(material.name)) {
    setMessage("form-error", "Выберите заметки в формате TXT.");
    byId("upload-options").open = true;
    byId("material").focus();
    return;
  }

  const data = new FormData(form);
  if (demo) data.set("demo", "1");
  for (const name of fileFields) {
    if (demo || !byId(name).files.length) data.delete(name);
  }

  submitting = true;
  byId("start-button").disabled = true;
  byId("demo-button").disabled = true;
  byId("progress-history").replaceChildren();
  byId("progress-screen").dataset.status = "submitting";
  byId("retry-button").hidden = true;
  setProgress(demo ? "Запускаем демонстрационный урок" : "Отправляем видео и материалы", null);
  showScreen("progress");
  try {
    const { id } = await requestJSON("/api/jobs", { method: "POST", body: data },
      "Не удалось запустить обработку. Проверьте, запущено ли приложение.");
    if (typeof id !== "string" || !id) throw new Error("Сервер не вернул номер задания.");
    writeDraft({ id, variants: {} });
    await openJob(id);
  } catch (error) {
    showProgressError(error);
  } finally {
    submitting = false;
    byId("start-button").disabled = false;
    byId("demo-button").disabled = false;
  }
}

function makeElement(tag, className, content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (content !== undefined) element.textContent = content;
  return element;
}

function localMediaUrl(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  try {
    const url = new URL(value, document.baseURI);
    if (url.origin === location.origin && ["http:", "https:"].includes(url.protocol)) return url.href;
  } catch {
    return null;
  }
  return null;
}

function formatTime(seconds) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) return "—";
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  const remainder = total % 60;
  const clock = `${String(minutes).padStart(hours ? 2 : 1, "0")}:${String(remainder).padStart(2, "0")}`;
  return hours ? `${hours}:${clock}` : clock;
}

function timeControl(label, seconds) {
  if (video.hidden || formatTime(seconds) === "—") return makeElement("span", "section-time", label);
  const button = makeElement("button", "section-time", label);
  button.type = "button";
  button.setAttribute("aria-label", `Перейти к ${label} в видео`);
  button.addEventListener("click", () => {
    video.currentTime = seconds;
    video.focus();
  });
  return button;
}

function addField(container, name, labelText, tag, value, index) {
  const field = makeElement(tag, `section-${name}`);
  field.id = `section-${index}-${name}`;
  field.value = value;
  const label = makeElement("label", "", labelText);
  label.htmlFor = field.id;
  container.append(label, field);
  return field;
}

function sectionCard(section, index) {
  const card = makeElement("article", "section-card");
  const heading = makeElement("div", "section-heading");
  const headingLabel = job.mode === "slides" ? "Слайд" : "Раздел";
  const titleLabel = makeElement("h3", "", `${headingLabel} ${index + 1}`);
  titleLabel.id = `section-${index}-heading`;
  card.setAttribute("aria-labelledby", titleLabel.id);
  heading.append(titleLabel, timeControl(`${formatTime(section.start)}–${formatTime(section.end)}`, section.start));

  const fields = makeElement("div", "section-fields");
  addField(fields, "title", "Заголовок", "input", section.title, index);
  const bullets = addField(fields, "bullets", "Тезисы, каждый на новой строке", "textarea", section.bullets.join("\n"), index);
  bullets.rows = Math.min(9, Math.max(4, section.bullets.length + 1));
  card.append(heading);

  if (section.bullet_sources?.length) {
    const sources = makeElement("details", "section-bullet-sources");
    const summary = makeElement("summary");
    summary.append(makeElement("span", "", "Исходные тезисы"));
    const found = [...new Set(section.bullet_sources.flatMap((source) => source.variables ?? []))];
    if (found.length) {
      summary.append(makeElement("code", "source-variables-overview", found.join(", ")));
    }
    const list = makeElement("ul");
    section.bullet_sources.forEach((source, sourceIndex) => {
      const item = makeElement("li");
      const quote = makeElement("span", "", source.text);
      quote.id = `section-${index}-source-${sourceIndex}`;
      const time = timeControl(`${formatTime(source.start)}–${formatTime(source.end)}`, source.start);
      if (time.tagName === "BUTTON") time.setAttribute("aria-describedby", quote.id);
      item.append(time, quote);
      if (source.variables?.length) {
        const symbols = makeElement("span", "source-variables", "Переменные в реплике ");
        symbols.append(makeElement("code", "", source.variables.join(", ")));
        item.append(symbols);
      }
      list.append(item);
    });
    sources.append(summary, list);
    card.append(sources);
  }
  card.append(fields);

  const frameUrl = localMediaUrl(section.frame?.url);
  if (frameUrl) {
    const frame = makeElement("figure", "section-media");
    const image = makeElement("img");
    image.src = frameUrl;
    image.alt = `Кадр к разделу «${section.title}»`;
    image.loading = "lazy";
    image.addEventListener("error", () => {
      image.hidden = true;
      frame.prepend(makeElement("p", "", "Кадр недоступен"));
    }, { once: true });
    const caption = makeElement("figcaption");
    caption.append("Кадр из урока ", timeControl(formatTime(section.frame.time), section.frame.time));
    frame.append(image, caption);
    card.append(frame);
  }

  if (section.extras.length) {
    const extras = makeElement("div", "section-extras");
    const list = makeElement("ul");
    for (const extra of section.extras) {
      const item = makeElement("li");
      item.append(makeElement("p", "", extra.text), makeElement("p", "extra-source", `Источник · ${extra.source}`));
      list.append(item);
    }
    extras.append(makeElement("h4", "", "Дополнительные пояснения"), list);
    card.append(extras);
  }
  return card;
}

function renderEditor(result) {
  job = result;
  const source = localMediaUrl(job.video_url);
  video.hidden = !source;
  if (source && video.src !== source) video.src = source;
  if (!source) video.removeAttribute("src");

  const warnings = byId("warnings");
  warnings.replaceChildren(...job.warnings.map((warning) => makeElement("li", "", warning)));
  warnings.hidden = !job.warnings.length;
  sections.replaceChildren(...job.sections.map(sectionCard));
  restoreEditorDraft();
  setMessage("export-error", "");
  setSelectionControls(job.mode, job.budget);
  setMessage("reselect-status", "");
  setMessage("reselect-error", "");
  updateLimit();
  showScreen("editor");
}

function editorFields() {
  return [...sections.querySelectorAll(".section-fields")].map((fields) => ({
    title: fields.querySelector(".section-title"),
    bullets: fields.querySelector(".section-bullets"),
  }));
}

function restoreEditorDraft() {
  if (draft?.id !== job.id) return;
  const saved = draft.variants[draftVariant(job)];
  if (!Array.isArray(saved) || saved.length !== job.sections.length || !saved.every((section) => (
    typeof section?.title === "string" && typeof section.bullets === "string"
  ))) return;
  editorFields().forEach(({ title, bullets }, index) => {
    title.value = saved[index].title;
    bullets.value = saved[index].bullets;
  });
}

function editedSections() {
  return editorFields().map(({ title, bullets }) => ({
    title: title.value.trim(),
    bullets: bullets.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean),
  }));
}

function countWords(text) {
  return text.match(/[\p{L}\p{N}]+(?:[-’'][\p{L}\p{N}]+)*/gu)?.length ?? 0;
}

function selectionSize(edited) {
  if (job.mode === "slides") return edited.length;
  return edited.reduce((total, section, index) => {
    const extraText = job.sections[index].extras.map((extra) => extra.text);
    return total + countWords([section.title, ...section.bullets, ...extraText].join(" "));
  }, 0);
}

function updateLimit(edited = editedSections()) {
  const slides = job.mode === "slides";
  const used = selectionSize(edited);
  const overLimit = used > job.budget;
  const incomplete = edited.some(({ title, bullets }) => !title || !bullets.length);
  const status = byId("limit-status");
  const count = `${used} из ${job.budget} ${slides ? "слайдов" : "слов"}`;
  const message = overLimit ? `${count}. Сократите материал для скачивания.`
    : incomplete ? `${count}. Заполните заголовок и хотя бы один тезис в каждом разделе.` : count;
  if (status.textContent !== message) status.textContent = message;
  status.dataset.overLimit = String(overLimit);
  const valid = !overLimit && !incomplete && edited.length > 0;
  for (const button of formatButtons) button.disabled = exporting || byId("reselect-fields").disabled || !valid;
  for (const field of sections.querySelectorAll(".section-title")) {
    field.setAttribute("aria-invalid", String(!field.value.trim()));
  }
  for (const field of sections.querySelectorAll(".section-bullets")) {
    field.setAttribute("aria-invalid", String(!field.value.trim()));
  }
  return valid;
}

function downloadName(response, format) {
  const disposition = response.headers.get("content-disposition") || "";
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
  if (encoded) {
    try {
      return decodeURIComponent(encoded.trim());
    } catch {
      return `urok.${format}`;
    }
  }
  return /filename="([^"]+)"/i.exec(disposition)?.[1]
    || /filename=([^;]+)/i.exec(disposition)?.[1]?.trim() || `urok.${format}`;
}

async function exportLesson(format) {
  if (exporting || byId("reselect-fields").disabled || !job) return;
  const edited = editedSections();
  if (!updateLimit(edited)) return;
  const id = job.id;
  const fallback = "Не удалось скачать файл. Повторите попытку.";
  exporting = true;
  updateLimit(edited);
  setMessage("export-error", "");
  try {
    const response = await request(`/api/jobs/${encodeURIComponent(id)}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ format, sections: edited, selection_revision: job.selection_revision }),
    }, fallback);
    if (!response.ok || response.headers.get("content-type")?.includes("application/json")) {
      throw new Error(serverError(await response.json().catch(() => null), fallback));
    }
    const data = await response.blob();
    if (job?.id !== id) return;
    const url = URL.createObjectURL(data);
    const link = makeElement("a");
    link.href = url;
    link.download = downloadName(response, format);
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    if (job?.id === id) setMessage("export-error", error.message);
  } finally {
    exporting = false;
    if (job) updateLimit();
  }
}

const dialog = byId("help-dialog");
byId("help-open").addEventListener("click", () => dialog.showModal());
byId("help-close").addEventListener("click", () => dialog.close());

form.noValidate = true;
form.addEventListener("submit", (event) => {
  event.preventDefault();
  submitLesson(false);
});
byId("demo-button").addEventListener("click", () => submitLesson(true));
byId("retry-button").addEventListener("click", () => {
  writeDraft(null);
  showScreen("upload");
});
byId("new-lesson").addEventListener("click", () => {
  writeDraft(null);
  job = null;
  video.removeAttribute("src");
  video.load();
  form.reset();
  byId("upload-options").open = false;
  byId("reselect-panel").open = false;
  delete editedBudgets.slides;
  delete editedBudgets.words;
  setBudgetMode(mode.value);
  for (const name of fileFields) updateFile(name);
  showScreen("upload");
});
form.addEventListener("change", (event) => {
  if (event.target.name !== "mode") return;
  editedBudgets[activeMode] = budget.value || undefined;
  setBudgetMode(mode.value);
});
budget.addEventListener("input", syncBudgetButtons);
byId("language").addEventListener("change", updateUploadPreset);
byId("budget-minus").addEventListener("click", () => adjustBudget(-1));
byId("budget-plus").addEventListener("click", () => adjustBudget(1));

for (const name of fileFields) {
  const input = byId(name);
  input.addEventListener("change", () => {
    updateFile(name);
    setMessage("form-error", "");
  });
  document.querySelector(`[data-clear-file="${name}"]`)?.addEventListener("click", () => {
    input.value = "";
    updateFile(name);
    input.focus();
  });
  updateFile(name);
}

videoDrop.addEventListener("dragenter", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  dragDepth += 1;
  videoDrop.classList.add("is-dragging");
});
videoDrop.addEventListener("dragover", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
});
videoDrop.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) videoDrop.classList.remove("is-dragging");
});
videoDrop.addEventListener("drop", (event) => {
  event.preventDefault();
  dragDepth = 0;
  videoDrop.classList.remove("is-dragging");
  if (!event.dataTransfer.files.length) return;
  if (event.dataTransfer.files.length !== 1) {
    setMessage("form-error", "Перетащите один видеофайл.");
    return;
  }
  const input = byId("video");
  input.files = event.dataTransfer.files;
  input.dispatchEvent(new Event("change", { bubbles: true }));
});

sections.addEventListener("input", () => {
  if (!job) return;
  const values = editorFields().map(({ title, bullets }) => ({ title: title.value, bullets: bullets.value }));
  if (draft?.id === job.id) {
    writeDraft({ id: job.id, variants: { ...draft.variants, [draftVariant(job)]: values } });
  }
  updateLimit();
  setMessage("export-error", "");
});
for (const button of formatButtons) {
  button.addEventListener("click", () => exportLesson(button.dataset.export));
}

setBudgetMode(mode.value);
if (draft) {
  setProgress("Восстанавливаем урок", null);
  showScreen("progress", false);
  openJob(draft.id);
} else {
  showScreen("upload", false);
}

function setSelectionControls(unit, limit) {
  const [, max, , fallback] = budgetRules[unit];
  const input = byId("reselect-budget");
  byId("reselect-mode").value = unit;
  input.max = max;
  input.value = limit ?? fallback;
}

function hasSelectionEdits() {
  return editorFields().some(({ title, bullets }, index) => {
    const original = job.sections[index];
    return title.value !== original.title || bullets.value !== original.bullets.join("\n");
  });
}

async function reselectLesson() {
  const controls = byId("reselect-fields");
  if (!job || controls.disabled) return;
  if (exporting) {
    setMessage("reselect-error", "Дождитесь завершения скачивания и повторите отбор.");
    return;
  }
  const previous = job;
  const unit = byId("reselect-mode").value;
  const limit = byId("reselect-budget").valueAsNumber;
  setMessage("reselect-error", "");
  setMessage("reselect-status", "Обновляем отбор…");
  controls.disabled = true;
  sections.inert = true;
  byId("new-lesson").disabled = true;
  updateLimit();
  try {
    const result = await requestJSON(`/api/jobs/${encodeURIComponent(previous.id)}/reselect`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: unit, budget: limit, selection_revision: previous.selection_revision }),
    }, "Не удалось обновить отбор. Повторите попытку.");
    if (job === previous) {
      renderEditor(result);
      setMessage("reselect-status", "Отбор обновлён.");
    }
  } catch (error) {
    if (job === previous) {
      setMessage("reselect-status", "");
      setMessage("reselect-error", error.message);
    }
  } finally {
    controls.disabled = false;
    sections.inert = false;
    byId("new-lesson").disabled = false;
    if (job) updateLimit();
  }
}

byId("reselect-mode").addEventListener("change", (event) => {
  const unit = event.target.value;
  setSelectionControls(unit, unit === job.mode ? job.budget : undefined);
});
for (const button of document.querySelectorAll("[data-resize]")) {
  button.addEventListener("click", () => {
    const unit = byId("reselect-mode").value;
    const input = byId("reselect-budget");
    const [min, max] = budgetRules[unit];
    if (!input.reportValidity()) return;
    let current = input.valueAsNumber;
    if (button.dataset.resize === "shorter") {
      if (unit === job.mode && current === job.budget && job.sections.length) {
        current = Math.min(current, selectionSize(editedSections()));
      }
      input.value = Math.max(min, Math.ceil(current / 2));
    } else {
      input.value = Math.min(max, current * 2);
    }
    byId("reselect-form").requestSubmit();
  });
}
byId("reselect-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!job) return;
  setMessage("reselect-error", "");
  const unit = byId("reselect-mode").value;
  const limit = byId("reselect-budget").valueAsNumber;
  if (unit === job.mode && limit === job.budget) {
    setMessage("reselect-status", "Этот объём уже применяется.");
    return;
  }
  if (hasSelectionEdits()) {
    const confirmation = byId("reselect-confirm");
    confirmation.returnValue = "";
    confirmation.showModal();
  } else {
    reselectLesson();
  }
});
byId("reselect-confirm").addEventListener("close", (event) => {
  if (event.target.returnValue === "continue") reselectLesson();
});
