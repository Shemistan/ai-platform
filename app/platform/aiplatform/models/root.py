"""Папка моделей, выбранная во вкладке «Модели», — для скриптов из терминала (PRD-036).

`python3 -m aiplatform.models.root get` печатает её (не выбрана — пусто): `setup-model.sh` ставит
туда же, куда смотрит сервис. `… set <путь>` после `--move-to` переписывает выбор, если он был,
иначе settings.json остался бы главнее нового AIP_MODELS_DIR в local.mk.
"""

from __future__ import annotations

import os
import sys

from aiplatform import config as config_module
from aiplatform.core import settings as settings_module


def main(argv: list[str]) -> int:
    data_dir = config_module.data_path(os.environ)
    try:  # под тестами боевой каталог данных не читаем: выбор человека не уводит установку теста
        config_module._guard_tests(data_dir.resolve())
    except RuntimeError:
        return 0
    if argv[:1] == ["get"]:
        chosen = config_module.chosen_models_dir(data_dir)
        if chosen:
            print(chosen)
        return 0
    if argv[:1] == ["set"] and len(argv) == 2:
        if config_module.chosen_models_dir(data_dir):
            path = argv[1].rstrip("/")
            settings_module.at(data_dir).change(lambda data: data.update(models_dir=path))
        return 0
    print("usage: python3 -m aiplatform.models.root get | set <путь>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
