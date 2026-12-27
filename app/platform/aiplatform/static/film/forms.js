// Общие поля и диалоги вкладки «Фильм».
import { busy, busyClick, h, modal, safe, toast, uploadFile } from "/ui.js";

export const field = (label, input) => h("label", { class: "field" }, h("span", { class: "field-label" }, label), input);
export const check = (label, input) => h("label", { class: "check" }, input, label);
export const button = (label, run, kind = "ghost", disabled = false) =>
  h("button", { type: "button", class: `btn btn--sm btn--${kind}`, disabled, onclick: busyClick(run) }, label);

export function formDialog(title, action, fields, save) {
  const submit = h("button", { type: "submit", class: "btn btn--primary" }, action);
  const error = h("p", { class: "form-error", role: "alert", hidden: true });
  const form = h("form", { class: "field" }, fields, error, h("div", { class: "toolbar toolbar--end" }, submit));
  const { dialog, close } = modal(title, form);
  // Выделение текста может закончиться на подложке. Перехватываем только клик по ней.
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) event.stopImmediatePropagation();
  }, { capture: true });
  form.querySelector("input, textarea, select")?.focus();
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    error.hidden = true;
    busy(submit, save).then(close, (err) => {
      error.textContent = err.message;
      error.hidden = false;
      toast(err.message, "danger");
    });
  });
}

export function uploadButton(label, config, done, kind = "image") {
  const accept = kind === "image" ? ".png,.jpg,.jpeg,.webp" : ".mp3,.wav,.m4a";
  const input = h("input", { type: "file", accept, hidden: true });
  const pick = button(label, () => input.click());
  input.addEventListener("change", safe(async () => {
    const file = input.files[0];
    if (!file) return;
    input.value = "";
    await busy(pick, async () => {
      const { id } = await uploadFile("/api/film/uploads", file, { limit: config.upload_limits[kind] });
      await done(kind === "media" ? { upload_id: id, music_name: file.name } : { upload_id: id });
    });
  }));
  return h("span", {}, input, pick);
}

const pendingEdits = new Set();

export function flushEdits() {
  for (const commit of pendingEdits) commit(true);
}

// Текст сохраняется после паузы и сразу при выходе из поля перед нажатием кнопки.
export function onEdit(input, save) {
  let timer;
  const commit = safe((keepalive = false) => {
    clearTimeout(timer);
    timer = null;
    pendingEdits.delete(commit);
    if (input.reportValidity()) return save(input.value, keepalive);
  });
  if (input.type === "text" || input.tagName === "TEXTAREA") {
    input.addEventListener("input", () => {
      clearTimeout(timer);
      pendingEdits.add(commit);
      timer = setTimeout(commit, 600);
    });
    input.addEventListener("blur", () => {
      if (timer) commit();
    });
  } else input.addEventListener("change", () => commit());
  return input;
}
