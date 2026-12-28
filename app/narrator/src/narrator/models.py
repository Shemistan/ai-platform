"""Где лежат модели: одна папка на внешнем диске, общая для всех проектов.

Папка — $NARRATOR_MODELS_DIR, по умолчанию /Volumes/External SSD/local_models.
Модели озвучки лежат в разделе tts/ (PRD-036; раскладка — aiplatform/core/layout.py
платформы), у каждой свой каталог (имена — константы ниже). Скачивает их туда
`sh tools/fetch-models.sh`, переносит из ~/.cache — `sh tools/move-models.sh`, раскладывает
по разделам вкладка «Модели» платформы.

Модели в разделе нет — берём из корня папки (раскладка до разделов), затем со старого
места в ~/.cache: до переноса и без диска всё работает как раньше. Голоса человека
(voices/) остаются в корне: это не модель.
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_ROOT = "/Volumes/External SSD/local_models"
SECTION = "tts"  # раздел озвучки в папке моделей

ESPEECH = "ESpeech-TTS-1_RL-V2"
RUACCENT = "ruaccent"
SUPERTONIC = "supertonic3"
SILERO = "silero"
VOCOS = "vocos-mel-24khz"
WHISPER = "faster-whisper-small"
# Образцы голоса для клонирования, записанные человеком: ./narrate voice <имя>.
VOICES = "voices"


def models_root() -> Path:
    return Path(os.environ.get("NARRATOR_MODELS_DIR") or DEFAULT_ROOT).expanduser()


def locate(name: str, legacy: str | None = None, env: str | None = None) -> Path:
    """Путь к модели: переменная env, раздел tts/, корень папки, старое место — что найдётся первым.

    Не нашлось нигде — путь в разделе tts/: туда модель и скачается.
    """
    explicit = os.environ.get(env) if env else None
    if explicit:
        return Path(explicit).expanduser()
    root = models_root()
    new = root / SECTION / name
    candidates = [new, root / name] + ([Path(legacy).expanduser()] if legacy else [])
    return next((p for p in candidates if p.exists()), new)


def missing_hint() -> str:
    """Что сказать человеку, когда модели нет на месте."""
    root = models_root()
    if not root.exists():
        return f"папки моделей {root} нет — подключи диск или задай $NARRATOR_MODELS_DIR"
    return "скачай один раз вне sandbox: sh tools/fetch-models.sh"
