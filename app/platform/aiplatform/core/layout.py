"""Раскладка папки моделей по разделам (PRD-036): `<корень>/<раздел>/<модель>`.

Раньше модели лежали прямо в корне. Чтобы старая раскладка работала до переноса (вкладка
«Модели», `models/layout.py`), путь ищется так: новый `корень/раздел/имя`, если он есть; иначе
старый `корень/имя`, если есть он; иначе новый — туда ставится новая модель. Та же функция
есть на sh в `tools/setup-model.sh` и `app/narrator/tools/fetch-models.sh` (`place`).
"""

from __future__ import annotations

from pathlib import Path

PHOTO = "photo"
VIDEO = "video"
ASR = "asr"  # расшифровка: веса и раньше лежали в asr/
TTS = "tts"  # озвучка narrator; раздел знает и narrator/models.py
AVATAR = "avatar"
SECTIONS = (PHOTO, VIDEO, ASR, TTS, AVATAR)
VOICES = "voices"  # записи голоса человека: остаются в корне, это не модель


def place(root: Path, section: str, name: str) -> Path:
    """Где лежит (или будет лежать) `name` раздела `section`."""
    new = root / section / name
    if new.exists():
        return new
    old = root / name
    return old if old.exists() else new
