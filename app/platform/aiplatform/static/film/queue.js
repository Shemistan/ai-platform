// Общая очередь доступна в редакторе и в библиотеке героев.
import { api, confirmAction, countLabel, h, jobProgress, reconcile, seconds, statusChip } from "/ui.js";
import { button } from "./forms.js";
import { move } from "./timeline.js";

const API = "/api/film";
export const KINDS = { line: "Реплика", frame: "Кадр", take: "Дубль", retake: "Доработка" };
export const active = (item) => item.status === "queued" || item.status === "running";
export const queuedIds = (items) => items.filter((item) => item.status === "queued").map((item) => item.id);
export const shouldPoll = (all, own, open, rendering) => Boolean(rendering) || (open ? all : own).some(active);

export function queueLabel(item, heroName, shotNumber) {
  if (item.hero_id) return heroName || "Герой";
  const title = item.project_title || "Фильм удалён";
  if (shotNumber == null) return title;
  return `${title} · ${shotNumber ? `Шот ${shotNumber}` : "Шот удалён"}`;
}

// Пауза, очистка и ETA относятся ко всей очереди, а не только к открытому фильму.
export function queuePanel(refresh) {
  const summary = h("summary");
  const list = h("div", { class: "list queue-list" });
  const pause = button("Пауза", () => change(paused ? "resume" : "pause"));
  const clear = button("Очистить очередь", async () => {
    if (await confirmAction({
      title: "Очистить общую очередь?", confirmLabel: "Очистить", danger: true,
      body: "Ожидающие задачи всех фильмов и героев будут сняты. Задача в работе продолжится.",
    })) await change("clear");
  }, "link btn--danger");
  const details = h("details", { class: "disclosure grow", ontoggle: () => details.open && refresh() },
    summary, list, h("div", { class: "toolbar mt-2" }, clear));
  const node = h("div", { class: "toolbar queue" }, details, pause);
  let paused = false, order = [];

  async function change(action, body = {}) {
    try {
      await api("POST", `${API}/queue/${action}`, body);
    } finally {
      refresh();
    }
  }

  function update(data, label) {
    paused = data.paused;
    pause.textContent = paused ? "Продолжить" : "Пауза";
    const pending = data.items.filter(active);
    order = queuedIds(pending);
    const eta = data.eta_s == null ? "время уточняется" : `осталось около ${seconds(data.eta_s)}`;
    const failed = data.items.filter((i) => i.status === "failed").length;
    summary.textContent = ["Общая очередь", countLabel(pending.length, "задача", "задачи", "задач"),
      paused && "пауза", pending.length > 0 && eta, failed > 0 && `ошибок ${failed}`].filter(Boolean).join(" · ");
    clear.disabled = !data.items.length;
    const items = [...pending, ...data.items.filter((i) => !active(i)).reverse()];
    reconcile(list, items.length ? items.map((item) => {
      const name = `${label(item)} · ${KINDS[item.kind]}`;
      const index = item.status === "queued" ? order.indexOf(item.id) : -1;
      const last = index === order.length - 1;
      const shift = (delta) => change("reorder", { order: move(order, item.id, index + delta) });
      return {
        key: item.id, sig: JSON.stringify([name, item.status, item.progress, item.error, item.waiting, item.note, index, last]),
        build: () => h("div", { class: "card" },
          h("div", { class: "toolbar" }, h("span", { class: "grow" }, name), statusChip(item.status),
            index >= 0 && button("Вверх", () => shift(-1), "ghost", index === 0),
            index >= 0 && button("Вниз", () => shift(1), "ghost", last),
            active(item) && button("Отменить", () => change(`${item.id}/cancel`), "link btn--danger")),
          item.status === "running" && item.progress && jobProgress(item),
          (item.waiting || item.note) && h("p", { class: "hint" }, item.waiting || item.note),
          item.error && h("p", { class: "job-error" }, item.error)),
      };
    }) : [{ key: "empty", sig: "", build: () => h("p", { class: "hint" }, "Задач пока нет.") }]);
  }
  return { node, refresh, update, get open() { return details.open; } };
}
