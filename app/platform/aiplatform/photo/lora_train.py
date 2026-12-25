"""Обучение LoRA персонажа: `make lora L=go-gopher [FROM=папка-с-картинками]`.

Набор — `<AIP_MODELS_DIR>/loras/datasets/<id>/`: картинки NN.png и подписи NN.txt. Подписи
лежат в git (`assets/lora/<id>.tsv`: имя файла, табуляция, подпись), картинки — нет: FROM
копирует их в набор. Обучение — `mflux-train` (QLoRA поверх сжатых весов модели), прогон —
`loras/runs/<id>-<время>/`, последний чекпоинт распаковывается в `loras/<файл LoRA>`.
Несколько часов на M4 Pro 48 ГБ: запускай на ночь, Mac не должен засыпать.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from aiplatform import config as platform_config
from aiplatform.photo import loras, models
from aiplatform.photo.config import load as load_photo_config

ASSETS = Path(__file__).resolve().parent / "assets" / "lora"
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")

# Настройки обучения под модель: имя ModelConfig mflux, шаги сэмплера, слои LoRA.
# Krea 2 Turbo: 28 блоков MMDiT, 8 шагов; sigmoid-выборка шага лучше держит личность персонажа.
RECIPES = {
    "krea-2": {
        "model": "krea-2",
        "steps": 8,
        "blocks": 28,
        "modules": ("attn.wq", "attn.wk", "attn.wv", "attn.wo", "mlp.gate", "mlp.up", "mlp.down"),
    },
}
RANK = 16
EPOCHS = 50  # 24 картинки × 50 = 1200 шагов
MAX_RESOLUTION = 768  # личность персонажа держится и так, а шаг вдвое дешевле 1024
SAVE_EVERY = 200


class TrainError(RuntimeError):
    """Обучение не запустить; текст — человеку."""


def captions(lora_id: str) -> dict[str, str]:
    path = ASSETS / f"{lora_id}.tsv"
    if not path.is_file():
        raise TrainError(f"Нет подписей {path}: заведи файл «имя<TAB>подпись» на каждую картинку.")
    out = {}
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        name, sep, text = line.partition("\t")
        if not sep or not text.strip():
            raise TrainError(f"{path.name}:{n}: нужна строка «имя<TAB>подпись».")
        out[name.strip()] = text.strip()
    return out


def prepare_dataset(lora: loras.Lora, dataset: Path, source: Path | None) -> int:
    """Картинки из source (если дан) и подписи из git → набор. Возвращает число пар."""
    texts = captions(lora.id)
    dataset.mkdir(parents=True, exist_ok=True)
    if source is not None:
        if not source.is_dir():
            raise TrainError(f"FROM={source}: такой папки нет.")
        for name in texts:
            if name == "preview":
                continue
            image = source / name
            if not image.is_file():
                raise TrainError(f"В {source} нет {name} — подписи ждут его.")
            shutil.copy2(image, dataset / name)
    pairs = 0
    for name, text in texts.items():
        if name == "preview":  # подсказка для промежуточных картинок mflux: data/preview.txt
            (dataset / "preview.txt").write_text(text + "\n", encoding="utf-8")
            continue
        if not (dataset / name).is_file():
            raise TrainError(f"В наборе {dataset} нет {name}: передай FROM=<папка с картинками>.")
        if lora.trigger not in text:
            raise TrainError(f"Подпись к {name} без слова-триггера {lora.trigger}.")
        (dataset / name).with_suffix(".txt").write_text(text + "\n", encoding="utf-8")
        pairs += 1
    if pairs < 10:
        raise TrainError(f"Картинок с подписями {pairs}: для персонажа нужно хотя бы 10, лучше 20–25.")
    return pairs


def train_config(lora: loras.Lora, *, weights: Path, dataset: Path, run_dir: Path) -> dict:
    model_id = lora.models[0]
    recipe = RECIPES.get(model_id)
    if recipe is None:
        raise TrainError(f"Обучение LoRA для {model_id} не настроено (RECIPES в lora_train.py).")
    block_range = {"start": 0, "end": recipe["blocks"]}
    return {
        "model": recipe["model"],
        "model_path": str(weights),
        "data": str(dataset),
        "seed": 42,
        "steps": recipe["steps"],
        "guidance": 0.0,
        "quantize": None,  # веса уже сжаты: QLoRA поверх них
        "max_resolution": MAX_RESOLUTION,
        "low_ram": False,
        "training_loop": {"num_epochs": EPOCHS, "batch_size": 1, "timestep_type": "sigmoid"},
        "optimizer": {"name": "AdamW", "learning_rate": 1e-4},
        "checkpoint": {"save_frequency": SAVE_EVERY, "output_path": str(run_dir)},
        "monitoring": {
            "preview_width": MAX_RESOLUTION,
            "preview_height": MAX_RESOLUTION,
            "plot_frequency": SAVE_EVERY,
            "generate_image_frequency": SAVE_EVERY,
        },
        "lora_layers": {
            "targets": [
                {"module_path": f"blocks.{{block}}.{m}", "blocks": block_range, "rank": RANK} for m in recipe["modules"]
            ]
        },
    }


def latest_adapter(run_dir: Path, target: Path) -> Path:
    """Последний чекпоинт прогона → файл LoRA. mflux кладёт чекпоинты zip'ами с *_adapter.safetensors."""
    zips = sorted(run_dir.rglob("*_checkpoint.zip"))
    if not zips:
        raise TrainError(f"В {run_dir} нет чекпоинтов — обучение не дошло до первого сохранения.")
    with zipfile.ZipFile(zips[-1]) as archive:
        names = [n for n in archive.namelist() if n.endswith("_adapter.safetensors")]
        if not names:
            raise TrainError(f"В {zips[-1].name} нет файла LoRA (*_adapter.safetensors).")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".part")
        with archive.open(names[0]) as src, tmp.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        tmp.replace(target)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="make lora", description=__doc__.splitlines()[0])
    parser.add_argument("lora", help="id из photo/loras.py: " + ", ".join(x.id for x in loras.CATALOG))
    parser.add_argument("--from", dest="source", type=Path, help="папка с картинками набора")
    parser.add_argument("--dry-run", action="store_true", help="подготовить набор и конфиг, не обучать")
    args = parser.parse_args(argv)

    lora = next((x for x in loras.CATALOG if x.id == args.lora), None)
    if lora is None:
        parser.error(f"нет LoRA {args.lora}")
    cfg = load_photo_config(platform_config.load(os.environ))
    root = cfg.models_dir
    model = next(m for m in models.CATALOG if m.id == lora.models[0])
    weights = models.weights_dir(model, root)
    if not models.marker(model, root).is_file():
        raise TrainError(f"Модель {model.label} не установлена: make models M={model.id}.")
    train_cmd = cfg.mflux_cmd("mflux-train")
    if not shutil.which(train_cmd[0]):
        raise TrainError(f"Нет {train_cmd[0]}: make models M={model.id} ставит mflux вместе с ним.")

    dataset = root / loras.DIR / "datasets" / lora.id
    pairs = prepare_dataset(lora, dataset, args.source)
    run_dir = root / loras.DIR / "runs" / f"{lora.id}-{time.strftime('%Y%m%d-%H%M%S')}"
    run_dir.mkdir(parents=True)
    config_path = run_dir / "train.json"
    config_path.write_text(json.dumps(train_config(lora, weights=weights, dataset=dataset, run_dir=run_dir), indent=2))
    print(f"набор: {dataset}, картинок: {pairs}; прогон: {run_dir}")
    if args.dry_run:
        return subprocess.call([*train_cmd, "--config", str(config_path), "--dry-run"])

    cache = root / models.CACHE_DIR
    env = dict(os.environ, HF_HOME=str(cache / "hf"), MFLUX_CACHE_DIR=str(cache / "mflux"))
    code = subprocess.call([*train_cmd, "--config", str(config_path)], env=env)
    if code != 0:
        resume = f"{train_cmd[0]} --resume <чекпоинт.zip>"
        print(f"mflux-train завершился с кодом {code}; продолжить: {resume}", file=sys.stderr)
        return code
    target = latest_adapter(run_dir, root / loras.DIR / lora.file)
    print(f"✓ LoRA готова: {target} — в «Фото» у {model.label} появится «{lora.label}»")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except TrainError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        sys.exit(1)
