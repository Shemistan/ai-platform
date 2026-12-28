"""Общие настройки платформы из переменных окружения (AIP_*).

Настройки вкладок читают свои модули (photo/config.py и т.д.) из того же
окружения: у фото и видео есть откат на старые имена PHOTOGEN_* / VIDEOGEN_*,
чтобы local.mk от setup-model.sh исходных сервисов продолжал работать.
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path

from aiplatform.core import settings as settings_module
from aiplatform.core.settings import Settings

DEFAULT_PORT = 8780
DEFAULT_MODELS_DIR = "/Volumes/External SSD/local_models"
FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
PACKAGE_DIR = Path(__file__).resolve().parent
SERVICE_DIR = PACKAGE_DIR.parent  # app/platform
REPO_DIR = SERVICE_DIR.parents[1]  # корень репозитория (у живого сервиса — его checkout)
ENV_FILE = ".env"  # секреты (токены ботов) в корне репозитория, в .gitignore; как narrator.telegram.ENV_FILE
ENV_FILE_ENV = "AIP_ENV_FILE"
_ENV_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def env_file(env: Mapping[str, str]) -> Path:
    return Path(pick(env, ENV_FILE_ENV) or REPO_DIR / ENV_FILE).expanduser()


def read_env_file(path: Path) -> dict[str, str]:
    """Строки KEY=VALUE файла .env (как narrator.telegram.read_env_file): # и мусор пропускаются,
    `export ` и кавычки снимаются; файла нет — пусто."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    out = {}
    for line in lines:
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not _ENV_KEY.fullmatch(key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key] = value
    return out


def load_env_file(environ: MutableMapping[str, str]) -> Path:
    """Дописывает в окружение процесса переменные из .env; заданные снаружи главнее.
    Подпроцессы (narrator, bot serve) наследуют их вместе с окружением."""
    path = env_file(environ)
    for key, value in read_env_file(path).items():
        environ.setdefault(key, value)
    return path


LOCAL_MK = "local.mk"  # app/platform/local.mk: свои пути (AIP_*), пишет и setup-model.sh; Makefile экспортирует
_MK_LINE = re.compile(r"^(AIP_[A-Z0-9_]+)\s*[:?]?=\s*(.*)$")
_MK_REF = re.compile(r"\$\((\w+)\)|\$\{(\w+)\}")


def read_local_mk(path: Path) -> dict[str, str]:
    """Переменные AIP_* из local.mk так, как их видит make: значение — как есть, кавычки не снимаются
    (`AIP_PHOTO_FLUX2_CMD="/путь/Flux2CLI"` разбирает shlex). `$(HOME)` и `${VAR}` раскрываются, как у make:
    из строк выше, затем из окружения; неизвестное — пусто. Файла нет — пусто; последняя строка главнее."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    out: dict[str, str] = {}
    for line in lines:
        if m := _MK_LINE.match(line.strip()):
            out[m[1]] = _MK_REF.sub(lambda r: out.get(r[1] or r[2]) or os.environ.get(r[1] or r[2], ""), m[2].strip())
    return out


def pick(env: Mapping[str, str], *names: str, default: str = "") -> str:
    """Первое непустое значение из имён по порядку; пусто = не задано."""
    for name in names:
        value = env.get(name)
        if value:
            return value
    return default


def flag(env: Mapping[str, str], *names: str) -> bool:
    return pick(env, *names) not in ("", "0", "false", "no")


@dataclass(frozen=True)
class Config:
    data_dir: Path
    host: str
    port: int
    backend: str  # "real" — настоящие модели и инструменты, "fake" — имитация для демо и тестов
    ffmpeg: str
    font: str
    env: Mapping[str, str] = field(default_factory=dict, repr=False)
    auth_token: str = field(default="", repr=False)  # AIP_AUTH_TOKEN: доступ не с loopback (SEC-007)
    allowed_hosts: tuple[str, ...] = ()  # AIP_ALLOWED_HOSTS: свои имена в Host помимо loopback (SEC-002)
    models_source: str = "default"  # откуда корень папки моделей: settings | env | default (PRD-036)

    @property
    def models_dir(self) -> Path:
        """Корень папки моделей: вкладка «Модели» → AIP_MODELS_DIR → внешний SSD."""
        return Path(pick(self.env, MODELS_ENV, default=DEFAULT_MODELS_DIR)).expanduser()

    @property
    def fake(self) -> bool:
        return self.backend == "fake"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def settings(self) -> Settings:
        return settings_module.at(self.data_dir)


MODELS_ENV = "AIP_MODELS_DIR"
NARRATOR_MODELS_ENV = "NARRATOR_MODELS_DIR"


def chosen_models_dir(data_dir: Path) -> str:
    """Папка, выбранная во вкладке «Модели» (settings.json → models_dir); не выбрана — пусто."""
    if not (data_dir / settings_module.FILE).is_file():
        return ""
    return settings_module.at(data_dir).load()["models_dir"]


def models_root(env: MutableMapping[str, str], data_dir: Path) -> str:
    """Корень папки моделей в env: выбранный во вкладке «Модели» (settings.json) главнее
    AIP_MODELS_DIR; narrator получает тот же корень, если ему не задан свой (свой — отличный от
    прежнего AIP_MODELS_DIR: там могут жить голоса человека). Возвращает, откуда корень."""
    chosen = chosen_models_dir(data_dir)
    if chosen:
        previous = env.get(MODELS_ENV, "")
        env[MODELS_ENV] = chosen
        if not env.get(NARRATOR_MODELS_ENV) or env[NARRATOR_MODELS_ENV] == previous:
            env[NARRATOR_MODELS_ENV] = chosen
        return "settings"
    if env.get(MODELS_ENV):
        env.setdefault(NARRATOR_MODELS_ENV, env[MODELS_ENV])
        return "env"
    return "default"


def default_font() -> str:
    return next((f for f in FONT_CANDIDATES if Path(f).is_file()), "")


# Выставляет tests/__init__.py (и наследуют подпроцессы тестов): под ним боевые
# каталоги данных запрещены — тест не должен читать чужие настройки и портить их.
TEST_GUARD_ENV = "AIP_TEST_GUARD"
LEGACY_DATA_DIR = SERVICE_DIR / "data"  # до REL-012 данные жили в рабочей копии
SERVICE_DATA_DIRS = (LEGACY_DATA_DIR, SERVICE_DIR / "data-demo")
# Данные вне рабочей копии: чистка, ветки и worktree агента их не трогают.
USER_DATA_DIR = "Library/Application Support/aiplatform"


def user_data_dir(env: Mapping[str, str]) -> Path:
    return Path(env.get("HOME") or Path.home()) / USER_DATA_DIR


def default_data_dir(env: Mapping[str, str], legacy: Path = LEGACY_DATA_DIR) -> Path:
    """AIP_DATA_DIR не задан: ~/Library/Application Support/aiplatform; пока его нет, а старый
    app/platform/data есть — старый (перенос — make migrate-data, см. README)."""
    new = user_data_dir(env)
    if not new.exists() and legacy.is_dir():
        return legacy
    return new


def data_path(env: Mapping[str, str]) -> Path:
    """Каталог данных из AIP_DATA_DIR или по умолчанию; относительный — от app/platform."""
    data_dir = Path(pick(env, "AIP_DATA_DIR", default=str(default_data_dir(env)))).expanduser()
    return data_dir if data_dir.is_absolute() else SERVICE_DIR / data_dir


def missing_volume(path: Path) -> Path | None:
    """Путь на внешнем томе (/Volumes/<том>/…), а том не подключён — сам том; иначе None.

    Без проверки сервис на отключённом SSD создал бы пустой каталог данных и работал «с нуля».
    """
    parts = Path(path).expanduser().parts
    if len(parts) < 3 or parts[:2] != ("/", "Volumes"):
        return None
    volume = Path("/Volumes", parts[2])
    return None if os.path.ismount(volume) else volume


def _guard_tests(data_dir: Path) -> None:
    if not flag(os.environ, TEST_GUARD_ENV):
        return
    guarded = {d.resolve() for d in SERVICE_DATA_DIRS} | {user_data_dir(os.environ).resolve()}
    if data_dir in guarded:
        raise RuntimeError(
            f"тесты не должны работать с боевым каталогом данных {data_dir}: "
            "задай AIP_DATA_DIR во временный каталог (tests.helpers.isolated_config)"
        )


class ConfigError(ValueError):
    """Настройки не дают безопасно стартовать: сервер не запускается."""


_AUTH_TOKEN = re.compile(r"[A-Za-z0-9._~-]{16,}")


def is_loopback(host: str) -> bool:
    """127.0.0.1, ::1, localhost — сервер виден только с этой машины."""
    host = host.strip().strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _auth(host: str, token: str) -> str:
    if token and not _AUTH_TOKEN.fullmatch(token):
        raise ConfigError(
            "AIP_AUTH_TOKEN — от 16 символов из латиницы, цифр и ._~-: "
            'python3 -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    if not is_loopback(host) and not token:
        raise ConfigError(
            f"AIP_HOST={host or '(все адреса)'} открывает платформу в сеть, а аутентификации без "
            "AIP_AUTH_TOKEN нет: любой в сети сможет публиковать в каналы и запускать агентов. "
            "Задай AIP_AUTH_TOKEN или верни AIP_HOST=127.0.0.1 и ходи через SSH-туннель или Tailscale."
        )
    return token


def load(env: Mapping[str, str] | None = None) -> Config:
    env = dict(os.environ if env is None else env)
    backend = pick(env, "AIP_BACKEND", default="real")
    if backend not in ("real", "fake"):
        raise ValueError(f"AIP_BACKEND: ожидается real или fake, получено {backend!r}")
    data_dir = data_path(env)
    if volume := missing_volume(data_dir):
        raise ConfigError(f"каталог данных {data_dir} — на диске {volume}, а он не подключён: подключи диск")
    data_dir = data_dir.resolve()
    _guard_tests(data_dir)
    host = pick(env, "AIP_HOST", default="127.0.0.1").strip()
    models_source = models_root(env, data_dir)
    return Config(
        models_source=models_source,
        auth_token=_auth(host, pick(env, "AIP_AUTH_TOKEN").strip()),
        allowed_hosts=tuple(h.strip().lower() for h in pick(env, "AIP_ALLOWED_HOSTS").split(",") if h.strip()),
        data_dir=data_dir,
        host=host,
        port=int(pick(env, "AIP_PORT", default=str(DEFAULT_PORT))),
        backend=backend,
        ffmpeg=pick(env, "AIP_FFMPEG", default="ffmpeg"),
        font=pick(env, "AIP_FONT", default=default_font()),
        env=env,
    )
