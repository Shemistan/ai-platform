"""Фильмы на диске. Изменения под замком, длительные операции — на снимке проекта."""

from __future__ import annotations

import copy
import re
import shutil
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from aiplatform.core import schema
from aiplatform.core.fsutil import atomic_write_json
from aiplatform.core.uploads import AUDIO_MIME
from aiplatform.film import model
from aiplatform.film.heroes import Heroes
from aiplatform.studio.cache import place

PROJECT_SCHEMA = TAKE_SCHEMA = 1
FIELDS = schema.require(
    "music",
    "ai_badge",
    types={
        "id": str,
        "updated_at": (int, float),
        "title": str,
        "style": str,
        "aspect": str,
        "preset": str,
        "scenes": list,
        "shots": list,
        "exports": list,
    },
)
SHOT_FIELDS = schema.require(
    "line",
    "audio",
    "frame",
    "active_take",
    "seed",
    "duration_s",
    "continue_previous",
    "trim_start_s",
    types={"id": str, "scene_id": str, "hero_ids": list, "takes": list, "prompt": str, "camera": str},
)
LINE_FIELDS = schema.require(types={"hero_id": str, "text": str, "on_camera": bool})
TAKE_FIELDS = schema.require("seed", "mode", "job_id", "signature", "duration_s", "preset", types={"id": int})


def _check(data: dict) -> str | None:
    if reason := FIELDS(data):
        return reason
    if data["music"] not in (None, *(f"music.{ext}" for ext in AUDIO_MIME)):
        return "неверное имя музыкального файла"
    if data["aspect"] not in model.ASPECTS or data["preset"] not in model.PRESETS:
        return "неверный формат фильма"
    for export in data["exports"]:
        if not isinstance(export, dict) or type(export.get("id")) is not int:
            return "неверный номер сборки"
    for scene in data["scenes"]:
        if not isinstance(scene, dict) or schema.require("title", "location", "id")(scene):
            return "повреждена сцена"
    for shot in data["shots"]:
        if not isinstance(shot, dict) or SHOT_FIELDS(shot) or not re.fullmatch("[0-9a-f]{12}", shot["id"]):
            return "повреждён шот"
        if not all(isinstance(hid, str) for hid in shot["hero_ids"]):
            return "неверный список героев"
        line = shot["line"]
        if line is not None and (not isinstance(line, dict) or LINE_FIELDS(line)):
            return "повреждена реплика"
        for take in shot["takes"]:
            if (
                not isinstance(take, dict)
                or type(take.get("id")) is not int
                or not isinstance(take.get("archived"), bool)
            ):
                return "неверная ссылка на дубль"
        for key in ("audio", "frame"):
            if shot[key] is not None and (not isinstance(shot[key], dict) or "signature" not in shot[key]):
                return "неверное описание кадра или реплики"
    return None


class Projects:
    def __init__(self, root: Path, heroes: Heroes) -> None:
        self.root = root
        self.heroes = heroes
        self._lock = threading.RLock()
        self._items: dict[str, dict] = {}
        self._rendering: set[str] = set()
        self.load_problems: list[str] = []
        for path in root.glob("*/project.json"):
            data, _ = schema.load_record(
                path, PROJECT_SCHEMA, check=_check, problems=self.load_problems, label=f"Фильм {path.parent.name}"
            )
            if not data or data["id"] != path.parent.name:
                continue
            data.setdefault("music_name", data["music"])
            for shot in data["shots"]:
                takes = []
                unreadable = []
                for ref in shot["takes"]:
                    folder = model.take_dir(path.parent, shot, ref["id"])
                    try:
                        take, _ = schema.load_record(
                            folder / "take.json",
                            TAKE_SCHEMA,
                            check=TAKE_FIELDS,
                            problems=self.load_problems,
                            label=f"Дубль {ref['id']} шота {shot['id']}",
                            raise_unreadable=True,
                        )
                    except (OSError, schema.TooNew):
                        unreadable.append(ref)
                        continue
                    if take and take["id"] == ref["id"]:
                        takes.append(take | {"archived": ref["archived"]})
                shot["takes"] = takes
                shot["_unreadable"] = unreadable
                if not any(t["id"] == shot["active_take"] and not t["archived"] for t in takes + unreadable):
                    shot["active_take"] = None
            self._items[data["id"]] = data

    def _item(self, pid: str) -> dict:
        if pid not in self._items:
            raise model.Missing("Фильм не найден.")
        return self._items[pid]

    def list(self) -> list[dict]:
        with self._lock:
            return [
                {k: p[k] for k in ("id", "title", "aspect", "updated_at")} | {"shot_count": len(p["shots"])}
                for p in sorted(self._items.values(), key=lambda p: p["updated_at"], reverse=True)
            ]

    def get(self, pid: str) -> dict:
        with self._lock:
            project = copy.deepcopy(self._item(pid))
            project["rendering"] = pid in self._rendering
        for shot in project["shots"]:
            shot.pop("_unreadable", None)
        model.mark_stale(project, self.heroes.snapshot())
        return project

    def waiting_for(self, pid: str, sid: str) -> str | None:
        """Проверка зависимости без копирования проекта и расчёта подписей всех шотов."""
        with self._lock:
            project = self._item(pid)
            shot = model.find(project["shots"], sid)
            prior = model.continuation(project, shot)
            return prior["id"] if prior and prior["active_take"] is None else None

    def _save(self, project: dict) -> None:
        pid = project["id"]
        project["updated_at"] = time.time()
        # Неизменяемая часть дубля хранится только в take.json, архив — свойство проекта.
        record = copy.deepcopy(project)
        for shot in record["shots"]:
            shot["takes"] = [{"id": t["id"], "archived": t["archived"]} for t in shot["takes"]]
            shot["takes"].extend(shot.pop("_unreadable", []))
        atomic_write_json(self.root / pid / "project.json", schema.stamp(record, PROJECT_SCHEMA))
        self._items[pid] = project

    @contextmanager
    def edit(self, pid: str) -> Iterator[dict]:
        with self._lock:
            project = copy.deepcopy(self._item(pid))
            yield project
            self._save(project)

    def create(self, data: dict) -> dict:
        pid = model.new_id()
        project = {"id": pid, "music": None, "music_name": None, "scenes": [], "shots": [], "exports": []}
        project.update(model.settings(data, {}))
        with self._lock:
            self._save(schema.stamp(project, PROJECT_SCHEMA))
        return self.get(pid)

    def update(self, pid: str, data: dict) -> dict:
        with self.edit(pid) as project:
            project.update(model.settings(data, project))
        return self.get(pid)

    def delete(self, pid: str) -> None:
        with self._lock:
            self._item(pid)
            if pid in self._rendering:
                raise model.ValidationError("Дождись окончания сборки фильма.")
            shutil.rmtree(self.root / pid)
            del self._items[pid]

    def delete_hero(self, hid: str) -> None:
        with self._lock:
            titles = [
                p["title"]
                for p in self._items.values()
                if any(hid in s["hero_ids"] or (s["line"] and s["line"]["hero_id"] == hid) for s in p["shots"])
            ]
            if titles:
                raise model.ValidationError("Герой используется в фильмах: " + ", ".join(sorted(titles)))
            self.heroes.delete(hid)

    def music(self, pid: str, source: Path | None, name: str = "") -> dict:
        with self.edit(pid) as project:
            if source is not None and source.suffix[1:] not in AUDIO_MIME:
                raise model.ValidationError("Загрузи музыку в формате MP3, WAV или M4A.")
            old = project["music"]
            project["music"] = f"music{source.suffix}" if source else None
            project["music_name"] = (model.text(name, "Имя файла") or source.name) if source else None
            if source:
                place(source, self.root / pid / project["music"])
        if old and old != project["music"]:
            (self.root / pid / old).unlink(missing_ok=True)
        return self.get(pid)

    def add_scene(self, pid: str, data: dict) -> dict:
        with self.edit(pid) as project:
            project["scenes"].append({"id": model.new_id(), **model.scene(data, {})})
        return self.get(pid)

    def update_scene(self, pid: str, sid: str, data: dict) -> dict:
        with self.edit(pid) as project:
            scene = model.find(project["scenes"], sid, "Сцена")
            scene.update(model.scene(data, scene))
        return self.get(pid)

    def delete_scene(self, pid: str, sid: str) -> dict:
        with self.edit(pid) as project:
            project["scenes"].remove(model.find(project["scenes"], sid, "Сцена"))
            for shot in project["shots"]:
                if shot["scene_id"] == sid:
                    shot["scene_id"] = ""
        return self.get(pid)

    def _append(self, project: dict, data: dict, heroes: dict) -> None:
        fields = model.shot(data, {}, project, heroes)
        project["shots"].append({"id": model.new_id(), **fields, "frame": None, "takes": [], "active_take": None})

    def add_shot(self, pid: str, data: dict) -> dict:
        with self.edit(pid) as project:
            self._append(project, data, self.heroes.snapshot())
        return self.get(pid)

    def append_script(self, pid: str, scenes: list[dict]) -> dict:
        """Сценарий добавляется целиком или никак, ручная работа остаётся на месте."""
        with self.edit(pid) as project:
            heroes = self.heroes.snapshot()
            for scene in scenes:
                key = model.new_id()
                project["scenes"].append({"id": key, **model.scene(scene, {})})
                for shot in scene["shots"]:
                    self._append(project, shot | {"scene_id": key}, heroes)
        return self.get(pid)

    def update_shot(self, pid: str, sid: str, data: dict) -> dict:
        with self.edit(pid) as project:
            shot = model.find(project["shots"], sid)
            shot.update(model.shot(data, shot, project, self.heroes.snapshot()))
        return self.get(pid)

    def delete_shot(self, pid: str, sid: str) -> dict:
        with self.edit(pid) as project:
            project["shots"].remove(model.find(project["shots"], sid))
        folder = self.root / pid
        (folder / "lines" / f"{sid}.mp3").unlink(missing_ok=True)
        (folder / "frames" / f"{sid}.png").unlink(missing_ok=True)
        if (folder / "shots" / sid).is_dir():
            shutil.rmtree(folder / "shots" / sid)
        return self.get(pid)

    def reorder(self, pid: str, order: object) -> dict:
        with self.edit(pid) as project:
            by_id = {s["id"]: s for s in project["shots"]}
            if (
                not isinstance(order, list)
                or not all(isinstance(k, str) for k in order)
                or sorted(order) != sorted(by_id)
            ):
                raise model.ValidationError("Укажи все шоты фильма по одному разу.")
            project["shots"] = [by_id[k] for k in order]
        return self.get(pid)

    def put_line(self, pid: str, sid: str, source: Path, seconds: float, signature: str, job_id: str) -> None:
        duration = model.line_duration(seconds)
        with self.edit(pid) as project:
            shot = model.find(project["shots"], sid)
            if signature != model.signature("line", project, shot, self.heroes.snapshot()):
                raise model.ValidationError("Текст или голос изменился. Озвучь реплику ещё раз.")
            model.check_trim(shot["trim_start_s"], duration)
            place(source, self.root / pid / "lines" / f"{sid}.mp3")
            shot["audio"] = {"signature": signature, "job_id": job_id, "duration_s": seconds}
            shot["duration_s"] = duration

    def put_frame(
        self, pid: str, sid: str, source: Path, signature: str = "", job_id: str = "", *, expected_id: str | None = None
    ) -> bool:
        with self._lock:
            project = copy.deepcopy(self._item(pid))
            shot = model.find(project["shots"], sid)
            current = (shot["frame"] or {}).get("id", "")
            if expected_id is not None and current != expected_id:
                return current == job_id  # повторный сбор после рестарта
            signature = signature or model.signature("frame", project, shot, self.heroes.snapshot())
            place(source, self.root / pid / "frames" / f"{sid}.png")
            frame_id = job_id if expected_id is not None else model.new_id()
            shot["frame"] = {"signature": signature, "job_id": job_id, "id": frame_id}
            self._save(project)
            return True

    def add_take(self, pid: str, sid: str, prepared: Path, meta: dict) -> None:
        """Видео, миниатюра и последний кадр уже готовы. Повтор после сбоя не добавит тот же дубль."""
        with self.edit(pid) as project:
            shot = model.find(project["shots"], sid)
            if any(t["job_id"] == meta["job_id"] for t in shot["takes"]):
                return
            parent = model.take_dir(self.root / pid, shot, 1).parent
            parent.mkdir(parents=True, exist_ok=True)
            reserved = [ref["id"] for ref in shot.get("_unreadable", [])]
            n = max([int(p.name) for p in parent.iterdir() if p.name.isdecimal()] + reserved, default=0) + 1
            take = schema.stamp(meta | {"id": n}, TAKE_SCHEMA)
            atomic_write_json(prepared / "take.json", take)
            prepared.rename(parent / str(n))
            shot["takes"].append(take | {"archived": False})
            if shot["active_take"] is None:
                shot["active_take"] = n

    def select(self, pid: str, sid: str, n: int) -> dict:
        with self.edit(pid) as project:
            shot = model.find(project["shots"], sid)
            take = model.find(shot["takes"], n, "Дубль")
            if take["archived"]:
                raise model.ValidationError("Сначала верни дубль из архива.")
            shot["active_take"] = n
        return self.get(pid)

    def archive(self, pid: str, sid: str, n: int, archived: bool = True) -> dict:
        with self.edit(pid) as project:
            shot = model.find(project["shots"], sid)
            model.find(shot["takes"], n, "Дубль")["archived"] = model.flag(archived)
            if archived and shot["active_take"] == n:
                shot["active_take"] = None
        return self.get(pid)

    @contextmanager
    def export(self, pid: str, work: Path) -> Iterator[dict]:
        """Снимок входов для ffmpeg. Во время сборки автор может продолжать монтаж."""
        with self._lock:
            project = self.get(pid)
            if pid in self._rendering:
                raise model.ValidationError("Фильм уже собирается.")
            folder = self.root / pid
            for shot in project["shots"]:
                sid = shot["id"]
                if shot["active_take"]:
                    src = model.take_dir(folder, shot, shot["active_take"]) / "video.mp4"
                    place(src, work / f"{sid}.mp4")
                elif shot["frame"]:
                    place(folder / "frames" / f"{sid}.png", work / f"{sid}.png")
                else:
                    raise model.ValidationError("Для каждого шота нужен дубль или кадр.")
                if shot["line"]:
                    if not shot["audio"] or shot["line_stale"]:
                        raise model.ValidationError("Сначала озвучь все реплики.")
                    place(folder / "lines" / f"{sid}.mp3", work / f"{sid}.mp3")
            if project["music"]:
                place(folder / project["music"], work / project["music"])
            self._rendering.add(pid)
        try:
            yield project
            with self.edit(pid) as current:
                dest = folder / "exports"
                dest.mkdir(exist_ok=True)
                n = max((int(p.name) for p in dest.iterdir() if p.name.isdecimal()), default=0) + 1
                (work / "result").rename(dest / str(n))
                current["exports"].append({"id": n, "created_at": time.time()})
        finally:
            with self._lock:
                self._rendering.discard(pid)
