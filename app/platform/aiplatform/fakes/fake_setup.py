"""Имитация tools/setup-model.sh для демо и тестов вкладки «Модели» (PRD-036).

`fake_setup.py <id…>` в папке AIP_MODELS_DIR: печатает шаги, как настоящий скрипт, и кладёт
файлы-отметки туда, где их ищет сервис (раздел модели, core/layout.py). Сеть не нужна.
FAKE_SETUP_FAIL=<id> — модель «не скачалась»: код 1 и причина в выводе.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from aiplatform.avatar import config as avatar_config
from aiplatform.avatar import models as avatar_models
from aiplatform.core import layout
from aiplatform.models import catalog
from aiplatform.montage import asr
from aiplatform.photo import models as photo_models
from aiplatform.video import models as video_models


def touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def install(root: Path, model_id: str) -> bool:
    photo = next((m for m in photo_models.CATALOG if m.id == model_id), None)
    if photo:
        touch(photo_models.marker(photo, root))
        return True
    video = next((m for m in video_models.CATALOG if m.id == model_id), None)
    if video:
        folder = video_models.weights_dir(video, root) / video.subdir
        folder.mkdir(parents=True, exist_ok=True)
        for name in catalog.VIDEO_FILES.get(video.id, ()):
            touch(folder / name)
        if video.id == "ltx-2.3-q4":
            layout.place(root, layout.VIDEO, video_models.GEMMA_DIR).mkdir(parents=True, exist_ok=True)
        return True
    model = asr.get(model_id)
    if model:
        for weights in (model.weights, model.aligner, model.processor):
            if weights is not None:
                target = root / "asr" / (model.weights if weights is model.processor else weights).dirname
                for name in weights.files:
                    touch(target / name)
        return True
    if any(m.id == model_id for m in avatar_models.CATALOG):
        folder = layout.place(root, layout.AVATAR, avatar_config.WEIGHTS_DIR)
        for name in avatar_models.SADTALKER_FILES:
            touch(folder / name)
        return True
    return model_id == "hyperframes"


def main(argv: list[str]) -> int:
    root = Path(os.environ.get("AIP_MODELS_DIR") or "")
    if not root.is_absolute():
        print("⛔ setup-model: нет AIP_MODELS_DIR", file=sys.stderr)
        return 1
    delay = float(os.environ.get("FAKE_SETUP_DELAY", "0.2"))
    for model_id in argv:
        print(f"→ скачиваю веса {model_id} в {root}", flush=True)
        time.sleep(delay)
        if model_id == os.environ.get("FAKE_SETUP_FAIL") or not install(root, model_id):
            print(f"⛔ setup-model: веса {model_id} не скачались", file=sys.stderr, flush=True)
            return 1
        print(f"✓ {model_id} установлена", flush=True)
    print("✓ готово", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
