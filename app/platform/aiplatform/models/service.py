"""Вкладка «Модели» (PRD-036), API под /api/models/.

Папка моделей: выбрать (settings.json → models_dir, применяется перезапуском), проверить любую
папку до сохранения, увидеть по разделам, что найдено, а чего нет, и скачать недостающее —
по одной, все недостающие или основной набор. Качают существующие скрипты фоновыми задачами
(`setup-model.sh`, `make models` / `make models-mlx` движка). Рядом — что нужно на самом Mac,
токен Hugging Face (в `.env` корня, наружу не отдаётся) и перенос старой раскладки по разделам.
"""

from __future__ import annotations

import dataclasses
import os
import re
import shutil
import sys
import threading
from http import HTTPStatus
from pathlib import Path

from aiplatform import config as config_module
from aiplatform.config import Config
from aiplatform.core import fsutil, perms
from aiplatform.core import narrator as narrator_module
from aiplatform.core import tasks as tasks_module
from aiplatform.core.http import HttpError, Request, bad_request, found, not_found
from aiplatform.models import catalog, system
from aiplatform.models import layout as layout_module

PREFIX = "models"
URL_BASE = f"/api/{PREFIX}"
KIND = "install"
FAKE_ROOT = "fake-models"  # демо: своя папка в данных, настоящий SSD не трогаем
FAKE_SETUP = Path(__file__).resolve().parent.parent / "fakes" / "fake_setup.py"
SETUP_SCRIPT = config_module.SERVICE_DIR / "tools" / "setup-model.sh"
TOKEN_RE = re.compile(r"^hf_[A-Za-z0-9]{20,}$")
MAX_PATH = 1024
FREE_MARGIN = 1.05  # запас к размеру загрузки: распаковка, временные файлы
# Узкие переменные главнее общего корня: вкладка предупреждает, если они смотрят не туда.
OVERRIDES = ("AIP_VIDEO_MODELS_DIR", "VIDEOGEN_MODELS_DIR", "AIP_MONTAGE_MODELS_DIR", "AIP_AVATAR_MODELS_DIR")
INSTALL_SETS = ("missing", "recommended")


def _progress(line: str) -> str | None:
    """Строка вывода скрипта → этап: «→ скачиваю…», «== Модель», «✓ … установлена»."""
    text = line.strip()
    if text.startswith(("→", "✓")):
        return text.lstrip("→✓ ")[:100]
    if text.startswith("=="):
        return text.strip("= ")[:100]
    return None


class ModelsModule:
    prefix = PREFIX
    label = "Модели"

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.platform: Config = ctx.config
        self.narrator = narrator_module.load(ctx.config)
        self.tasks = tasks_module.Tasks(ctx.config.data_dir / "models" / "tasks")
        self.started_root = self.root()
        self._local_mk = self._local_mk_mtime()
        self._lock = threading.Lock()

    # --- корень ---

    def saved(self) -> str:
        return self.platform.settings.load()["models_dir"]

    def root(self) -> Path:
        """Папка, с которой работает сервис сейчас. В демо без своей — папка в данных демо."""
        if self.platform.fake and self.platform.models_source != "settings":
            return self.platform.data_dir / FAKE_ROOT
        return self.platform.models_dir

    def _local_mk_mtime(self) -> float:
        try:
            return (config_module.SERVICE_DIR / config_module.LOCAL_MK).stat().st_mtime
        except OSError:
            return 0.0

    def _restart_needed(self) -> str:
        """Почему нужен перезапуск: новая папка ещё не применена или установка дописала local.mk."""
        saved = self.saved()
        if saved and Path(saved) != self.started_root:
            return "Новая папка моделей применится после перезапуска."
        if self._local_mk_mtime() > self._local_mk:
            return "Установка записала пути к программам — перезапусти сервис, чтобы их подхватить."
        return ""

    @staticmethod
    def _checked_path(payload: object) -> Path:
        value = payload.get("path") if isinstance(payload, dict) else None
        if not isinstance(value, str) or not value.strip():
            raise bad_request("Укажи путь к папке моделей.")
        value = value.strip()
        if len(value) > MAX_PATH or "\0" in value or "\n" in value:
            raise bad_request("Путь к папке слишком длинный или с недопустимыми символами.")
        path = Path(value).expanduser()
        if not path.is_absolute():
            raise bad_request("Нужен полный путь, например /Volumes/External SSD/local_models.")
        return path

    @staticmethod
    def _where(path: Path) -> dict:
        volume = config_module.missing_volume(path)
        probe = path
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        free = shutil.disk_usage(probe).free / 1e9 if probe.exists() else None
        return {
            "path": str(path),
            "exists": path.is_dir(),
            "volume_missing": str(volume) if volume else "",
            "free_gb": round(free, 1) if free is not None and not volume else None,
        }

    # --- отчёт ---

    def _narrator_for(self, root: Path) -> narrator_module.Narrator:
        if self.platform.fake:
            return self.narrator  # у фейка свои модели озвучки — в его данных
        env = {**self.narrator.env, config_module.NARRATOR_MODELS_ENV: str(root)}
        return dataclasses.replace(self.narrator, env=env)

    def scan(self, root: Path) -> catalog.Scan:
        return catalog.scan(self.platform, root, self._narrator_for(root))

    def report(self, root: Path) -> dict:
        where = self._where(root)
        scan = self.scan(root) if where["exists"] else catalog.Scan(root)
        missing = [i for i in scan.items if i.status != catalog.READY and i.installer]
        plan = layout_module.plan(root) if where["exists"] else layout_module.Plan()
        found_n = sum(1 for i in scan.items if i.status == catalog.READY and i.section != catalog.LORA)
        total = sum(1 for i in scan.items if i.section != catalog.LORA)
        return where | {
            "sections": scan.sections() if where["exists"] else [],
            "found": found_n,
            "total": total,
            "empty": where["exists"] and not any(i.status != catalog.MISSING for i in scan.items),
            "missing_gb": catalog.size_of(missing),
            "recommended_gb": catalog.size_of([i for i in missing if i.recommended]),
            "layout": plan.public() | {"journal": bool(layout_module.journal(root))},
        }

    def token_file(self) -> Path:
        if self.platform.fake:
            return self.platform.data_dir / "demo-secrets"
        return config_module.env_file(self.platform.env)

    def token(self) -> str:
        own = config_module.read_env_file(self.token_file()).get(system.TOKEN_ENV, "")
        return own or ("" if self.platform.fake else os.environ.get(system.TOKEN_ENV, ""))

    def state(self) -> dict:
        root = self.root()
        saved = self.saved()
        env = self.platform.env
        overrides = [
            {"name": name, "value": env[name]}
            for name in OVERRIDES
            if env.get(name) and Path(env[name]).expanduser() != root
        ]
        return self.report(root) | {
            "source": "settings" if saved else self.platform.models_source,
            "saved": saved,
            "running": str(self.started_root),
            "restart_needed": self._restart_needed(),
            "restart_supported": self.ctx.restart is not None,
            "system": system.checks(self.platform, bool(self.token())),
            "token_set": bool(self.token()),
            "overrides": overrides,
            "tasks": self.tasks.list(kind=KIND)[:5],
        }

    # --- действия ---

    def _busy(self) -> str:
        holder = self.ctx.gate.holder()
        if holder:
            return f"Сейчас работает модель ({holder}) — дождись конца."
        if self.tasks.busy(kind=KIND):
            return "Идёт загрузка моделей — дождись конца или отмени её."
        return ""

    def save_root(self, payload: object) -> dict:
        path = self._checked_path(payload)
        if volume := config_module.missing_volume(path):
            raise bad_request(f"Диск {volume} не подключён — подключи его и попробуй снова.")
        if not path.is_dir():
            raise bad_request(f"Папки {path} нет. Создай её в Finder или выбери другую.")
        self.platform.settings.change(lambda data: data.update(models_dir=str(path)))
        return self.state()

    def restart(self) -> dict:
        if self.ctx.restart is None:
            raise HttpError(HTTPStatus.CONFLICT, "Перезапусти сервис сам: Ctrl+C в терминале и снова make run.")
        if busy := self._busy():
            raise HttpError(HTTPStatus.CONFLICT, busy)
        threading.Timer(0.5, self.ctx.restart).start()  # ответ успевает уйти до остановки
        return {"restarting": True}

    def _selected(self, scan: catalog.Scan, payload: object) -> list[catalog.Item]:
        payload = payload if isinstance(payload, dict) else {}
        wanted = payload.get("set")
        missing = [i for i in scan.items if i.status != catalog.READY and i.installer]
        if wanted in INSTALL_SETS:
            return [i for i in missing if wanted == "missing" or i.recommended]
        ids = payload.get("ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            raise bad_request("Выбери модели: ids — список id или set: missing | recommended.")
        chosen = []
        for item_id in dict.fromkeys(ids):
            item = scan.get(item_id)
            if item is None or not item.installer:
                raise bad_request(f"Модель «{item_id}» не скачивается отсюда.")
            chosen.append(item)
        return chosen

    def _env(self, root: Path) -> dict[str, str]:
        env = {
            config_module.MODELS_ENV: str(root),
            config_module.NARRATOR_MODELS_ENV: str(root),
            "PYTHON": sys.executable,
            "PYTHONPATH": str(config_module.SERVICE_DIR),
        }
        if token := self.token():
            env[system.TOKEN_ENV] = token
        return env

    def _specs(self, items: list[catalog.Item], root: Path) -> list[tasks_module.Spec]:
        env = self._env(root)
        specs = []
        setup = list(dict.fromkeys(i.install_id for i in items if i.installer == catalog.SETUP))
        if setup:
            argv = (
                [sys.executable, str(FAKE_SETUP), *setup] if self.platform.fake else ["sh", str(SETUP_SCRIPT), *setup]
            )
            title = "Скачать: " + ", ".join(setup)
            specs.append(self._spec(title, argv, config_module.SERVICE_DIR, env, "setup"))
        if any(i.installer == catalog.NARRATOR for i in items):
            argv = self.narrator.make("models")
            specs.append(self._spec("Скачать основную озвучку (≈ 3,8 ГБ)", argv, self.narrator.cwd, env, "narrator"))
        mlx = list(dict.fromkeys(i.install_id for i in items if i.installer == catalog.NARRATOR_MLX))
        if mlx:
            argv = self.narrator.make("models-mlx", E=" ".join(mlx))
            specs.append(self._spec("Скачать озвучку: " + ", ".join(mlx), argv, self.narrator.cwd, env, "narrator-mlx"))
        return specs

    def _spec(self, title: str, argv: list[str], cwd: Path | None, env: dict, target: str) -> tasks_module.Spec:
        return tasks_module.Spec(
            kind=KIND,
            title=title,
            argv=argv,
            cwd=cwd,
            env={**self.narrator.env, **env},
            target=target,
            hint="Проверь сеть и что в терминале работает: uv --version.",
            progress=_progress,
        )

    def install(self, payload: object) -> dict:
        with self._lock:
            root = self.root()
            if volume := config_module.missing_volume(root):
                raise HttpError(HTTPStatus.CONFLICT, f"Диск {volume} не подключён — качать некуда.")
            if self.tasks.busy(kind=KIND):
                raise HttpError(HTTPStatus.CONFLICT, "Загрузка уже идёт — дождись конца или отмени её.")
            try:
                root.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise HttpError(HTTPStatus.CONFLICT, f"Не могу создать папку {root}: {exc.strerror}.") from exc
            scan = self.scan(root)
            items = self._selected(scan, payload)
            skipped = []
            if not self.token():
                skipped = [i.label for i in items if i.token]
                items = [i for i in items if not i.token]
            if not items:
                why = "нужен токен Hugging Face" if skipped else "всё уже скачано"
                raise HttpError(HTTPStatus.CONFLICT, f"Качать нечего: {why}.", {"skipped": skipped})
            need = catalog.size_of(items) * FREE_MARGIN
            free = shutil.disk_usage(root).free / 1e9
            if need > free:
                raise HttpError(
                    HTTPStatus.CONFLICT,
                    f"Не хватает места: нужно ≈ {need:.0f} ГБ, свободно {free:.0f} ГБ. "
                    "Освободи место или выбери меньше.",
                    {"need_gb": round(need, 1), "free_gb": round(free, 1)},
                )
            started = [self.tasks.start(spec) for spec in self._specs(items, root)]
            return {"tasks": started, "skipped": skipped}

    def set_token(self, payload: object) -> dict:
        value = payload.get("token") if isinstance(payload, dict) else None
        value = value.strip() if isinstance(value, str) else ""
        if not TOKEN_RE.fullmatch(value):
            raise bad_request("Это не похоже на токен Hugging Face: он начинается с hf_.")
        _write_env_line(self.token_file(), system.TOKEN_ENV, value)
        if not self.platform.fake:
            os.environ[system.TOKEN_ENV] = value
        return {"token_set": True}

    def drop_token(self) -> dict:
        _write_env_line(self.token_file(), system.TOKEN_ENV, None)
        if not self.platform.fake:
            os.environ.pop(system.TOKEN_ENV, None)
        return {"token_set": bool(self.token())}

    def layout_action(self, action: str) -> dict:
        root = self.root()
        if not root.is_dir():
            raise HttpError(HTTPStatus.CONFLICT, f"Папки {root} нет — переносить нечего.")
        with self._lock:  # тот же замок, что у install: загрузка не начнётся посреди переноса
            if busy := self._busy():
                raise HttpError(HTTPStatus.CONFLICT, busy)
            result = layout_module.apply(root) if action == "apply" else layout_module.undo(root)
        return result | {"state": self.state()}

    # --- маршруты ---

    def handle(self, req: Request) -> None:
        match (req.method, req.sub):
            case ("GET", ["state"]):
                return req.send_json(self.state())
            case ("POST", ["check"]):
                return req.send_json(self.report(self._checked_path(req.json())))
            case ("POST", ["root"]):
                return req.send_json(self.save_root(req.json()))
            case ("POST", ["restart"]):
                return req.send_json(self.restart(), HTTPStatus.ACCEPTED)
            case ("POST", ["install"]):
                return req.send_json(self.install(req.json()), HTTPStatus.ACCEPTED)
            case ("GET", ["tasks", task_id]):
                return req.send_json(found(self.tasks.get(task_id)))
            case ("POST", ["tasks", task_id, "cancel"]):
                return req.send_json(found(self.tasks.cancel(task_id)))
            case ("POST", ["token"]):
                return req.send_json(self.set_token(req.json()))
            case ("POST", ["token", "delete"]):
                return req.send_json(self.drop_token())
            case ("GET", ["layout"]):
                return req.send_json(layout_module.plan(self.root()).public())
            case ("POST", ["layout", action]) if action in ("apply", "undo"):
                return req.send_json(self.layout_action(action))
            case _:
                raise not_found()

    # --- протокол модуля ---

    def describe(self) -> dict:
        return {}

    def problems(self) -> list[str]:
        return []

    def close(self) -> None:
        self.tasks.close()


def _write_env_line(path: Path, key: str, value: str | None) -> None:
    """Строка KEY=value в файле секретов: прежняя с тем же ключом убирается, остальные — как были.
    value None — только убрать. Файл — только владельцу (как токен бота)."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    kept = [line for line in lines if line.strip().removeprefix("export ").partition("=")[0].strip() != key]
    if value is not None:
        kept.append(f"{key}={value}")
    fsutil.atomic_write(path, "\n".join(kept) + ("\n" if kept else ""), mode=perms.PRIVATE_FILE)
