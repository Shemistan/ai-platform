// Инспектор одного шота. При опросе меняем результаты, поля остаются на месте.
import { chip, confirmAction, fill, h, icon, modal, reconcile } from "/ui.js";
import { button, check, field, formDialog, onEdit, uploadButton } from "./forms.js";
import { activeTake, frameUrl, lineUrl } from "./player.js";

const number = (value, min, max, step = "any") => h("input", { type: "number", value, min, max, step, required: true });

function retake(take, enqueue) {
  const start = number(0, 0, take.duration_s);
  const end = number(take.duration_s, 0, take.duration_s);
  const prompt = h("textarea", { rows: 4, required: true });
  formDialog(`Доработать кусок дубля №${take.id}`, "Доработать", [
    h("div", { class: "settings" }, field("Начало, с", start), field("Конец, с", end)),
    field("Что изменить", prompt),
  ], () => enqueue("retake", { start_s: Number(start.value), end_s: Number(end.value), prompt: prompt.value }));
}

function takeCard(take, active, post) {
  const path = `takes/${take.id}`;
  const title = `Дубль №${take.id}`;
  function preview() {
    const video = h("video", { src: take.video_url, controls: true, autoplay: true, playsinline: true });
    const { dialog } = modal(title, video);
    dialog.addEventListener("close", () => video.pause());
  }
  return h("article", { class: `card take${active ? " selected" : ""}` },
    h("button", { type: "button", class: "thumb", "aria-label": `Смотреть дубль №${take.id}`, onclick: preview },
      h("img", { src: take.thumb_url, alt: "", loading: "lazy" }), icon("play")),
    h("div", { class: "toolbar" }, h("strong", {}, title), active && chip("Активный", "info"),
      take.archived && chip("В архиве"), take.stale && chip("Устарел", "warning")),
    h("span", { class: "muted small" }, `${take.mode} · seed ${take.seed} · ${take.duration_s} с`),
    h("div", { class: "toolbar" },
      !take.archived && !active && button("Сделать активным", () => post(`${path}/select`), "secondary"),
      button(take.archived ? "Вернуть" : "В архив", () => post(`${path}/archive`, { archived: !take.archived }))));
}

function cameraField(shot, cameras, save) {
  const custom = h("input", { type: "text", value: cameras.includes(shot.camera) ? "" : shot.camera, placeholder: "Движение камеры" });
  const select = h("select", {},
    h("option", { value: "" }, "Без указания"),
    cameras.map((value) => h("option", { value, selected: value === shot.camera }, value)),
    h("option", { value: "custom", selected: !!custom.value }, "Свой вариант"));
  const phrase = field("Своя фраза", custom);
  phrase.hidden = !custom.value;
  select.addEventListener("change", () => {
    phrase.hidden = select.value !== "custom";
    if (!phrase.hidden) custom.focus();
  });
  onEdit(select, (value) => save({ camera: value === "custom" ? custom.value : value }));
  onEdit(custom, (camera) => save({ camera }));
  return h("div", { class: "list" }, field("Камера", select), phrase);
}

function fromPhoto(post) {
  const job = h("input", { type: "text", required: true, pattern: ".*\\S.*" });
  formDialog("Взять из «Фото»", "Взять кадр", [field("Номер готовой задачи", job)],
    () => post("frame", { job_id: job.value.trim() }));
}

export function inspector(shot, config, heroes, actions) {
  const path = `shots/${shot.id}`;
  const post = (action, data) => actions.post(`${path}/${action}`, data);
  const save = (patch) => actions.post(path, patch);
  const enqueue = (action, data) => actions.enqueue(`${path}/${action}`, data);
  const title = h("h2");
  const scene = onEdit(h("select"), (scene_id) => save({ scene_id }));
  const prompt = onEdit(h("textarea", { rows: 3, value: shot.prompt }), (value) => save({ prompt: value }));
  const camera = cameraField(shot, config.cameras, save);
  // Порядок важен: генератор берёт картинку первого выбранного героя.
  const chosen = new Set(shot.hero_ids);
  const cast = heroes.map((hero) => {
    const input = h("input", { type: "checkbox", value: hero.id, checked: shot.hero_ids.includes(hero.id) });
    onEdit(input, () => {
      if (input.checked) chosen.add(hero.id);
      else chosen.delete(hero.id);
      return save({ hero_ids: [...chosen] });
    });
    return input;
  });
  const heroLink = h("a", { class: "btn--link", href: "#/heroes" }, "Создать героя");
  const previous = h("input", { type: "checkbox", checked: shot.continue_previous });
  onEdit(previous, () => save({ continue_previous: previous.checked }));
  const length = onEdit(number(shot.duration_s, 1, 8), (value) => save({ duration_s: Number(value) }));
  const trim = onEdit(number(shot.trim_start_s, 0, 8), (value) => save({ trim_start_s: Number(value) }));
  const seed = h("input", { type: "number", min: 0, max: 2147483647, step: 1, value: shot.seed ?? "", placeholder: "Случайный" });
  onEdit(seed, (value) => save({ seed: value === "" ? null : Number(value) }));

  const speaker = h("select", {}, heroes.map((hero) =>
    h("option", { value: hero.id, selected: hero.id === (shot.line?.hero_id || shot.hero_ids[0]) }, hero.name)));
  const text = h("textarea", { rows: 2, value: shot.line?.text || "", placeholder: "Оставь пустым для шота без реплики" });
  const onCamera = h("input", { type: "checkbox", checked: shot.line?.on_camera ?? true });
  const voice = button("Озвучить", () => enqueue("line"), "secondary", !text.value.trim());
  text.addEventListener("input", () => (voice.disabled = !text.value.trim()));
  function saveLine() {
    const line = text.value.trim() ? { hero_id: speaker.value, text: text.value, on_camera: onCamera.checked } : null;
    return save({ line });
  }
  for (const input of [speaker, text, onCamera]) onEdit(input, saveLine);

  const sound = h("div");
  const frame = h("div");
  const takes = h("div", { class: "takes" });
  const archived = h("input", { type: "checkbox" });
  let current = shot;
  const redo = button("Доработать кусок", () => retake(activeTake(current), enqueue));
  const warning = h("p", { class: "hint warn", hidden: true }, "Дубль короче шота с подрезкой. Уменьши подрезку или сделай новый дубль.");
  const remove = button("Удалить шот", async () => {
    if (await confirmAction({ title: "Удалить шот?", body: "Кадр, озвучка и все дубли шота будут удалены.", confirmLabel: "Удалить", danger: true })) {
      await post("delete");
    }
  }, "link btn--danger");

  const node = h("div", { class: "job" },
    h("section", { class: "panel job" },
      h("div", { class: "card-head" }, title, remove),
      field("Сцена", scene), field("Действие", prompt), camera,
      h("fieldset", {}, h("legend", { class: "field-label" }, "Герои в кадре"),
        h("div", { class: "toolbar" }, cast.length ? cast.map((input, i) => check(heroes[i].name, input)) : heroLink)),
      check("Продолжить предыдущий шот", previous),
      h("div", { class: "shot-numbers" }, field("Длина, с", length), field("Подрезка, с", trim), field("Seed", seed)), warning),
    h("section", { class: "panel job" }, h("h3", {}, "Реплика"),
      heroes.length ? [field("Кто говорит", speaker), field("Текст", text), check("Говорит в кадре", onCamera)] :
        h("p", { class: "hint" }, "Создай героя, чтобы добавить реплику."),
      sound, heroes.length > 0 && h("div", { class: "toolbar" }, voice)),
    h("section", { class: "panel job" }, h("h3", {}, "Кадр"), frame,
      h("div", { class: "toolbar" }, button("Сгенерировать кадр", () => enqueue("frame"), "secondary"),
        uploadButton("Загрузить кадр", config, (data) => post("frame", data)), button("Взять из «Фото»", () => fromPhoto(post)))),
    h("section", { class: "panel job" }, h("div", { class: "card-head" }, h("h3", {}, "Дубли"), check("Показать архивные", archived)),
      h("div", { class: "toolbar" }, button("Сгенерировать дубль", () => enqueue("take"), "primary"), redo), takes));

  function renderTakes() {
    const visible = current.takes.filter((t) => archived.checked || !t.archived);
    reconcile(takes, visible.map((take) => {
      const active = take.id === current.active_take;
      return { key: String(take.id), sig: JSON.stringify([take, active]), build: () => takeCard(take, active, post) };
    }));
  }
  archived.addEventListener("change", renderTakes);

  let sceneList;
  function update(project, fresh) {
    title.textContent = `Шот ${project.shots.indexOf(fresh) + 1}`;
    const signature = JSON.stringify(project.scenes);
    if (sceneList !== signature) {
      sceneList = signature;
      fill(scene, h("option", { value: "" }, "Без сцены"),
        project.scenes.map((s) => h("option", { value: s.id, selected: s.id === fresh.scene_id }, s.title)));
    }
    if (fresh.audio || (current.duration_s !== fresh.duration_s && document.activeElement !== length)) {
      length.value = Number(fresh.duration_s.toFixed(6));
    }
    length.disabled = !!fresh.audio;
    length.title = fresh.audio ? "Длина задана озвученной репликой" : "";
    current = fresh;
    const take = activeTake(fresh);
    redo.disabled = !take;
    warning.hidden = !take || fresh.trim_start_s + fresh.duration_s <= take.duration_s + 1e-6;
    sound.hidden = !fresh.line_url;
    reconcile(sound, fresh.line_url ? [{
      key: "audio", sig: JSON.stringify([lineUrl(fresh), fresh.line_stale]),
      build: () => h("div", { class: "list" }, fresh.line_stale && chip("Озвучка устарела", "warning"),
        h("audio", { src: lineUrl(fresh), controls: true, preload: "metadata" })),
    }] : []);
    reconcile(frame, [{
      key: "frame", sig: JSON.stringify([frameUrl(fresh), fresh.frame_stale]),
      build: () => fresh.frame_url ? h("div", { class: "list" }, fresh.frame_stale && chip("Кадр устарел", "warning"),
        h("img", { class: "shot-frame", src: frameUrl(fresh), alt: "Кадр шота" })) :
        h("p", { class: "hint" }, "Добавь кадр для просмотра до генерации видео."),
    }]);
    renderTakes();
  }

  return { id: shot.id, node, update };
}
