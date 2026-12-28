"""Что нужно проекту и что из этого есть в папке моделей (PRD-036).

Список не свой: записи собираются из каталогов вкладок (фото, видео, расшифровка, диктор, LoRA)
и из моста narrator (`narrate bridge models` — озвучка). Своё у записи — раздел, размер (≈ ГБ,
как в README «Установка моделей»), нужен ли токен Hugging Face и чем её ставить.

Статус записи: `ready` — веса и программа на месте; `no_program` — веса есть, а программы
(окружения, бинарника) нет; `missing` — весов нет. Веса проверяются в данной папке (её можно
проверить, ещё не сохранив), программы — по настройкам сервиса (local.mk, AIP_*).
"""

from __future__ import annotations

import dataclasses
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from aiplatform.avatar import config as avatar_config
from aiplatform.avatar import models as avatar_models
from aiplatform.config import Config
from aiplatform.core import layout
from aiplatform.core.narrator import Narrator, NarratorError
from aiplatform.montage import asr
from aiplatform.montage import config as montage_config
from aiplatform.photo import config as photo_config
from aiplatform.photo import loras as photo_loras
from aiplatform.photo import models as photo_models
from aiplatform.video import config as video_config
from aiplatform.video import models as video_models

READY, NO_PROGRAM, MISSING = "ready", "no_program", "missing"
# Чем ставится запись: setup — app/platform/tools/setup-model.sh <id…>; narrator — весь набор
# основной озвучки app/narrator/tools/fetch-models.sh; narrator-mlx — ./narrate setup --mlx <id…>;
# "" — не скачивается (LoRA учит человек).
SETUP, NARRATOR, NARRATOR_MLX = "setup", "narrator", "narrator-mlx"
MOTION, LORA = "motion", "lora"  # разделы без своей папки весов
SECTIONS = (
    (layout.PHOTO, "Фото"),
    (layout.VIDEO, "Видео"),
    (layout.ASR, "Расшифровка"),
    (layout.TTS, "Озвучка"),
    (layout.AVATAR, "Диктор"),
    (MOTION, "Моушн-графика"),
    (LORA, "LoRA персонажей"),
)
TTS_PREFIX = "tts-"
LORA_PREFIX = "lora-"

# ≈ ГБ на диске (README «Установка моделей»); None — не замерено.
SIZES_GB: dict[str, float | None] = {
    "flux2-dev": 65,
    "qwen-image-2512": 26,
    "flux2-klein-9b": 32,  # веса, сжатая копия и текстовый энкодер Qwen3-8B
    "flux3-klein": 10,
    "z-image-turbo": 10,
    "krea-2": 15,
    "ideogram-4": None,
    "ltx-2.3-q4": 27,  # с энкодером Gemma 3 12B
    "ltx-2.5-q4": 27,
    "wan-2.2-t2v-q4": 27,
    "sadtalker": 3.4,  # веса и окружение
    "hyperframes": 0.5,  # с headless Chrome
    # основная озвучка: ставится одним набором fetch-models.sh (~3,7 ГБ)
    "tts-espeech": 2.6,
    "tts-vocos": 0.1,
    "tts-ruaccent": 0.3,
    "tts-supertonic": 0.2,
    "tts-silero": 0.1,
    "tts-whisper": 0.5,
}
NARRATOR_SET_GB = 3.8  # весь набор fetch-models.sh: сумма tts-* выше
PIPELINE_GB = 1.0  # окружение mlx-audio расшифровки ставится один раз на все её модели
# Закрытые лицензией веса: страница, где принять условия, и токен HF_TOKEN для загрузки.
LICENSES = {
    "flux2-dev": "https://huggingface.co/black-forest-labs/FLUX.2-dev",
    "flux2-klein-9b": "https://huggingface.co/black-forest-labs/FLUX.2-klein-9B",
    "ideogram-4": "https://huggingface.co/mflux-community/ideogram-4-mflux-q4",
    "ltx-2.5-q4": "https://huggingface.co/dgrauet/ltx-2.5-mlx-q4",
}
# «Основной набор»: модели по умолчанию платформы — постеры и слайды, ролики, расшифровка,
# озвучка дайджеста и моушн-вставки.
RECOMMENDED = (
    "z-image-turbo",
    "ltx-2.5-q4",
    asr.DEFAULT_ID,
    "tts-espeech",
    "tts-vocos",
    "tts-ruaccent",
    "tts-supertonic",
    "tts-silero",
    "tts-whisper",
    "tts-drama3",
    "hyperframes",
)


@dataclass
class Item:
    id: str
    section: str
    label: str
    status: str
    path: str = ""
    note: str = ""
    detail: str = ""  # чего не хватает — словами
    size_gb: float | None = None
    token: bool = False
    license_url: str = ""
    installer: str = ""
    install_id: str = ""
    recommended: bool = False

    def public(self) -> dict:
        out = dataclasses.asdict(self)
        out.pop("install_id")
        out["installable"] = bool(self.installer)
        return out


@dataclass
class Scan:
    root: Path
    items: list[Item] = field(default_factory=list)
    narrator_error: str = ""  # мост narrator не ответил: раздел «Озвучка» неполный

    def get(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)

    def sections(self) -> list[dict]:
        out = []
        for section, label in SECTIONS:
            items = [i.public() for i in self.items if i.section == section]
            entry = {"id": section, "label": label, "items": items}
            if section == layout.TTS and self.narrator_error:
                entry["error"] = self.narrator_error
            if items or entry.get("error"):
                out.append(entry)
        return out


def _status(weights: bool, program: bool) -> str:
    if not weights:
        return MISSING
    return READY if program else NO_PROGRAM


def _item(model_id: str, section: str, label: str, weights: bool, program: bool, **kw) -> Item:
    return Item(
        id=model_id,
        section=section,
        label=label,
        status=_status(weights, program),
        size_gb=SIZES_GB.get(model_id),
        token=model_id in LICENSES,
        license_url=LICENSES.get(model_id, ""),
        installer=kw.pop("installer", SETUP),
        install_id=kw.pop("install_id", model_id),
        recommended=model_id in RECOMMENDED,
        **kw,
    )


def _photo(config: Config, root: Path) -> list[Item]:
    cfg = photo_config.load(config)
    out = []
    for model in photo_models.CATALOG:
        weights = photo_models.marker(model, root).is_file()
        program = cfg.runner_available(model.backend)
        detail = "" if program or not weights else "нет пайплайна (mflux или Flux2CLI)"
        path = str(photo_models.weights_dir(model, root))
        out.append(
            _item(model.id, layout.PHOTO, model.label, weights, program, path=path, note=model.note, detail=detail)
        )
    return out


# Файлы режима --distilled — те же списки, что в setup-model.sh (сверяет тест): оборванная
# загрузка оставляет каталог, но не все файлы. У Wan готовность — подкаталог q4/.
VIDEO_FILES = {
    "ltx-2.3-q4": [
        "transformer-distilled-1.1.safetensors",
        "connector.safetensors",
        "vae_encoder.safetensors",
        "vae_decoder.safetensors",
        "audio_vae.safetensors",
        "vocoder.safetensors",
        "spatial_upscaler_x2_v1_1.safetensors",
    ],
    "ltx-2.5-q4": [
        "transformer-distilled.safetensors",
        "connector.safetensors",
        "text_encoder.safetensors",
        "duration_head.safetensors",
        "vae_encoder_conv.safetensors",
        "vae_decoder_conv.safetensors",
        "audio_vae.safetensors",
        "vocoder.safetensors",
        "spatial_upscaler_x2_v1_0.safetensors",
        "chat_template.jinja",
    ],
}


def _video_weights(model_id: str, folder: Path) -> bool:
    files = VIDEO_FILES.get(model_id)
    if files is None:
        return folder.is_dir()
    return all((folder / name).is_file() for name in files)


def _gemma_cached(config: Config) -> bool:
    """Энкодер LTX-2.3 в кэше Hugging Face: пайплайн берёт его оттуда, setup-model.sh его не качает."""
    env = config.env
    hf_home = Path(env.get("HF_HOME") or Path(env.get("HOME") or Path.home()) / ".cache" / "huggingface")
    return (hf_home / "hub" / f"models--mlx-community--{video_models.GEMMA_DIR}" / "snapshots").is_dir()


def _video(config: Config, root: Path) -> list[Item]:
    cfg = video_config.load(config)
    gemma = layout.place(root, layout.VIDEO, video_models.GEMMA_DIR).is_dir() or _gemma_cached(config)
    out = []
    for model in video_models.CATALOG:
        folder = video_models.weights_dir(model, root)
        weights = _video_weights(model.id, folder / model.subdir)
        detail = ""
        if weights and model.id == "ltx-2.3-q4" and not gemma:
            weights, detail = False, f"нет текстового энкодера {video_models.GEMMA_DIR}"
        cmd = cfg.wan_cmd if model.pipeline == "wan" else cfg.ltx_cmd
        program = cfg.fake or shutil.which(cmd[0]) is not None
        if weights and not program:
            detail = "нет пайплайна " + ("Wan" if model.pipeline == "wan" else "ltx-2-mlx")
        out.append(
            _item(
                model.id, layout.VIDEO, model.label, weights, program, path=str(folder), note=model.note, detail=detail
            )
        )
    return out


def _asr(config: Config, root: Path) -> list[Item]:
    cfg = dataclasses.replace(montage_config.load(config), models_dir=root)
    program = cfg.asr_available()

    def complete(weights: asr.Weights, folder: Path) -> bool:
        return all((folder / name).is_file() for name in weights.files)

    out = []
    for model in asr.CATALOG:
        folder = asr.weights_dir(cfg, model.weights)
        lacking = [w.repo for w in (model.weights, model.aligner) if w and not complete(w, asr.weights_dir(cfg, w))]
        if model.processor is not None and not complete(model.processor, folder):
            lacking.append(f"токенизатор {model.processor.repo}")
        detail = ("нет: " + ", ".join(lacking)) if lacking else ("" if program else "нет окружения mlx-audio")
        item = _item(model.id, layout.ASR, model.label, not lacking, program, path=str(folder), note=model.note)
        item.detail = detail
        item.size_gb = round(model.size_gb + (0 if program else PIPELINE_GB), 1)
        out.append(item)
    return out


def _avatar(config: Config, root: Path) -> list[Item]:
    cfg = avatar_config.load(config)
    folder = layout.place(root, layout.AVATAR, avatar_config.WEIGHTS_DIR)
    weights = all((folder / name).is_file() for name in avatar_models.SADTALKER_FILES)
    program = cfg.runner_available()
    return [
        _item(
            model.id,
            layout.AVATAR,
            model.label,
            weights,
            program,
            path=str(folder),
            note=model.note,
            detail="" if program or not weights else f"нет окружения SadTalker ({cfg.sadtalker_home})",
        )
        for model in avatar_models.CATALOG
    ]


def _motion(config: Config) -> list[Item]:
    cfg = montage_config.load(config)
    ok = cfg.hyperframes_available()
    note = "HTML + GSAP → прозрачный ролик: вставки «Монтажа» и вкладка «Моушн»; нужен Node 22+"
    return [_item("hyperframes", MOTION, "HyperFrames", ok, ok, note=note, path=" ".join(cfg.hyperframes_cmd))]


def _loras(root: Path) -> list[Item]:
    found = photo_loras.resolve(models_dir=root, fake=False)
    return [
        Item(
            id=LORA_PREFIX + lora.id,
            section=LORA,
            label=lora.lora.label,
            status=READY,
            path=str(lora.path),
            note="обучается своей командой: make lora L=" + lora.id,
        )
        for lora in found
        if lora.installed
    ]


def _tts(narrator: Narrator) -> tuple[list[Item], str]:
    try:
        view = narrator.bridge("models")
    except NarratorError as exc:
        return [], f"{exc} Озвучка ставится командой: cd app/narrator && uv sync"
    out = []
    for entry in view.get("main") or []:
        item_id = TTS_PREFIX + str(entry.get("id"))
        exists = bool(entry.get("exists"))
        note = "ставится набором основной озвучки (≈ 3,8 ГБ)"
        out.append(
            _item(
                item_id,
                layout.TTS,
                str(entry.get("label")),
                exists,
                True,
                path=str(entry.get("path") or ""),
                note=note,
                installer=NARRATOR,
                install_id="main",
            )
        )
    for entry in view.get("mlx") or []:
        item_id = TTS_PREFIX + str(entry.get("id"))
        problem = str(entry.get("problem") or "")
        downloaded = bool(entry.get("downloaded"))
        item = _item(
            item_id,
            layout.TTS,
            str(entry.get("label")),
            downloaded,
            downloaded and not problem,
            note=str(entry.get("note") or ""),
            detail=problem if downloaded else "",
            installer=NARRATOR_MLX,
            install_id=str(entry.get("id")),
        )
        size = entry.get("size_gb")
        item.size_gb = size if isinstance(size, int | float) else None
        out.append(item)
    return out, ""


def scan(config: Config, root: Path, narrator: Narrator | None) -> Scan:
    """Записи всех разделов для папки root."""
    result = Scan(root)
    result.items += _photo(config, root) + _video(config, root) + _asr(config, root)
    if narrator is not None:
        tts, result.narrator_error = _tts(narrator)
        result.items += tts
    result.items += _avatar(config, root) + _motion(config) + _loras(root)
    return result


def size_of(items: list[Item]) -> float:
    """Сколько места займут записи: набор основной озвучки качается целиком — его размер один раз;
    неизвестный размер — 0."""
    total = sum(item.size_gb or 0 for item in items if item.installer != NARRATOR)
    if any(item.installer == NARRATOR for item in items):
        total += NARRATOR_SET_GB
    return round(total, 1)
