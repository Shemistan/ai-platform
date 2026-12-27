// Вкладка «Фильм»: список, герои и редактор проекта.
import {
  $, api, busyClick, chip, confirmAction, countLabel, fill, h, icon, jobProgress, moreMenu, narratorApi,
  poller, reconcile, safe, seconds, statusChip, toast,
} from "/ui.js";
import { button, check, field, formDialog, onEdit, uploadButton } from "./forms.js";
import { heroLibrary } from "./heroes.js";
import { inspector } from "./inspector.js";
import { activeTake, createPlayer, frameUrl } from "./player.js";
import { DEFAULT_ZOOM, duration, layout, linePositions, move, sceneGroups, toPixels, toSeconds } from "./timeline.js";

const API = "/api/film";
const KINDS = { line: "Реплика", frame: "Кадр", take: "Дубль", retake: "Доработка" };
const active = (item) => item.status === "queued" || item.status === "running";
const aspectSelect = (config, aspect) => h("select", {}, Object.keys(config.aspects).map((value) =>
  h("option", { value, selected: value === aspect }, value)));

function newProject(config) {
  const title = h("input", { type: "text", required: true });
  const aspect = aspectSelect(config, "16:9");
  formDialog("Новый фильм", "Создать фильм", [field("Название", title), field("Формат", aspect)], async () => {
    const data = await api("POST", `${API}/projects`, { title: title.value, aspect: aspect.value });
    location.hash = `#/p/${data.id}`;
  });
}

async function projectList(config, signal) {
  fill($("actions"), button([icon("plus"), "Новый фильм"], () => newProject(config), "primary"));
  const { projects } = await api("GET", `${API}/projects`, undefined, { signal });
  if (!projects.length) return fill($("film"), h("p", { class: "panel empty" }, "Создай новый фильм. Сцены и шоты можно добавить вручную или из сценария."));
  const list = h("div", { class: "album-grid projects" });
  fill($("film"), list);
  for (const project of projects) {
    const url = `${API}/projects/${project.id}`;
    const length = h("span", {}, project.shot_count ? "…" : seconds(0));
    const remove = busyClick(async () => {
      if (!await confirmAction({ title: `Удалить фильм «${project.title}»?`, body: "Шоты, дубли и сборки будут удалены.", confirmLabel: "Удалить", danger: true })) return;
      await api("POST", `${url}/delete`, {});
      if (!signal.aborted) await projectList(config, signal);
    });
    list.append(h("article", { class: "panel job" },
      h("div", { class: "card-head" }, chip(project.aspect), moreMenu([{ label: "Удалить фильм", danger: true, onClick: remove }])),
      h("h2", {}, h("a", { class: "row-link", href: `#/p/${project.id}` }, project.title)),
      h("p", { class: "muted small" }, countLabel(project.shot_count, "шот", "шота", "шотов"), " · ", length)));
    // В краткой записи нет длительности. Показываем карточки сразу, независимо от ответов с шотами.
    if (project.shot_count) api("GET", url, undefined, { signal }).then((data) => {
      length.textContent = seconds(duration(data.shots));
    }).catch((err) => {
      if (signal.aborted || !length.isConnected) return;
      length.textContent = "длина неизвестна";
      toast(err.message, "danger");
    });
  }
}

// Пауза, очистка и ETA относятся ко всей очереди, а не только к открытому фильму.
function queuePanel(refresh) {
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
  let paused = false;

  async function change(action) {
    await api("POST", `${API}/queue/${action}`, {});
    refresh();
  }

  function update(data, label) {
    paused = data.paused;
    pause.textContent = paused ? "Продолжить" : "Пауза";
    const pending = data.items.filter(active);
    const eta = data.eta_s == null ? "время уточняется" : `осталось около ${seconds(data.eta_s)}`;
    const failed = data.items.filter((i) => i.status === "failed").length;
    summary.textContent = ["Общая очередь", countLabel(pending.length, "задача", "задачи", "задач"),
      paused && "пауза", pending.length > 0 && eta, failed > 0 && `ошибок ${failed}`].filter(Boolean).join(" · ");
    clear.disabled = !data.items.length;
    const items = [...pending, ...data.items.filter((i) => !active(i)).reverse()];
    reconcile(list, items.length ? items.map((item) => {
      const name = `${label(item)} · ${KINDS[item.kind]}`;
      return {
        key: item.id, sig: JSON.stringify([name, item.status, item.progress, item.error]),
        build: () => h("div", { class: "card" },
          h("div", { class: "toolbar" }, h("span", { class: "grow" }, name), statusChip(item.status),
            active(item) && button("Отменить", () => change(`${item.id}/cancel`), "link btn--danger")),
          item.status === "running" && item.progress && jobProgress(item),
          item.error && h("p", { class: "job-error" }, item.error)),
      };
    }) : [{ key: "empty", sig: "", build: () => h("p", { class: "hint" }, "Задач пока нет.") }]);
  }
  return { node, refresh, update };
}

function projectPanel(project, config, actions, queue) {
  const save = (data) => actions.post("", data);
  const title = onEdit(h("input", { type: "text", required: true, value: project.title }), (value) => save({ title: value }));
  const style = onEdit(h("textarea", { rows: 2, value: project.style, placeholder: "Общий стиль для всех шотов" }), (value) => save({ style: value }));
  const badge = h("input", { type: "checkbox", checked: project.ai_badge });
  onEdit(badge, () => save({ ai_badge: badge.checked }));
  const aspect = aspectSelect(config, project.aspect);
  const preset = onEdit(h("select"), (value) => save({ preset: value }));
  function presets(selected) {
    const prefix = config.aspects[aspect.value].split("-")[0];
    fill(preset, config.presets.filter((p) => p.id.startsWith(`${prefix}-`)).map((p) =>
      h("option", { value: p.id, selected: selected === p.id }, p.label)));
  }
  presets(project.preset);
  onEdit(aspect, (value) => {
    presets(config.aspects[value]);
    return save({ aspect: value });
  });

  function parse() {
    const text = h("textarea", { required: true, rows: 12 });
    formDialog("Разобрать сценарий", "Разобрать", [
      field("Сценарий с репликами", text), h("p", { class: "hint" }, "Новые сцены и шоты добавятся в конец фильма. Для реплик используй имена из библиотеки героев."),
    ], () => actions.long("parse-script", { text: text.value }));
  }

  function render() {
    const size = h("select", {}, config.resolutions.map((value) => h("option", { value }, value === "native" ? "Исходный размер" : value)));
    formDialog("Собрать фильм", "Собрать", [field("Размер видео", size)], () => actions.long("render", { resolution: size.value }));
  }

  const removeMusic = button("Убрать музыку", () => actions.post("music/delete"), "link");
  const exports = h("div", { class: "list" });
  const assemble = button("Собрать фильм", render, "primary");
  const node = h("section", { class: "panel job project-panel" },
    h("div", { class: "project-fields" }, field("Название", title), field("Формат", aspect), field("Размер кадра", preset), field("Стиль", style)),
    h("div", { class: "toolbar" }, check("Метка ИИ", badge),
      uploadButton("Загрузить музыку", config, (data) => actions.post("music", data), "media"), removeMusic),
    h("div", { class: "toolbar" }, button("Разобрать сценарий", parse, "secondary"),
      button("Озвучить всё", () => actions.enqueue("lines-all")),
      button("Кадры для всех", () => actions.enqueue("frames-all")),
      button("Сгенерировать всё", () => actions.enqueue("takes-all")), assemble),
    exports, queue.node);

  function update(fresh) {
    removeMusic.hidden = !fresh.music;
    assemble.disabled = fresh.rendering;
    assemble.textContent = fresh.rendering ? "Идёт сборка…" : "Собрать фильм";
    exports.hidden = !fresh.exports.length;
    reconcile(exports, [...fresh.exports].reverse().map(({ id, files }) => ({
      key: String(id), sig: id, build: () => h("div", { class: "toolbar" }, h("strong", {}, `Сборка №${id}`),
        ["film.mp4", "subtitles.srt"].map((name) => h("a", { class: "btn--link", href: `${files[name]}?download=1`, download: name }, name))),
    })));
  }
  return { node, update };
}

// Дорожки — одна прокручиваемая полоса. Подписи слева остаются на месте.
function tracks(heroes, actions) {
  let project, selected, spans = [], zoom = DEFAULT_ZOOM;
  const statuses = new Map();
  let drag = null, position = 0, sceneList, signature;
  const names = new Map(heroes.map((h) => [h.id, h.name]));
  const canvas = h("div", { class: "track-canvas" });
  const viewport = h("div", { class: "track-scroll" }, canvas);
  const playhead = h("div", { class: "playhead" });
  const marker = h("div", { class: "drop-marker", hidden: true });
  const rows = h("div", { class: "track-grid" },
    h("div", { class: "track-labels small muted" }, ["Сцены", "Шоты", "Реплики", "Музыка"].map((name) => h("span", {}, name))), viewport);
  const hint = h("p", { class: "empty" }, "Начни с кнопки «Разобрать сценарий» или добавь первый шот вручную через «+ Шот».");
  const scene = h("select", { "aria-label": "Сцена для нового шота", title: "Сцена для нового шота" });
  const scale = h("input", { type: "range", min: 40, max: 160, step: 4, value: zoom, "aria-label": "Масштаб таймлайна" });
  scale.addEventListener("input", () => {
    zoom = Number(scale.value);
    draw();
    cursor(position, true);
  });
  const node = h("section", { class: "panel job timeline" },
    h("div", { class: "card-head" }, h("h2", {}, "Таймлайн"), h("label", { class: "range-row small" }, "Масштаб", scale)),
    h("div", { class: "toolbar" },
      h("div", { class: "scene-pick" }, scene),
      button([icon("plus"), "Шот"], () => actions.addShot(scene.value), "secondary"),
      button([icon("plus"), "Сцена"], () => sceneDialog())),
    hint, rows);

  function sceneDialog(item) {
    const title = h("input", { type: "text", required: true, value: item?.title || "" });
    const location = h("textarea", { rows: 3, value: item?.location || "" });
    formDialog(item ? "Изменить сцену" : "Новая сцена", item ? "Сохранить" : "Добавить сцену",
      [field("Название", title), field("Место действия", location)], async () => {
        const fresh = await actions.post(item ? `scenes/${item.id}` : "scenes", { title: title.value, location: location.value });
        if (!item) scene.value = fresh.scenes.at(-1).id;
      });
  }

  function cursor(t, follow) {
    position = t;
    const x = toPixels(t, zoom);
    playhead.style.left = `${x}px`;
    if (follow && (x < viewport.scrollLeft || x >= viewport.scrollLeft + viewport.clientWidth)) {
      viewport.scrollLeft = Math.max(0, x - viewport.clientWidth / 4);
    }
  }

  // Захват сохраняет движение за границей карточки. Место вставки — между центрами соседей.
  function pointerDown(event, span) {
    if (!event.isPrimary || event.button !== 0) return;
    const card = event.currentTarget;
    card.setPointerCapture(event.pointerId);
    drag = { id: span.id, pointer: event.pointerId, from: event.clientX, moved: false };
  }

  function pointerMove(event) {
    if (!drag || event.pointerId !== drag.pointer) return;
    if (!drag.moved && Math.abs(event.clientX - drag.from) < 5) return;
    drag.moved = true;
    const card = event.currentTarget;
    card.classList.add("moving");
    const view = viewport.getBoundingClientRect();
    if (event.clientX < view.left || event.clientX > view.right) viewport.scrollLeft += event.clientX - Math.max(view.left, Math.min(view.right, event.clientX));
    const t = toSeconds(event.clientX - canvas.getBoundingClientRect().left, zoom);
    const others = spans.filter((s) => s.id !== drag.id);
    drag.to = others.filter((s) => t >= (s.start_s + s.end_s) / 2).length;
    marker.hidden = false;
    marker.style.left = `${others[drag.to]?.x ?? canvas.offsetWidth}px`;
  }

  function release(event, commit) {
    if (!drag || event.pointerId !== drag.pointer) return;
    const { id, moved, to } = drag;
    drag = null;
    event.currentTarget.classList.remove("moving");
    marker.hidden = true;
    if (commit && !moved) actions.select(id);
    if (commit && moved) {
      const order = spans.map((s) => s.id);
      if (order.indexOf(id) !== to) actions.reorder(move(order, id, to), id);
    }
    draw();
  }

  const geometry = ({ x, w }) => `left:${x}px;width:${w}px`;

  function shotCard(span, i) {
    const shot = project.shots[i];
    const thumb = activeTake(shot)?.thumb_url || frameUrl(shot);
    const stale = [shot.stale && "дубль", shot.frame_stale && "кадр", shot.line_stale && "озвучка"].filter(Boolean);
    const job = statuses.get(shot.id);
    return h("button", {
      type: "button", class: "clip", style: geometry(span), "aria-pressed": String(shot.id === selected),
      title: [`Шот ${i + 1} · ${shot.duration_s} с`, shot.prompt, stale.length && `Устарело: ${stale.join(", ")}`, job && KINDS[job.kind], job?.error].filter(Boolean).join("\n"),
      onpointerdown: (event) => pointerDown(event, span),
      onpointermove: pointerMove,
      onpointerup: (event) => release(event, true),
      onpointercancel: (event) => release(event, false),
      onlostpointercapture: (event) => release(event, false),
      onclick: (event) => { if (!event.detail) actions.select(shot.id); }, // клавиатура
    }, thumb && h("img", { src: thumb, alt: "", draggable: "false", loading: "lazy" }),
    h("span", { class: "clip-number" }, i + 1),
    h("span", { class: "clip-status" }, stale.length > 0 && chip("!", "warning"), job && statusChip(job.status)));
  }

  function draw() {
    if (drag) return;
    const { shots, scenes } = project;
    // Из-за изменения героя устареть могут и файлы в самом проекте без правки project.json.
    const sig = JSON.stringify([project.updated_at, selected, zoom, shots.map((s) => [s.stale, s.frame_stale, s.line_stale]),
      Array.from(statuses.values(), (j) => [j.id, j.status])]);
    if (sig === signature) return;
    signature = sig;
    hint.hidden = !!shots.length;
    rows.hidden = scale.disabled = !shots.length;
    spans = layout(shots, zoom);
    canvas.style.width = `${toPixels(duration(shots), zoom)}px`;
    const groups = sceneGroups(shots, spans);
    const lines = linePositions(shots, zoom);
    fill(canvas,
      h("div", { class: "track scenes" }, groups.map((group) => {
        const item = scenes.find((s) => s.id === group.scene_id);
        return item ? h("button", { type: "button", style: geometry(group), title: `Изменить сцену «${item.title}»`, onclick: () => sceneDialog(item) }, item.title)
          : h("span", { style: geometry(group) }, "Без сцены");
      })),
      h("div", { class: "track clips" }, spans.map(shotCard)),
      h("div", { class: "track lines" }, lines.map(({ id, line, x, w }) => {
        const label = `${names.get(line.hero_id) || "Герой"}: ${line.text}`;
        return h("button", { type: "button", style: geometry({ x, w }), title: label, onclick: () => actions.select(id) }, label);
      })),
      h("div", { class: "track music" }, project.music && h("span", {}, project.music)),
      playhead, marker);
    cursor(position, false);
  }

  function update(fresh, id, items) {
    const current = fresh.shots.find((s) => s.id === id);
    const last = project?.shots.find((s) => s.id === selected);
    const sig = JSON.stringify(fresh.scenes);
    if (sig !== sceneList) {
      sceneList = sig;
      const value = scene.value;
      fill(scene, h("option", { value: "" }, "Без сцены"), fresh.scenes.map((s) => h("option", { value: s.id, selected: s.id === value }, s.title)));
    }
    if (selected !== id || current?.scene_id !== last?.scene_id) scene.value = current?.scene_id || "";
    project = fresh;
    selected = id;
    // На карточке одна метка: сначала текущая задача, затем ожидающая, иначе последняя завершённая.
    statuses.clear();
    for (const item of items) {
      const old = statuses.get(item.shot_id);
      if (!old || !active(old) || item.status === "running") statuses.set(item.shot_id, item);
    }
    draw();
  }
  return { node, update, cursor };
}

function editor(config, initial, heroes, queue) {
  const base = `${API}/projects/${initial.id}`;
  let project = initial, selected = null, jobs = [], panel = null;
  let musicUrl, pending = Promise.resolve(), closed = false;

  // Записи идут в порядке ввода. Генерация сразу после выхода из поля дождётся его сохранения.
  function post(path, body = {}) {
    const url = path ? `${base}/${path}` : base;
    const request = pending.then(() => api("POST", url, body)).then((fresh) => {
      if (path === "music") musicUrl = `${fresh.music_url}?v=${fresh.updated_at}`;
      show(fresh);
      return fresh;
    });
    pending = request.catch(() => {});
    return request;
  }

  async function enqueue(path, body = {}) {
    await pending;
    const data = await api("POST", `${base}/${path}`, body);
    if (data.items?.length === 0) toast("Для этой операции нет новых задач.", "info");
    queue.refresh();
  }

  async function long(path, body) {
    await pending;
    const first = project.shots.length;
    const fresh = await api("POST", `${base}/${path}`, body, { timeout: 0 });
    show(fresh);
    if (path === "parse-script" && fresh.shots[first]) select(fresh.shots[first].id);
    if (path === "render") toast("Фильм собран.");
  }

  async function addShot(scene_id) {
    const fresh = await post("shots", { scene_id });
    select(fresh.shots.at(-1).id);
  }

  const reorder = safe(async (order, id) => {
    await post("shots/reorder", { order });
    select(id);
  });

  const actions = { post, enqueue, long, select, addShot, reorder };
  const head = projectPanel(initial, config, actions, queue);
  const timeline = tracks(heroes, actions);
  const player = createPlayer(timeline.cursor, select);
  const side = h("aside", { class: "inspector" });
  const node = h("div", { class: "film-editor" }, head.node,
    h("div", { class: "workbench" }, h("div", { class: "preview" }, player.node, timeline.node), side));

  function select(id) {
    if (closed || !project.shots.some((s) => s.id === id)) return;
    selected = id;
    show(project);
    player.goTo(id);
  }

  function show(fresh, items = jobs) {
    if (closed) return;
    jobs = items;
    // Запоздавший GET не должен заменить результат правки.
    const previous = project.shots.findIndex((s) => s.id === selected);
    if (fresh.updated_at >= project.updated_at) project = fresh;
    const shot = project.shots.find((s) => s.id === selected) || project.shots[Math.max(0, Math.min(previous, project.shots.length - 1))];
    selected = shot?.id;
    if (!project.music_url) musicUrl = null;
    else if (!musicUrl) musicUrl = `${project.music_url}?v=${project.updated_at}`;
    head.update(project);
    timeline.update(project, selected, jobs);
    player.update(project, musicUrl);
    side.hidden = !shot;
    if (panel?.id !== selected) {
      panel = shot ? inspector(shot, config, heroes, actions) : null;
      fill(side, panel?.node);
    }
    if (shot) panel.update(project, shot);
  }

  return {
    node, show, close: () => { closed = true; player.pause(); },
    name: (id) => heroes.find((hero) => hero.id === id)?.name,
    number: (id) => project.shots.findIndex((s) => s.id === id) + 1,
  };
}

// Сначала читаем очередь, затем результаты: последний опрос после done уже видит готовый файл.
function watch(config, pid, signal) {
  let page, heroes, working = true;
  const queue = queuePanel(() => poll.now());
  const url = pid ? `${API}/projects/${pid}` : `${API}/heroes`;
  const belongs = (i) => pid ? i.project_id === pid : !!i.hero_id;
  const label = (i) => {
    if (i.hero_id) return page.name(i.hero_id) || "Герой";
    if (!belongs(i)) return `Фильм ${i.project_id}`;
    const n = page.number(i.shot_id);
    return n ? `Шот ${n}` : "Шот удалён";
  };
  const poll = poller({
    fast: 2500, slow: Infinity, isActive: () => working,
    async run(signal) {
      const data = await api("GET", `${API}/queue`, undefined, { signal });
      const current = await api("GET", url, undefined, { signal });
      if (pid && !heroes) heroes = (await api("GET", `${API}/heroes`, undefined, { signal })).heroes;
      if (signal.aborted) return;
      if (!page) {
        page = pid ? editor(config, current, heroes, queue) : heroLibrary(config, queue);
        fill($("film"), page.node);
      }
      const own = data.items.filter(belongs);
      const jobs = own.filter(active);
      page.show(current, pid ? own : jobs);
      queue.update(data, label);
      working = !!jobs.length || current.rendering;
    },
    onError(err, failures) {
      working = true;
      if (failures === 1) toast(err.message, "danger");
      if (!page) fill($("film"), h("p", { class: "job-error" }, err.message));
    },
  });
  signal.addEventListener("abort", () => { poll.stop(); page?.close?.(); }, { once: true });
  poll.start();
}

let routeController;
async function route(config) {
  routeController?.abort();
  routeController = new AbortController();
  const { signal } = routeController;
  const pid = location.hash.match(/^#\/p\/([a-f0-9]+)$/)?.[1];
  const heroes = location.hash === "#/heroes";
  $("projects").setAttribute("aria-pressed", String(!pid && !heroes));
  $("heroes").setAttribute("aria-pressed", String(heroes));
  fill($("actions"));
  fill($("film"), h("p", { class: "empty" }, "Загрузка…"));
  if (pid || heroes) watch(config, pid, signal);
  else await projectList(config, signal);
}

async function init() {
  const config = await narratorApi("GET", `${API}/config`);
  $("demo").hidden = config.backend !== "fake";
  $("projects").onclick = () => (location.hash = "#/");
  $("heroes").onclick = () => (location.hash = "#/heroes");
  window.addEventListener("hashchange", safe(() => route(config)));
  await route(config);
}

init().catch((err) => {
  if (err.kind !== "abort") {
    fill($("film"), h("p", { class: "job-error" }, err.message));
    toast(err.message, "danger");
  }
});
