"""LoRA персонажей для моделей mflux: файл в `<AIP_MODELS_DIR>/photo/loras/`, слово-триггер.

LoRA учит модель конкретному персонажу, которого она не знает по имени (гофер Go
у Krea 2 выходит серым тюленем). Обучение — `make lora L=<id>` (tools/train-lora.sh),
набор картинок с подписями лежит рядом с весами, не в git.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aiplatform.core import layout

DIR = "loras"
AUTO = "auto"  # выбрать LoRA по словам промпта (студия): keywords ∩ промпт


@dataclass(frozen=True)
class Lora:
    id: str
    label: str
    note: str
    file: str  # относительно каталога LoRA (root)
    models: tuple[str, ...]  # id моделей CATALOG, под которые обучена
    trigger: str  # слово из подписей обучения, ставится в начало промпта
    keywords: tuple[str, ...]  # по ним AUTO узнаёт персонажа в промпте (нижний регистр)
    scale: float = 1.0


def root(models_dir: Path) -> Path:
    """Каталог LoRA: photo/loras/, до переноса — loras/ в корне (core/layout.py)."""
    return layout.place(models_dir, layout.PHOTO, DIR)


CATALOG: tuple[Lora, ...] = (
    Lora(
        "go-gopher", "Гофер Go", "герой обложек дайджеста",
        "go-gopher-krea2.safetensors", ("krea-2",), "g0pher",
        keywords=("gopher", "гофер"),
    ),
)  # fmt: skip


@dataclass(frozen=True)
class AvailableLora:
    lora: Lora
    path: Path | None  # None — демо-режим без каталога моделей
    installed: bool

    @property
    def id(self) -> str:
        return self.lora.id

    def public(self) -> dict:
        lora = self.lora
        return {
            "id": lora.id,
            "label": lora.label,
            "note": lora.note,
            "models": list(lora.models),
            "installed": self.installed,
        }


def resolve(*, models_dir: Path | None, fake: bool) -> list[AvailableLora]:
    found = []
    for lora in CATALOG:
        path = None if models_dir is None else root(models_dir) / lora.file
        found.append(AvailableLora(lora, path, fake or (path is not None and path.is_file())))
    return found


def usable(found: list[AvailableLora], model_id: str) -> list[AvailableLora]:
    return [item for item in found if item.installed and model_id in item.lora.models]


def match(found: list[AvailableLora], model_id: str, prompt: str) -> AvailableLora | None:
    """LoRA, чей персонаж назван в промпте, — для AUTO. Нет такой или не установлена — None."""
    text = prompt.lower()
    return next((item for item in usable(found, model_id) if any(k in text for k in item.lora.keywords)), None)


def prompt_with_trigger(prompt: str, lora: Lora) -> str:
    return prompt if lora.trigger in prompt else f"{lora.trigger}, {prompt}"
