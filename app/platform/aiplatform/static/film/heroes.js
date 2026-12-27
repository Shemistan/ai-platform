// Библиотека общая для всех фильмов. Первый ракурс — основа для следующих.
import { api, chip, confirmAction, fill, h, icon, reconcile, toast } from "/ui.js";
import { button, field, formDialog, uploadButton } from "./forms.js";

const API = "/api/film/heroes";

function heroForm(config, save, hero = {}) {
  const name = h("input", { type: "text", required: true, value: hero.name || "" });
  const description = h("textarea", { rows: 3, value: hero.description || "" });
  const engines = config.engines;
  const saved = hero.voice || {};
  const wanted = saved.engine || config.default_engine;
  const pick = engines.find((e) => e.id === wanted && (hero.id || !e.problem)) || engines.find((e) => !e.problem) || engines[0];
  const engine = h("select", { required: true }, engines.map((e) =>
    h("option", { value: e.id, selected: pick === e }, e.problem ? `${e.label} — недоступен` : e.label)));
  const voice = h("select", { required: true });
  const speed = h("input", { type: "number", min: 0.7, max: 2, step: 0.01 });
  const speedField = field("Скорость", speed);
  const note = h("p", { class: "hint" });

  function voices() {
    const e = engines.find((item) => item.id === engine.value);
    if (!e) {
      note.textContent = "Включи движок озвучки в настройках.";
      speedField.hidden = true;
      return;
    }
    const same = saved.engine === e.id;
    const selected = same && e.voices.includes(saved.voice) ? saved.voice : e.default_voice;
    fill(voice, e.voices.map((v) => h("option", { value: v, selected: v === selected }, v)));
    speedField.hidden = speed.disabled = !e.speed;
    speed.value = (same ? saved.speed : e.default_speed) ?? "";
    speed.placeholder = "По умолчанию";
    note.textContent = e.problem || e.note || "";
  }

  engine.addEventListener("change", voices);
  voices();
  formDialog(hero.id ? "Изменить героя" : "Новый герой", hero.id ? "Сохранить" : "Создать героя", [
    field("Имя", name), field("Внешность", description),
    h("div", { class: "settings" }, field("Движок", engine), field("Голос", voice), speedField), note,
  ], () => save(hero.id ? `/${hero.id}` : "", {
    name: name.value, description: description.value,
    voice: { engine: engine.value, voice: voice.value, speed: speed.disabled || !speed.value ? null : Number(speed.value) },
  }));
}

export function heroLibrary(config, queue) {
  const list = h("div", { class: "side" });
  const create = button([icon("plus"), "Создать героя"], () => heroForm(config, save), "primary");
  const node = h("div", { class: "side" }, h("section", { class: "panel job" },
    h("div", { class: "card-head" }, h("h2", {}, "Герои"), create), queue.node), list);
  let heroes = [];

  async function save(path, data = {}) {
    await api("POST", API + path, data);
    queue.refresh();
  }

  function card(hero, pending) {
    const base = `/${hero.id}/images`;
    const voice = hero.voice;
    const engine = config.engines.find((e) => e.id === voice.engine);
    async function remove() {
      if (!await confirmAction({ title: `Удалить героя «${hero.name}»?`, body: "Все ракурсы героя будут удалены.",
        confirmLabel: "Удалить", danger: true })) return;
      try {
        await save(`/${hero.id}/delete`);
      } catch (err) {
        toast(err.message, "danger");
      }
    }
    function generate() {
      const prompt = h("textarea", { rows: 4, required: true, value: hero.images.length ? "" : hero.description });
      formDialog("Сгенерировать картинку", "Сгенерировать", [
        field(hero.images.length ? "Как изменить главную картинку" : "Описание картинки", prompt),
      ], () => save(`${base}/generate`, { prompt: prompt.value.trim() }));
    }
    function angle(image, i) {
      const path = `${base}/${image.id}`;
      return h("article", { class: "card" },
        h("img", { class: "angle", src: image.url, alt: `${hero.name}, ракурс ${i + 1}`, loading: "lazy" }),
        h("div", { class: "toolbar" },
          i ? button("Сделать главной", () => save(`${path}/main`)) : chip("Главная", "info"),
          button("Удалить", async () => {
            if (await confirmAction({ title: "Удалить картинку?", confirmLabel: "Удалить", danger: true })) await save(`${path}/delete`);
          }, "link btn--danger")));
    }
    return h("section", { class: "panel job" },
      h("div", { class: "card-head" }, h("h2", {}, hero.name), h("div", { class: "toolbar" },
        button("Изменить героя", () => heroForm(config, save, hero)), button("Удалить героя", remove, "link btn--danger"))),
      hero.description && h("p", { class: "job-text" }, hero.description),
      h("p", { class: "muted small" }, [engine?.label || voice.engine, voice.voice, voice.speed && `×${voice.speed}`].filter(Boolean).join(" · ")),
      hero.images.length ? h("div", { class: "album-grid" }, hero.images.map(angle)) :
        h("p", { class: "hint" }, "Загрузи или сгенерируй первую картинку героя. Она станет главной."),
      h("div", { class: "toolbar" }, uploadButton("Загрузить картинку", config, (data) => save(base, data)),
        button("Сгенерировать картинку", generate, "secondary"), pending && chip("В очереди", "info")));
  }

  function show(data, items) {
    heroes = data.heroes;
    reconcile(list, heroes.length ? heroes.map((hero) => {
      const pending = items.some((i) => i.hero_id === hero.id);
      return { key: hero.id, sig: JSON.stringify([hero, pending]), build: () => card(hero, pending) };
    }) : [{ key: "empty", sig: "", build: () => h("p", { class: "empty" }, "Создай героя, задай внешность и выбери голос для реплик.") }]);
  }

  return { node, show, name: (id) => heroes.find((hero) => hero.id === id)?.name };
}
