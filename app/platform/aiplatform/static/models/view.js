// Вкладка «Модели» (PRD-036): чистые функции отображения — без DOM, их проверяет tests/js/models-view.test.mjs.

export const STATUS_LABEL = { ready: "есть", no_program: "нет программы", missing: "нет" };
export const STATUS_TONE = { ready: "success", no_program: "warning", missing: "neutral" };
const SOURCE_LABEL = {
  settings: "выбрана здесь",
  env: "из AIP_MODELS_DIR (local.mk или окружение)",
  default: "по умолчанию",
};

const gbFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });

// Размер для человека: «≈ 10 ГБ», меньше гигабайта — в мегабайтах; неизвестный — прочерк.
export function sizeText(gb) {
  if (gb === null || gb === undefined) return "—";
  if (gb > 0 && gb < 1) return `≈ ${Math.round(gb * 1000)} МБ`;
  return `≈ ${gbFormat.format(gb)} ГБ`;
}

export function sourceText(source) {
  return SOURCE_LABEL[source] || source || "";
}

// Что можно сделать с моделью: скачать, нужен токен, нельзя отсюда (LoRA) или ничего (уже есть).
export function action(item, tokenSet) {
  if (item.status === "ready") return { kind: "none" };
  if (!item.installable) return { kind: "manual", text: item.note || "ставится вручную" };
  if (item.token && !tokenSet) return { kind: "token", text: "нужен токен Hugging Face" };
  return { kind: "install", text: item.status === "no_program" ? "Установить программу" : "Скачать" };
}

// Итог проверки папки одной строкой.
export function summary(report) {
  if (report.volume_missing) return `Диск ${report.volume_missing} не подключён — подключи его, и папка проверится заново.`;
  if (!report.exists) return `Папки ${report.path} нет. Создай её в Finder или выбери другую.`;
  if (report.empty) return "Моделей не найдено: папка пуста. Скачай основной набор или все модели сразу.";
  const free = report.free_gb === null || report.free_gb === undefined ? "" : ` Свободно ${sizeText(report.free_gb).replace("≈ ", "")}.`;
  return `Найдено ${report.found} из ${report.total}.${free}`;
}

// Модели, которые «Скачать все» поставит без токена: закрытые лицензией пропускаются.
export function blockedByToken(sections, tokenSet) {
  if (tokenSet) return [];
  return sections.flatMap((s) => s.items).filter((i) => i.status !== "ready" && i.installable && i.token).map((i) => i.label);
}

// Проверяли не ту папку, что сохранена: загрузка и перенос идут только в рабочую.
// Ответ /api/health — уже от нового процесса: он поднялся позже нажатия «Перезапустить».
export function freshStart(health, elapsedMs) {
  return Boolean(health && typeof health.uptime_s === "number" && health.uptime_s * 1000 < elapsedMs - 500);
}

export function isPreview(report, state) {
  return Boolean(report && state && report.path !== state.path);
}
