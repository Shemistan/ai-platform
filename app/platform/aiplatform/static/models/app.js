// Вкладка «Модели» (PRD-036): папка моделей, что найдено, загрузка недостающего, порядок в папке.
import { $, api, busyClick, chip, confirmAction, copyButton, errorState, fill, followTask, h, plural, poller, taskCard, toast } from "/ui.js";
import { STATUS_LABEL, STATUS_TONE, action, blockedByToken, freshStart, isPreview, sizeText, sourceText, summary } from "./view.js";

const API = "/api/models";
const SCAN_TIMEOUT_MS = 190000; // отчёт спрашивает движок озвучки — как narratorApi
const view = { state: null, report: null, typed: false };

function showError(message) {
  $("error").hidden = !message;
  $("error").textContent = message || "";
}

const active = (task) => task && (task.status === "queued" || task.status === "running");

// --- папка ---

function renderRoot(state) {
  if (!view.typed) $("root-path").value = state.saved || state.path;
  const where = state.saved && state.saved !== state.running ? `Сейчас работает с ${state.running}.` : "";
  $("root-source").textContent = `Папка ${sourceText(state.source)}. ${where}`.trim();
  const restart = state.restart_needed
    ? h(
        "div",
        { class: "note tone-warning" },
        h("p", {}, state.restart_needed),
        state.restart_supported
          ? h("button", { type: "button", class: "btn btn--primary", onclick: busyClick(restartNow) }, "Перезапустить сервис")
          : h("p", { class: "hint" }, "Перезапусти сервис сам: Ctrl+C в терминале и снова make run."),
      )
    : null;
  fill($("restart"), restart);
  const overrides = state.overrides.length
    ? h(
        "div",
        { class: "note tone-warning" },
        h("p", {}, "Эти переменные главнее выбранной папки — убери их из local.mk, если модели теперь в ней:"),
        h("ul", {}, ...state.overrides.map((o) => h("li", {}, h("code", {}, o.name), " = ", h("code", {}, o.value)))),
      )
    : null;
  fill($("overrides"), overrides);
}

async function restartNow() {
  await api("POST", `${API}/restart`);
  toast("Сервис перезапускается…", "info");
  const started = Date.now();
  // Старый сервер ещё отвечает, пока закрывает модули (до десятков секунд): ждём ответа нового —
  // его uptime_s меньше, чем прошло с нажатия.
  while (Date.now() - started < 90000) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    try {
      const health = await api("GET", "/api/health", undefined, { timeout: 2000 });
      if (freshStart(health, Date.now() - started)) {
        location.reload();
        return;
      }
    } catch {
      // сервер между процессами — ждём дальше
    }
  }
  showError("Сервис не поднялся за минуту — посмотри терминал или лог (docs/runbook.md).");
}

async function check(event) {
  event?.preventDefault();
  const path = $("root-path").value.trim();
  if (!path) return showError("Укажи путь к папке.");
  showError("");
  const report = await api("POST", `${API}/check`, { path }, { timeout: SCAN_TIMEOUT_MS });
  // Проверили рабочую папку — показываем живое состояние, иначе таблица застынет на снимке.
  view.report = isPreview(report, view.state) ? report : null;
  renderReport();
}

async function save() {
  const path = $("root-path").value.trim();
  showError("");
  const state = await api("POST", `${API}/root`, { path }, { timeout: SCAN_TIMEOUT_MS });
  view.typed = false;
  view.report = null;
  apply(state);
  toast("Папка сохранена");
}

// --- что найдено ---

function itemRow(item, preview) {
  const todo = action(item, view.state.token_set);
  let cell = null;
  if (todo.kind === "install" && !preview) {
    cell = h("button", { type: "button", class: "btn btn--secondary btn--sm", onclick: busyClick(() => install({ ids: [item.id] }), `install-${item.id}`) }, todo.text);
  } else if (todo.kind === "token") {
    cell = h("span", { class: "muted small" }, todo.text);
  } else if (todo.kind === "manual") {
    cell = h("span", { class: "muted small" }, todo.text);
  }
  const notes = [item.detail, item.status === "ready" ? "" : item.note].filter(Boolean);
  return h(
    "tr",
    {},
    h(
      "td",
      {},
      h("div", {}, item.license_url ? h("a", { class: "btn btn--link", href: item.license_url, target: "_blank", rel: "noopener" }, item.label) : item.label),
      notes.length ? h("div", { class: "muted small" }, notes.join(" · ")) : null,
      item.path ? h("div", { class: "path small" }, item.path) : null,
    ),
    h("td", {}, chip(STATUS_LABEL[item.status] || item.status, STATUS_TONE[item.status])),
    h("td", { class: "size" }, sizeText(item.size_gb)),
    h("td", { class: "do" }, cell),
  );
}

function sectionTable(section, preview) {
  const ready = section.items.filter((i) => i.status === "ready").length;
  return h(
    "div",
    { class: "section" },
    h("h3", {}, `${section.label} `, h("span", { class: "muted small" }, `${ready} из ${section.items.length}`)),
    section.error ? errorState({ title: "Движок озвучки не ответил", error: section.error }) : null,
    section.items.length
      ? h(
          "div",
          { class: "table-wrap" },
          h(
            "table",
            { class: "data-table" },
            h("thead", {}, h("tr", {}, h("th", {}, "Модель"), h("th", {}, "Статус"), h("th", {}, "Размер"), h("th", {}, ""))),
            h("tbody", {}, ...section.items.map((i) => itemRow(i, preview))),
          ),
        )
      : null,
  );
}

function renderReport() {
  const state = view.state;
  const report = view.report || state;
  const preview = isPreview(view.report, state);
  $("summary-title").textContent = preview ? `Проверка: ${report.path}` : "Что найдено";
  const text = summary(report);
  fill(
    $("summary"),
    report.empty ? h("strong", {}, text) : text,
    preview ? h("span", { class: "muted" }, " Это ещё не рабочая папка: сохрани её, чтобы качать сюда и разложить по разделам.") : null,
  );
  const busyNow = state.tasks.some(active);
  const bulk = [];
  if (!preview && report.exists && report.missing_gb > 0) {
    if (report.recommended_gb > 0) {
      bulk.push(h("button", { type: "button", class: "btn btn--primary", disabled: busyNow, onclick: busyClick(() => install({ set: "recommended" }), "bulk") }, `Скачать основной набор (${sizeText(report.recommended_gb)})`));
    }
    bulk.push(h("button", { type: "button", class: "btn btn--secondary", disabled: busyNow, onclick: busyClick(() => install({ set: "missing" }), "bulk") }, `Скачать все недостающие (${sizeText(report.missing_gb)})`));
  }
  fill($("bulk"), ...bulk);
  const blocked = preview ? [] : blockedByToken(report.sections, state.token_set);
  fill(
    $("sections"),
    blocked.length ? h("p", { class: "hint" }, `Без токена Hugging Face не скачаются: ${blocked.join(", ")}. Токен — внизу страницы.`) : null,
    ...report.sections.map((s) => sectionTable(s, preview)),
  );
  renderLayout(report.layout, preview || !report.exists);
}

// --- загрузка ---

async function install(body) {
  showError("");
  try {
    const result = await api("POST", `${API}/install`, body, { timeout: SCAN_TIMEOUT_MS });
    if (result.skipped?.length) toast(`Пропущены без токена: ${result.skipped.join(", ")}`, "warning");
    for (const task of result.tasks) follow(task);
    await refresh();
  } catch (err) {
    showError(err.message);
    toast(err.message, "danger"); // кнопка может быть далеко внизу — плашка наверху не видна
  }
}

const cancel = (task) => api("POST", `${API}/tasks/${task.id}/cancel`).then(refresh).catch((err) => showError(err.message));

// Список задач в /state — без логов (лог отдаёт только /tasks/<id>). Последняя полная версия каждой
// задачи живёт здесь, иначе опрос состояния раз в 3 с затирал бы лог, который рисует followTask.
const fullTasks = new Map();
const loading = new Set();

function withLog(task) {
  const full = fullTasks.get(task.id);
  return full && !task.log ? { ...task, log: full.log } : task;
}

function loadLog(task) {
  if (active(task) || fullTasks.has(task.id) || loading.has(task.id)) return;
  loading.add(task.id); // завершённая задача: лог один раз, дальше он не меняется
  api("GET", `${API}/tasks/${task.id}`)
    .then((full) => {
      fullTasks.set(task.id, full);
      renderTasks(view.state?.tasks || []);
    })
    .catch(() => {})
    .finally(() => loading.delete(task.id));
}

function renderTasks(tasks) {
  const shown = tasks.filter((t, i) => active(t) || i === 0);
  shown.forEach(loadLog);
  fill($("tasks"), ...shown.map((t) => taskCard(withLog(t), { full: true, onCancel: active(t) ? () => cancel(t) : null })));
}

const followed = new Set();

function follow(task) {
  if (followed.has(task.id)) return;
  followed.add(task.id);
  followTask(`${API}/tasks/${task.id}`, (t) => {
    fullTasks.set(t.id, t);
    const others = (view.state?.tasks || []).filter((x) => x.id !== t.id);
    renderTasks([t, ...others]);
  })
    .catch(() => {})
    .finally(() => {
      followed.delete(task.id);
      refresh();
    });
}

// --- порядок в папке ---

function renderLayout(plan, disabled) {
  const moves = plan?.moves || [];
  const extras = plan?.extras || [];
  const conflicts = plan?.conflicts || [];
  $("layout-panel").hidden = !moves.length && !extras.length && !conflicts.length && !plan?.journal;
  const buttons = [];
  if (moves.length && !disabled) {
    buttons.push(h("button", { type: "button", class: "btn btn--primary", onclick: busyClick(applyLayout, "layout") }, `Разложить по разделам (${moves.length})`));
  }
  if (plan?.journal && !disabled) {
    buttons.push(h("button", { type: "button", class: "btn btn--ghost btn--sm", onclick: busyClick(undoLayout, "layout") }, "Вернуть как было"));
  }
  fill($("layout-actions"), ...buttons);
  fill(
    $("layout"),
    moves.length
      ? h("ul", { class: "moves" }, ...moves.map((m) => h("li", {}, h("code", {}, m.from), " → ", h("code", {}, m.to))))
      : h("p", { class: "muted" }, "Всё уже по разделам."),
    conflicts.length
      ? h("div", { class: "note tone-warning" }, h("p", {}, "Не перенесётся — в разделе уже есть такая папка, разберись руками:"), h("ul", {}, ...conflicts.map((c) => h("li", {}, h("code", {}, c.from), " → ", h("code", {}, c.to)))))
      : null,
    extras.length
      ? h("div", {}, h("p", {}, "Не из проекта — вкладка их не трогает, удалить или оставить решай сам:"), h("ul", {}, ...extras.map((e) => h("li", {}, h("code", {}, e.name), e.gb === null ? "" : ` — ${sizeText(e.gb)}`))))
      : null,
  );
}

async function applyLayout() {
  const moves = view.state.layout.moves;
  const ok = await confirmAction({
    title: "Разложить модели по разделам?",
    body: [h("p", {}, `${plural(moves.length, "Переедет", "Переедут", "Переедут")} ${moves.length} ${plural(moves.length, "папка", "папки", "папок")} внутри ${view.state.path}. Это мгновенно и обратимо — кнопкой «Вернуть как было».`), h("p", { class: "hint" }, "Пока идёт перенос, генерация и загрузки недоступны.")],
    confirmLabel: "Разложить",
  });
  if (!ok) return;
  const result = await api("POST", `${API}/layout/apply`);
  apply(result.state);
  toast(result.conflicts.length ? `Перенесено: ${result.moved.length}, не перенесено: ${result.conflicts.length}` : `Перенесено: ${result.moved.length}`, result.conflicts.length ? "warning" : "success");
}

async function undoLayout() {
  const ok = await confirmAction({ title: "Вернуть папки на старые места?", confirmLabel: "Вернуть" });
  if (!ok) return;
  const result = await api("POST", `${API}/layout/undo`);
  apply(result.state);
  toast(`Возвращено: ${result.moved.length}`);
}

// --- что нужно на Mac ---

function renderSystem(state) {
  fill(
    $("system"),
    h(
      "ul",
      { class: "checks" },
      ...state.system.map((c) =>
        h(
          "li",
          { class: c.ok ? "ok" : "todo" },
          chip(c.ok ? "есть" : "нет", c.ok ? "success" : "warning"),
          h("div", {}, h("strong", {}, c.label), c.need ? h("span", { class: "muted small" }, ` — ${c.need}`) : null, c.detail ? h("span", { class: "muted small" }, ` (${c.detail})`) : null,
            c.how ? h("div", { class: "how" }, h("code", {}, c.how), c.how.startsWith("создай") ? null : copyButton(c.how)) : null,
            c.url && !c.ok ? h("a", { class: "btn btn--link small", href: c.url, target: "_blank", rel: "noopener" }, c.url) : null),
        ),
      ),
    ),
  );
  $("token-drop").hidden = !state.token_set;
  $("token-hint").textContent = state.token_set
    ? "Токен сохранён в .env корня репозитория (он не в git). Здесь его не показываем."
    : "Нужен для FLUX.2, Ideogram 4 и LTX-2.5: на странице модели (ссылка в её названии) прими условия лицензии, затем создай токен типа Read.";
}

async function saveToken(event) {
  event.preventDefault();
  const token = $("token").value.trim();
  if (!token) return showError("Вставь токен Hugging Face.");
  await api("POST", `${API}/token`, { token });
  $("token").value = "";
  toast("Токен сохранён");
  await refresh();
}

async function dropToken() {
  const ok = await confirmAction({ title: "Удалить токен Hugging Face?", confirmLabel: "Удалить", danger: true });
  if (!ok) return;
  await api("POST", `${API}/token/delete`);
  await refresh();
}

// --- общее ---

function apply(state) {
  view.state = state;
  renderRoot(state);
  renderReport();
  renderTasks(state.tasks);
  renderSystem(state);
  for (const task of state.tasks.filter(active)) follow(task);
}

async function refresh() {
  apply(await api("GET", `${API}/state`, undefined, { timeout: SCAN_TIMEOUT_MS }));
}

const statePoll = poller({
  run: refresh,
  fast: 3000,
  slow: 30000,
  isActive: () => Boolean(view.state?.tasks.some(active)),
  onError: (err) => showError(err.message),
});

$("root-path").addEventListener("input", () => (view.typed = true));
$("root-form").addEventListener("submit", (e) => busyClick(check, "check")(e));
$("root-save").addEventListener("click", busyClick(save, "save"));
$("token-form").addEventListener("submit", (e) => busyClick(saveToken, "token")(e));
$("token-drop").addEventListener("click", busyClick(dropToken, "token"));
statePoll.start();
