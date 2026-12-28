"""Общие настройки платформы: <data>/settings.json, правятся во вкладке «Настройки».

В них: что выключено (модели фото и видео, движки озвучки и отдельные
голоса — выключенное пропадает из выбора во всех вкладках и сценариях и не
принимается в запросах), расписание дайджеста, уведомления (и чат владельца
в Telegram), обновление отклика каналов, уборка старых данных и лимиты
времени процессов (`timeouts`, только руками в файле), папка моделей (`models_dir`, вкладка
«Модели»). Файл читается при каждом обращении
(с кэшем по mtime), поэтому ручная правка подхватывается без перезапуска.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from aiplatform.core import schema
from aiplatform.core.fsutil import atomic_write

FILE = "settings.json"
SCHEMA = 2  # схема settings.json (core/schema.py, ADR 0009); 2 — умолчания дайджеста в digest_defaults
KINDS = ("photo", "video", "audio", "asr")  # модели фото, модели видео, движки озвучки, расшифровка монтажа
_STORES: dict[Path, Settings] = {}
_STORES_LOCK = threading.Lock()


def at(data_dir: Path) -> Settings:
    """Один объект на файл: запись и чтение из разных вкладок идут под одним замком."""
    path = (data_dir / FILE).resolve()
    with _STORES_LOCK:
        store = _STORES.get(path)
        if store is None:
            store = _STORES[path] = Settings(path)
        return store


DIGEST_DAYS = ("yesterday", "today")  # дайджест по расписанию — за вчера или за сегодня
# Умолчания дайджеста (PRD-034): «Настройки дайджеста», для выпуска руками и по расписанию.
# None у модели и движка — не выбрано, берётся общее умолчание студии (модели зависят от машины).
DIGEST_DEFAULTS = {
    "poster_mode": "upload",
    "poster_deadline": "",  # до скольких ждать свою обложку, потом рисовать локально (PRD-002)
    "draw_images": True,
    "images_mode": "local",
    "image_model": None,
    "upscale_images": "none",
    "clips": False,
    "clips_mode": "local",
    "video_model": None,
    "voice_mode": "tts",
    "engine": None,
    "voice": "",
    "tempo": 1.25,
    "shorts": False,
    "slide_s": 8,
    "reading": "normal",
    "slide_motion": True,
    "frame": "poster",
    "branding": True,
    "ai_badge": True,
    "disclaimers": True,
    "review_text": False,
    # «Собирать с вечера»: выпуск за сегодня, новости — от конца окна вчерашнего выпуска до сбора.
    "evening": False,
}
# Допустимые значения — как в studio (service, steps, slides); совпадение держит тест.
DIGEST_CHOICES = {
    "poster_mode": ("local", "upload"),
    "images_mode": ("local", "upload"),
    "clips_mode": ("local", "upload"),
    "voice_mode": ("tts", "upload"),
    "upscale_images": ("none", "2k", "4k"),
    "tempo": (0.75, 1.0, 1.25, 1.5, 1.75, 2.0),
    "slide_s": (4, 6, 8, 10, 12),
    "reading": ("off", "normal", "slow"),
    "frame": ("landscape", "square", "poster"),
}
_DIGEST_NAMES = ("image_model", "video_model", "engine")  # имя из каталога; проверяет studio.check_settings
_SCHEDULE_MOVED = ("poster_mode", "draw_images", "clips", "shorts", "review_text")  # схема 1 → 2
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
CLEANUP_DAYS = (7, 14, 30, 60, 90)
_CHAT = re.compile(r"-?\d+|@\w+")  # личный чат владельца: id или @username
LIMIT_KINDS = ("llm", "image", "render", "video", "audio", "news", "avatar", "asr")  # виды процессов в runner.LIMITS
MAX_LIMIT_MIN = 24 * 60
MAX_POLICY_DAYS = 3650  # trim_days / archive_days уборки
MAX_FREE_GB = 10000  # cleanup.min_free_gb
REGISTRY_MAX_AGE_DAYS = 14
SCENARIO_IDS = ("digest", "article", "post")  # как studio.service.SCENARIOS


def _empty() -> dict:
    return {
        "disabled": {**{kind: [] for kind in KINDS}, "voices": {}},
        # auto_publish — только у выпуска по расписанию (PRD-030).
        "schedule": {"digest": {"enabled": False, "time": "07:00", "day": "yesterday", "auto_publish": False}},
        "notify": {"enabled": False, "telegram_chat": ""},
        "stats": {"auto": True},
        # Уборка (core/cleanup.py): days — задачи вкладок, кэш, архив и загрузки старше; trim_days —
        # через сколько дней после публикации у выпуска удаляются картинки и исходники клипов;
        # archive_days — когда опубликованный выпуск уходит в архив сам (0 — никогда);
        # min_free_gb — порог места до GPU-задач и сборки (None — 10 ГБ, в демо без проверки);
        # draft_days — неопубликованный выпуск без движения дольше уходит в архив сам (0 — никогда).
        "cleanup": {
            "auto": True,
            "days": 30,
            "trim_days": 14,
            "archive_days": 60,
            "draft_days": 7,
            "min_free_gb": None,
        },
        # Каналы по умолчанию по сценариям (PRD-005): id из channels.json; None — не заданы
        # (у дайджеста тогда VOICE_NEWS движка, если такой канал есть).
        "default_channels": {s: None for s in SCENARIO_IDS},
        "digest_defaults": dict(DIGEST_DEFAULTS),
        # Предложения на доске: false — человек нажал «Не предлагать» (PRD-003).
        "offers": {"digest_autopilot": True},
        # Реестр запрещённых организаций: ежедневная сверка в фоне и порог свежести, дни (CMP-013).
        "registry": {"auto_check": True, "max_age_days": REGISTRY_MAX_AGE_DAYS},
        # Лимиты времени процессов по виду (runner.LIMITS), минуты: {"llm": {"total": 10, "idle": 5}}.
        "timeouts": {},
        # Папка моделей, выбранная во вкладке «Модели» (PRD-036): главнее AIP_MODELS_DIR; "" — не выбрана.
        "models_dir": "",
    }


def _timeouts(raw: object) -> dict:
    out: dict = {}
    for kind, value in raw.items() if isinstance(raw, dict) else ():
        if kind not in LIMIT_KINDS or not isinstance(value, dict):
            continue
        limits = {
            name: value[name]
            for name in ("total", "idle")
            if isinstance(value.get(name), int | float)
            and not isinstance(value.get(name), bool)
            and 0 < value[name] <= MAX_LIMIT_MIN
        }
        if limits:
            out[kind] = limits
    return out


def _number(value: object, top: float) -> bool:
    """Число от 0 до top включительно (bool — не число)."""
    return isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= top


def _flag(value: object, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _section(raw: object, name: str) -> dict:
    value = raw.get(name) if isinstance(raw, dict) else None
    return value if isinstance(value, dict) else {}


def _strings(value: object) -> list[str]:
    return sorted({v for v in value if isinstance(v, str)}) if isinstance(value, list) else []


def _digest_defaults(raw: dict) -> dict:
    out = dict(DIGEST_DEFAULTS)
    for name, default in DIGEST_DEFAULTS.items():
        value = raw.get(name)
        if isinstance(default, bool):
            out[name] = _flag(value, default)
        elif name in DIGEST_CHOICES:
            if not isinstance(value, bool) and value in DIGEST_CHOICES[name]:
                out[name] = value
        elif name in _DIGEST_NAMES:
            out[name] = value if isinstance(value, str) and value else None
    if isinstance(raw.get("voice"), str):
        out["voice"] = raw["voice"]
    deadline = raw.get("poster_deadline")
    if isinstance(deadline, str) and _TIME.match(deadline):
        out["poster_deadline"] = deadline
    return out


def _move_digest_defaults(data: dict) -> dict:
    """Схема 1 → 2: постер, картинки, ролики, шортс и пауза переехали из schedule.digest в digest_defaults."""
    plan = _section(_section(data, "schedule"), "digest")
    defaults = _section(data, "digest_defaults")
    for name in _SCHEDULE_MOVED:
        if name in plan:
            defaults.setdefault(name, plan.pop(name))
    data["digest_defaults"] = defaults
    return data


def normalize(raw: object) -> dict:
    """Чужие ключи и мусор отбрасываются: битый файл не роняет платформу."""
    out = _empty()
    digest = _section(_section(raw, "schedule"), "digest")
    plan = out["schedule"]["digest"]
    plan["enabled"] = _flag(digest.get("enabled"), False)
    if isinstance(digest.get("time"), str) and _TIME.match(digest["time"]):
        plan["time"] = digest["time"]
    if digest.get("day") in DIGEST_DAYS:
        plan["day"] = digest["day"]
    plan["auto_publish"] = _flag(digest.get("auto_publish"), False)
    notify = _section(raw, "notify")
    chat = notify.get("telegram_chat")
    out["notify"]["telegram_chat"] = chat.strip() if isinstance(chat, str) and _CHAT.fullmatch(chat.strip()) else ""
    # Чат владельца задан — уведомления включены, пока человек явно не выключил.
    out["notify"]["enabled"] = _flag(notify.get("enabled"), bool(out["notify"]["telegram_chat"]))
    out["timeouts"] = _timeouts(raw.get("timeouts") if isinstance(raw, dict) else None)
    models_dir = raw.get("models_dir") if isinstance(raw, dict) else None
    if isinstance(models_dir, str) and models_dir.startswith("/") and "\n" not in models_dir:
        out["models_dir"] = models_dir.rstrip("/") or "/"
    out["stats"]["auto"] = _flag(_section(raw, "stats").get("auto"), True)
    cleanup = _section(raw, "cleanup")
    out["cleanup"]["auto"] = _flag(cleanup.get("auto"), True)
    if cleanup.get("days") in CLEANUP_DAYS:
        out["cleanup"]["days"] = cleanup["days"]
    for name in ("trim_days", "archive_days", "draft_days"):
        if _number(cleanup.get(name), MAX_POLICY_DAYS) and float(cleanup[name]).is_integer():
            out["cleanup"][name] = int(cleanup[name])
    if _number(cleanup.get("min_free_gb"), MAX_FREE_GB):
        out["cleanup"]["min_free_gb"] = cleanup["min_free_gb"]
    out["offers"]["digest_autopilot"] = _flag(_section(raw, "offers").get("digest_autopilot"), True)
    out["digest_defaults"] = _digest_defaults(_section(raw, "digest_defaults"))
    chosen = _section(raw, "default_channels")
    for scenario in SCENARIO_IDS:
        value = chosen.get(scenario)
        if isinstance(value, list):
            out["default_channels"][scenario] = list(dict.fromkeys(v for v in value if isinstance(v, str) and v))
    reg = _section(raw, "registry")
    out["registry"]["auto_check"] = _flag(reg.get("auto_check"), True)
    age = reg.get("max_age_days")
    if isinstance(age, int) and not isinstance(age, bool) and 1 <= age <= 365:
        out["registry"]["max_age_days"] = age
    disabled = raw.get("disabled") if isinstance(raw, dict) else None
    if not isinstance(disabled, dict):
        return out
    for kind in KINDS:
        out["disabled"][kind] = _strings(disabled.get(kind))
    voices = disabled.get("voices")
    if isinstance(voices, dict):
        for engine, names in voices.items():
            names = _strings(names)
            if isinstance(engine, str) and names:
                out["disabled"]["voices"][engine] = names
    return out


class Settings:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.problem: str | None = None  # файл записан более новой версией — читаем, не пишем (BE-008)
        self._lock = threading.Lock()
        self._cache: tuple[tuple[int, int], dict] | None = None

    def load(self) -> dict:
        with self._lock:
            return self._read()

    def _read(self) -> dict:
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return _empty()
        mtime = (stat.st_mtime_ns, stat.st_size)
        if self._cache and self._cache[0] == mtime:
            return json.loads(json.dumps(self._cache[1]))
        self.problem = None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            schema.upgrade(raw if isinstance(raw, dict) else {}, SCHEMA, {1: _move_digest_defaults}, where=FILE)
        except schema.TooNew as exc:  # читаем как есть, но не пишем: правки — в той, новой версии
            self.problem = f"Настройки: {exc}."
        except (OSError, ValueError):
            raw = None
        data = normalize(raw)
        self._cache = (mtime, data)
        return json.loads(json.dumps(data))

    def disabled(self, kind: str) -> set[str]:
        return set(self.load()["disabled"][kind])

    def disabled_voices(self) -> dict[str, set[str]]:
        return {engine: set(names) for engine, names in self.load()["disabled"]["voices"].items()}

    def change(self, apply) -> dict:
        """apply(data) правит копию настроек; результат пишется атомарно и возвращается."""
        with self._lock:
            data = self._read()
            if self.problem:
                raise schema.TooNew(self.problem)
            apply(data)
            data = normalize(data)
            text = json.dumps(schema.stamp(data, SCHEMA), ensure_ascii=False, indent=2)
            atomic_write(self.path, text + "\n")
            self._cache = None
            return data
