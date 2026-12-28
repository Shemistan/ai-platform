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


# Переезжают только вместе: Flux2CLI ищет энкодер в models/ рядом с flux2-swift-mlx.
TOGETHER = ({photo_models.FLUX2_DIR, FLUX2_ENCODERS},)


def plan_size_gb(path: Path) -> float | None:
    """Размер папки в ГБ; ссылка — None (не идём за ней)."""
    return None if path.is_symlink() else round(_size(path) / 1e9, 1)


def plan(root: Path, sizes: bool = True) -> Plan:
    """Что перенести из корня по разделам и что в корне чужое. Папки нет — пустой план.

    Ссылки не переносятся: os.rename по ссылке увёл бы то, на что она указывает, или сломал
    относительный путь. Из пары TOGETHER при конфликте одной не едет и вторая."""
    out = Plan()
    if not root.is_dir():
        return out
    names = known()
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        name = entry.name
        section = names.get(name)
        if section is not None and entry.is_symlink():
            out.conflicts.append({"from": name, "to": f"{section}/{name}", "why": "это ссылка — перенеси руками"})
        elif section is not None:
            target = root / section / name
            if target.exists() or target.is_symlink():
                out.conflicts.append({"from": name, "to": f"{section}/{name}", "why": "в разделе уже есть такая папка"})
            else:
                out.moves.append((name, f"{section}/{name}"))
        elif name not in KEEP and not name.startswith("."):
            gb = round(_size(entry) / 1e9, 1) if sizes and not entry.is_symlink() else None
            out.extras.append({"name": name, "gb": gb})
    blocked = {c["from"] for c in out.conflicts}
    for group in TOGETHER:
        if group & blocked:
            for src, dst in [m for m in out.moves if m[0] in group]:
                out.moves.remove((src, dst))
                why = "едет только вместе с " + ", ".join(sorted(group - {src}))
                out.conflicts.append({"from": src, "to": dst, "why": why})
    return out


def journal(root: Path) -> list[tuple[str, str]]:
    try:
        data = json.loads((root / JOURNAL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    moves = data.get("moves") if isinstance(data, dict) else None
    return [(a, b) for a, b in moves or [] if isinstance(a, str) and isinstance(b, str)]


def _inside(root: Path, rel: str) -> Path:
    """Путь внутри корня: без «..», абсолютных путей и ссылок по дороге. Последний элемент не
    раскрывается — rename двигает именно его, а не то, на что он мог бы указывать."""
    parts = Path(rel).parts
    if not parts or Path(rel).is_absolute() or ".." in parts:
        raise ValueError(f"путь вне папки моделей: {rel}")
    path = root / rel
    real_root = root.resolve()
    parent = path.parent.resolve()
    if parent != real_root and real_root not in parent.parents:
        raise ValueError(f"путь вне папки моделей: {rel}")
    return path


def _step_ok(src: str, dst: str) -> bool:
    """Шаг журнала — только «имя из проекта → его раздел»: чужой журнал не переименует что попало."""
    section = known().get(src)
    return section is not None and dst == f"{section}/{src}"


def _write_journal(root: Path, steps: list[tuple[str, str]], keep_empty: bool = False) -> None:
    if steps or keep_empty:
        text = json.dumps({"moves": steps, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, ensure_ascii=False, indent=2)
        atomic_write(root / JOURNAL, text + "\n")
    else:
        (root / JOURNAL).unlink(missing_ok=True)


def apply(root: Path) -> dict:
    """Переносит всё по плану. Возвращает сделанные шаги и конфликты; журнал — для отката.
    Шаг пишется в журнал до переименования: что бы ни сломалось, сделанное можно вернуть.
    Записать журнал нельзя — OSError до первого переноса."""
    current = plan(root, sizes=False)
    done: list[tuple[str, str]] = []
    failed: list[dict] = list(current.conflicts)
    before = journal(root)
    if current.moves:  # проба: журнал не пишется (нет места, том только для чтения) — не начинаем вовсе
        _write_journal(root, before, keep_empty=True)
    for src, dst in current.moves:
        try:
            source, target = _inside(root, src), _inside(root, dst)
            if source.is_symlink():
                raise ValueError("это ссылка — перенеси руками")
            target.parent.mkdir(exist_ok=True)
            if target.exists() or target.is_symlink():
                failed.append({"from": src, "to": dst, "why": "в разделе уже есть такая папка"})
                continue
            _write_journal(root, before + done + [(src, dst)])  # сначала запись, потом шаг
            try:
                os.rename(source, target)
            except OSError:
                _write_journal(root, before + done)
                raise
            done.append((src, dst))
        except (OSError, ValueError) as exc:
            failed.append({"from": src, "to": dst, "why": getattr(exc, "strerror", None) or str(exc)})
    if current.moves and not done and not before:  # проба осталась пустой — убрать
        (root / JOURNAL).unlink(missing_ok=True)
    return {"moved": [{"from": a, "to": b} for a, b in done], "conflicts": failed}


def undo(root: Path) -> dict:
    """Возвращает перенесённое на старые места (по журналу, с конца)."""
    steps = journal(root)
    back: list[tuple[str, str]] = []
    failed: list[dict] = []
    try:
        for src, dst in reversed(steps):
            try:
                if not _step_ok(src, dst):
                    raise ValueError("шаг не из проекта — пропущен")
                source, target = _inside(root, src), _inside(root, dst)
                if source.exists() or source.is_symlink() or not target.exists() or target.is_symlink():
                    raise ValueError("на старом месте уже что-то есть или папку убрали")
                os.rename(target, source)
                back.append((src, dst))
            except (OSError, ValueError) as exc:
                failed.append({"from": dst, "to": src, "why": getattr(exc, "strerror", None) or str(exc)})
    finally:
        _write_journal(root, [step for step in steps if step not in set(back)])
    for section in layout.SECTIONS:  # пустые разделы, созданные переносом, убираем
        with contextlib.suppress(OSError):
            (root / section).rmdir()
    return {"moved": [{"from": b, "to": a} for a, b in back], "conflicts": failed}
