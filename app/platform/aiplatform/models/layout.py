"""Порядок в папке моделей (PRD-036): перенос старой раскладки «всё в корне» по разделам.

План — что из корня переедет в какой раздел (`core/layout.py`). Применение — `os.rename`
внутри одной папки: на том же диске это мгновенно, без копирования. Существующую цель не
трогаем — шаг уходит в конфликты. Сделанные шаги пишутся в `<корень>/.aip-layout.json`,
откат — те же шаги в обратную сторону. Чего проект не знает, остаётся на месте и показывается
как «не из проекта».
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from aiplatform.core import layout
from aiplatform.core.fsutil import atomic_write
from aiplatform.photo import loras as photo_loras
from aiplatform.photo import models as photo_models
from aiplatform.video import models as video_models

JOURNAL = ".aip-layout.json"
# Имена моделей озвучки — как в app/narrator/src/narrator/models.py и mlx_engines.CACHE_DIR
# (совпадение держит тест): платформа раскладывает их сама, движок ищет в tts/.
TTS_NAMES = (
    "ESpeech-TTS-1_RL-V2",
    "vocos-mel-24khz",
    "ruaccent",
    "supertonic3",
    "silero",
    "faster-whisper-small",
    "mlx-audio",
)
# Текстовый энкодер Klein: Flux2CLI держит его в каталоге models/ рядом с flux2-swift-mlx.
FLUX2_ENCODERS = "models"
# Что лежит в корне по праву: разделы, голоса человека, журнал переноса, служебное macOS.
KEEP = {*layout.SECTIONS, layout.VOICES, JOURNAL, ".DS_Store", ".Spotlight-V100", ".Trashes", ".fseventsd"}


def known() -> dict[str, str]:
    """Имя в корне (старая раскладка) → раздел."""
    out = {m.weights: layout.PHOTO for m in photo_models.CATALOG if m.weights}
    out |= {
        photo_models.FLUX2_DIR: layout.PHOTO,
        FLUX2_ENCODERS: layout.PHOTO,
        photo_models.CACHE_DIR: layout.PHOTO,
        photo_loras.DIR: layout.PHOTO,
        video_models.GEMMA_DIR: layout.VIDEO,
        "SadTalker": layout.AVATAR,
    }
    out |= {m.repo.rsplit("/", 1)[1]: layout.VIDEO for m in video_models.CATALOG}
    out |= {name: layout.TTS for name in TTS_NAMES}
    return out


@dataclass
class Plan:
    moves: list[tuple[str, str]] = field(default_factory=list)  # относительные пути: откуда, куда
    conflicts: list[dict] = field(default_factory=list)
    extras: list[dict] = field(default_factory=list)  # не из проекта: имя и размер

    def public(self) -> dict:
        return {
            "moves": [{"from": a, "to": b} for a, b in self.moves],
            "conflicts": self.conflicts,
            "extras": self.extras,
        }


def _size(path: Path) -> int:
    if path.is_symlink() or not path.is_dir():
        return path.lstat().st_size if path.exists() or path.is_symlink() else 0
    total = 0
    for folder, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(folder) / name).lstat().st_size
            except OSError:
                continue
    return total


def plan(root: Path, sizes: bool = True) -> Plan:
    """Что перенести из корня по разделам и что в корне чужое. Папки нет — пустой план."""
    out = Plan()
    if not root.is_dir():
        return out
    names = known()
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        name = entry.name
        section = names.get(name)
        if section is not None:
            target = root / section / name
            if target.exists():
                out.conflicts.append({"from": name, "to": f"{section}/{name}", "why": "в разделе уже есть такая папка"})
            else:
                out.moves.append((name, f"{section}/{name}"))
        elif name not in KEEP and not name.startswith("."):
            out.extras.append({"name": name, "gb": round(_size(entry) / 1e9, 1) if sizes else None})
    return out


def journal(root: Path) -> list[tuple[str, str]]:
    try:
        data = json.loads((root / JOURNAL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    moves = data.get("moves") if isinstance(data, dict) else None
    return [(a, b) for a, b in moves or [] if isinstance(a, str) and isinstance(b, str)]


def _inside(root: Path, rel: str) -> Path:
    """Путь из журнала — только внутри корня: чужой журнал не уведёт переименование наружу."""
    path = (root / rel).resolve()
    if root.resolve() not in path.parents:
        raise ValueError(f"путь вне папки моделей: {rel}")
    return path


def apply(root: Path) -> dict:
    """Переносит всё по плану. Возвращает сделанные шаги и конфликты; журнал — для отката."""
    current = plan(root, sizes=False)
    done: list[tuple[str, str]] = []
    failed: list[dict] = list(current.conflicts)
    for src, dst in current.moves:
        source, target = _inside(root, src), _inside(root, dst)
        try:
            target.parent.mkdir(exist_ok=True)
            if target.exists():
                failed.append({"from": src, "to": dst, "why": "в разделе уже есть такая папка"})
                continue
            os.rename(source, target)
            done.append((src, dst))
        except OSError as exc:
            failed.append({"from": src, "to": dst, "why": exc.strerror or str(exc)})
    if done:
        steps = journal(root) + done
        text = json.dumps({"moves": steps, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, ensure_ascii=False, indent=2)
        atomic_write(root / JOURNAL, text + "\n")
    return {"moved": [{"from": a, "to": b} for a, b in done], "conflicts": failed}


def undo(root: Path) -> dict:
    """Возвращает перенесённое на старые места (по журналу, с конца)."""
    steps = journal(root)
    back: list[tuple[str, str]] = []
    failed: list[dict] = []
    for src, dst in reversed(steps):
        source, target = _inside(root, src), _inside(root, dst)
        if source.exists() or not target.exists():
            failed.append({"from": dst, "to": src, "why": "на старом месте уже что-то есть или папку убрали"})
            continue
        try:
            os.rename(target, source)
            back.append((dst, src))
        except OSError as exc:
            failed.append({"from": dst, "to": src, "why": exc.strerror or str(exc)})
    undone = {(dst, src) for src, dst in back}
    left = [step for step in steps if step not in undone]
    if left:
        text = json.dumps({"moves": left, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, ensure_ascii=False, indent=2)
        atomic_write(root / JOURNAL, text + "\n")
    else:
        (root / JOURNAL).unlink(missing_ok=True)
    for section in layout.SECTIONS:  # пустые разделы, созданные переносом, убираем
        with contextlib.suppress(OSError):
            (root / section).rmdir()
    return {"moved": [{"from": a, "to": b} for a, b in back], "conflicts": failed}
