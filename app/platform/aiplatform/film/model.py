"""Чистые правила редактора. Длина шота и длина генерации — разные величины."""

from __future__ import annotations

import uuid
from pathlib import Path

from aiplatform.studio.cache import entry_id
from aiplatform.video.timeline import FPS, LTX, PRESETS, ValidationError

ASPECTS = {"16:9": "landscape-m", "9:16": "portrait-m"}
CAMERAS = ("static camera", "slow dolly in", "slow dolly out", "pan left", "pan right", "tracking shot")
VIDEO_MODEL = "ltx-2.5-q4"
LINE_OFFSET = 0.15


class Missing(LookupError):
    """Запись могла исчезнуть между запросами или во время генерации."""


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def find(items: list[dict], key: str | int, label: str = "Шот") -> dict:
    for item in items:
        if item["id"] == key:
            return item
    if label == "Сцена":
        raise Missing("Сцена не найдена.")
    raise Missing(f"{label} не найден.")


def text(value: object, label: str, *, required: bool = False) -> str:
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValidationError(f"{label} — нужен текст.")
    return value.strip()


def number(value: object, low: float, high: float, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
        raise ValidationError(f"{label} — число от {low:g} до {high:g}.")
    return float(value)


def flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValidationError("Нужно включить или выключить настройку.")
    return value


def gen_duration(target: float, durations_s: tuple[int, ...] = LTX.durations_s) -> int:
    for seconds in sorted(durations_s):
        if 0 < target <= seconds:
            return seconds
    raise ValidationError("Шот не помещается в ролик — разбей его на несколько шотов.")


def line_duration(seconds: float) -> float:
    if not 0 < seconds <= 7.7:
        raise ValidationError("Реплика должна длиться до 7,7 с. Разбей шот на несколько.")
    return round(max(2.0, seconds + 2 * LINE_OFFSET), 3)  # без хвоста 2.6999999…


def check_trim(trim: float, duration: float) -> None:
    if trim + duration > max(LTX.durations_s):
        raise ValidationError("Подрезка и длина шота вместе не должны превышать 8 с. Уменьши подрезку или длину.")


def settings(data: dict, old: dict) -> dict:
    aspect = text(data.get("aspect", old.get("aspect", "16:9")), "Формат")
    if aspect not in ASPECTS:
        raise ValidationError("Выбери формат 16:9 или 9:16.")
    default = old["preset"] if aspect == old.get("aspect") else ASPECTS[aspect]
    preset = text(data.get("preset", default), "Размер кадра")
    if preset not in PRESETS or preset.split("-")[0] != ASPECTS[aspect].split("-")[0]:
        raise ValidationError("Выбери размер кадра для формата фильма.")
    return {
        "title": text(data.get("title", old.get("title")), "Название фильма", required=True),
        "style": text(data.get("style", old.get("style", "")), "Стиль"),
        "aspect": aspect,
        "preset": preset,
        "ai_badge": flag(data.get("ai_badge", old.get("ai_badge", False))),
    }


def scene(data: dict, old: dict) -> dict:
    return {
        "title": text(data.get("title", old.get("title")), "Название сцены", required=True),
        "location": text(data.get("location", old.get("location", "")), "Место действия"),
    }


def shot(data: dict, old: dict, project: dict, heroes: dict) -> dict:
    """Только поля редактора. Входной JSON не может подменить файлы, дубли или их идентификаторы."""
    values = old | data
    scene_id = text(values.get("scene_id", ""), "Сцена")
    if scene_id and not any(s["id"] == scene_id for s in project["scenes"]):
        raise ValidationError("Выбери сцену этого фильма.")
    ids = values.get("hero_ids", [])
    if "hero_ids" not in data:
        ids = [hid for hid in ids if hid in heroes]
    if not isinstance(ids, list) or not all(isinstance(k, str) and k in heroes for k in ids):
        raise ValidationError("Выбери героев из библиотеки.")
    line = values.get("line")
    if "line" not in data and line and line["hero_id"] not in heroes:
        line = None
    if line is not None:
        if not isinstance(line, dict):
            raise ValidationError("Для реплики укажи героя и текст.")
        speaker = text(line.get("hero_id"), "Герой")
        if speaker not in heroes:
            raise ValidationError("Выбери голос героя из библиотеки.")
        line = {
            "hero_id": speaker,
            "text": text(line.get("text"), "Реплика", required=True),
            # LTX a2v проверен на мультяшном герое (PRD-035): губы двигаются под реплику — по умолчанию в кадре.
            "on_camera": flag(line.get("on_camera", True)),
        }
    audio = old.get("audio")
    before = old.get("line")
    if not line or not before or any(line[k] != before[k] for k in ("text", "hero_id")):
        audio = None
    seconds = number(values.get("duration_s", 4), 1, 8, "Длина шота в секундах")
    if audio:
        seconds = line_duration(audio["duration_s"])
    trim = number(values.get("trim_start_s", 0), 0, 8, "Подрезка в секундах")
    check_trim(trim, seconds)
    seed = values.get("seed")
    if seed is not None and (type(seed) is not int or not 0 <= seed < 2**31):
        raise ValidationError("Seed — целое число от 0 до 2147483647 или пусто.")
    return {
        "scene_id": scene_id,
        "prompt": text(values.get("prompt", ""), "Действие"),
        "camera": text(values.get("camera", ""), "Камера"),
        "hero_ids": list(dict.fromkeys(ids)),
        "line": line,
        "audio": audio,
        "duration_s": seconds,
        "continue_previous": flag(values.get("continue_previous", False)),
        "trim_start_s": trim,
        "seed": seed,
    }


def prompt(project: dict, shot: dict, heroes: dict) -> str:
    scene = find(project["scenes"], shot["scene_id"], "Сцена") if shot["scene_id"] else {}
    parts = [project["style"], scene.get("location")]
    for hid in shot["hero_ids"]:
        hero = heroes.get(hid)
        if hero:
            parts.append(hero["description"] or hero["name"])
    parts.extend([shot["camera"], shot["prompt"]])
    return ", ".join(p for p in parts if p)


def previous(project: dict, shot: dict) -> dict | None:
    prior = None
    for item in project["shots"]:
        if item["id"] == shot["id"]:
            return prior
        prior = item
    raise Missing("Шот не найден.")


def speech_synced(shot: dict, take: dict) -> bool:
    """Губы дубля стоят под репликой (a2v): retake сохраняет звук исходника — смотрим вглубь по take_id."""
    seen = set()
    while take and take["id"] not in seen:
        if take.get("mode") == "a2v":
            return True
        if take.get("mode") != "retake":
            return False
        seen.add(take["id"])
        take = next((t for t in shot["takes"] if t["id"] == take.get("take_id")), None)
    return False


def take_dir(folder: Path, shot: dict, n: int) -> Path:
    return folder / "shots" / shot["id"] / "takes" / str(n)


def continuation(project: dict, shot: dict) -> dict | None:
    return previous(project, shot) if shot["continue_previous"] and not shot["frame"] else None


def first_frame(root: Path, project: dict, shot: dict, heroes: dict) -> Path | tuple[Path, float] | None:
    """Картинка или видео с позицией последнего видимого кадра. К диску обращается вызывающий код."""
    folder = root / "projects" / project["id"]
    if shot["frame"]:
        return folder / "frames" / f"{shot['id']}.png"
    if shot["continue_previous"]:
        prior = previous(project, shot)
        if not prior:
            raise ValidationError("Первый шот не может продолжать предыдущий. Измени порядок или сними флажок.")
        if not prior["active_take"]:
            raise ValidationError("Предыдущий шот без дубля — сгенерируй его сначала")
        source = take_dir(folder, prior, prior["active_take"]) / "video.mp4"
        return source, prior["trim_start_s"] + prior["duration_s"] - 1 / FPS
    if shot["hero_ids"]:
        hid = shot["hero_ids"][0]
        images = heroes.get(hid, {}).get("images")
        if images:
            return root / "heroes" / hid / "images" / f"{images[0]['id']}.png"
    return None


def signature(kind: str, project: dict, shot: dict, heroes: dict) -> str:
    """Сохраняем входы на момент постановки во вкладку. Правки во время генерации тоже видны."""
    line = shot["line"]
    if kind == "line":
        if not line:
            return ""
        return entry_id(
            "line", text=line["text"], hero=line["hero_id"], voice=heroes.get(line["hero_id"], {}).get("voice")
        )
    scene = next((s for s in project["scenes"] if s["id"] == shot["scene_id"]), None)
    frame = entry_id(
        "frame",
        scene=scene,
        style=project["style"],
        preset=project["preset"],
        prompt=shot["prompt"],
        camera=shot["camera"],
        heroes=[heroes.get(k) for k in shot["hero_ids"]],
    )
    if kind == "frame":
        return frame
    prior = continuation(project, shot)
    return entry_id(
        "take",
        visual=frame,
        frame=shot["frame"],
        duration=shot["duration_s"],
        audio=shot["audio"] if line and line["on_camera"] else None,
        previous=(prior["id"], prior["active_take"], prior["trim_start_s"], prior["duration_s"]) if prior else None,
    )


def mark_stale(project: dict, heroes: dict) -> None:
    """Производные поля только для ответа, не для записи в project.json."""
    for shot in project["shots"]:
        for kind, key in (("frame", "frame"), ("line", "audio")):
            asset = shot[key]
            shot[f"{kind}_stale"] = bool(asset and asset["signature"] != signature(kind, project, shot, heroes))
        current = signature("take", project, shot, heroes)
        for take in shot["takes"]:
            take["stale"] = take["signature"] != current
        active = shot["active_take"]
        shot["stale"] = any(t["id"] == active and t["stale"] for t in shot["takes"])
