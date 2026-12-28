"""Что нужно на самом Mac, кроме моделей (PRD-036): программа, есть ли она и как её поставить.

Сервис эти программы не ставит — показывает команду для терминала. Модели и их пайплайны
ставит сама вкладка (`setup-model.sh`): им нужны uv и, для закрытых весов, токен Hugging Face.
"""

from __future__ import annotations

import platform
import re
import shlex
import shutil
import subprocess

from aiplatform.config import Config, pick
from aiplatform.core import media
from aiplatform.studio import config as studio_config

BREW_INSTALL = '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
NODE_MIN = 22
TOKEN_ENV = "HF_TOKEN"
TOKENS_URL = "https://huggingface.co/settings/tokens"


def _check(check_id: str, label: str, ok: bool, need: str, how: str = "", detail: str = "", url: str = "") -> dict:
    return {
        "id": check_id,
        "label": label,
        "ok": ok,
        "need": need,
        "how": "" if ok else how,
        "detail": detail,
        "url": url,
    }


def _node_major(node: str) -> int | None:
    try:
        done = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = re.match(r"v(\d+)", done.stdout.strip())
    return int(found.group(1)) if found else None


def _ffmpeg_full() -> str:
    """Где лежит ffmpeg из формулы ffmpeg-full (keg-only: в PATH его нет)."""
    prefix = "/opt/homebrew/opt/ffmpeg-full"
    if brew := shutil.which("brew"):
        try:
            done = subprocess.run([brew, "--prefix", "ffmpeg-full"], capture_output=True, text=True, timeout=10)
            prefix = done.stdout.strip() or prefix
        except (OSError, subprocess.TimeoutExpired):
            pass
    return f"{prefix}/bin/ffmpeg"


def checks(config: Config, token_set: bool) -> list[dict]:
    if config.fake:  # демо: машина «готова», чтобы показать вкладку целиком
        return [_check("demo", "Демо-режим: проверки машины пропущены", True, "")]
    out = []
    mac = platform.system() == "Darwin" and platform.machine() == "arm64"
    out.append(_check("mac", "Mac на Apple Silicon", mac, "все локальные модели (MLX)", detail=platform.machine()))
    brew = shutil.which("brew") is not None
    out.append(_check("brew", "Homebrew", brew, "ставит uv, ffmpeg и Node", BREW_INSTALL, url="https://brew.sh"))
    uv = shutil.which("uv") is not None
    out.append(_check("uv", "uv", uv, "окружения моделей и движок озвучки", "brew install uv"))
    ffmpeg = media.ffmpeg_available(config.ffmpeg)
    drawtext = ffmpeg and media.has_filter(config.ffmpeg, "drawtext")
    # Готовый путь, а не $(brew --prefix …): в local.mk это переменная make, а не подстановка оболочки.
    how = "brew install ffmpeg-full" + ("" if not ffmpeg else f"  и в local.mk: AIP_FFMPEG={_ffmpeg_full()}")
    out.append(
        _check("ffmpeg", "ffmpeg-full (с drawtext)", drawtext, "сборка видео, постеры и слайды", how, config.ffmpeg)
    )
    node = shutil.which("node")
    major = _node_major(node) if node else None
    detail = f"сейчас v{major}" if major else ""
    out.append(
        _check("node", f"Node {NODE_MIN}+", bool(major and major >= NODE_MIN), "моушн-графика (HyperFrames)",
               f"brew install node@{NODE_MIN}", detail)
    )  # fmt: skip
    llm = shlex.split(pick(config.env, "AIP_LLM_CMD", default=studio_config.DEFAULT_LLM_CMD))
    claude = bool(llm) and shutil.which(llm[0]) is not None
    out.append(
        _check("claude", "Claude Code (claude)", claude, "тексты, планы и промпты студии",
               "curl -fsSL https://claude.ai/install.sh | bash  — затем один раз: claude (войти)")
    )  # fmt: skip
    out.append(
        _check("token", "Токен Hugging Face", token_set, "закрытые лицензией веса: FLUX.2, Ideogram 4, LTX-2.5",
               "создай токен типа Read и вставь его ниже, в поле «Токен Hugging Face»", url=TOKENS_URL)
    )  # fmt: skip
    return out
