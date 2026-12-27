"""Общая библиотека героев. Первый ракурс — основной, его правим по инструкции."""

from __future__ import annotations

import copy
import re
import shutil
import threading
from pathlib import Path

from aiplatform.audio import jobs, voices
from aiplatform.core import schema
from aiplatform.core.fsutil import atomic_write_json
from aiplatform.film import model
from aiplatform.studio.cache import place

HERO_SCHEMA = 1
FIELDS = schema.require(types={"id": str, "name": str, "description": str, "images": list, "voice": dict})


def _check(data: dict) -> str | None:
    if reason := FIELDS(data):
        return reason
    for item in data["images"]:
        if not isinstance(item, dict) or "job_id" not in item or not re.fullmatch("[0-9a-f]{12}", str(item.get("id"))):
            return "неверная запись ракурса"
    return schema.require("engine", "voice", "speed")(data["voice"])


class Heroes:
    def __init__(self, root: Path, audio_config=None) -> None:
        self.root = root
        self.audio_config = audio_config
        self._lock = threading.RLock()
        self._items: dict[str, dict] = {}
        self.load_problems: list[str] = []
        for path in root.glob("*/hero.json"):
            data, _ = schema.load_record(
                path, HERO_SCHEMA, check=_check, problems=self.load_problems, label=path.parent.name
            )
            if data and data["id"] == path.parent.name:
                self._items[data["id"]] = data

    def snapshot(self) -> dict[str, dict]:
        with self._lock:
            return copy.deepcopy(self._items)

    def get(self, hid: str) -> dict:
        with self._lock:
            if hid not in self._items:
                raise model.Missing("Герой не найден.")
            return copy.deepcopy(self._items[hid])

    def _save(self, hero: dict) -> dict:
        hid = hero["id"]
        record = schema.stamp(hero, HERO_SCHEMA)
        atomic_write_json(self.root / hid / "hero.json", record)
        self._items[hid] = record
        return copy.deepcopy(record)

    def create(self, data: dict) -> dict:
        return self._write({"id": model.new_id(), "images": []}, data)

    def update(self, hid: str, data: dict) -> dict:
        with self._lock:
            return self._write(self.get(hid), data)

    def _write(self, hero: dict, data: dict) -> dict:
        hero["name"] = model.text(data.get("name", hero.get("name")), "Имя героя", required=True)
        hero["description"] = model.text(data.get("description", hero.get("description", "")), "Внешность")
        if "voice" in data or "voice" not in hero:
            voice = data.get("voice", {})
            if not isinstance(voice, dict):
                raise model.ValidationError("Выбери движок и голос героя.")
            config = self.audio_config
            default = config.default_engine if config else voices.DEFAULT_ENGINE
            spec = jobs.build_spec(voice | {"text": hero["name"]}, default, config.engines() if config else None)
            hero["voice"] = {"engine": spec.engine, "voice": spec.voice, "speed": spec.speed}
        with self._lock:
            return self._save(hero)

    def delete(self, hid: str) -> None:
        with self._lock:
            self.get(hid)
            shutil.rmtree(self.root / hid)
            del self._items[hid]

    def image(self, hid: str, iid: str) -> Path:
        model.find(self.get(hid)["images"], iid, "Ракурс")
        return self.root / hid / "images" / f"{iid}.png"

    def add_image(self, hid: str, source: Path, job_id: str = "") -> dict:
        with self._lock:
            hero = self.get(hid)
            if job_id and any(i["job_id"] == job_id for i in hero["images"]):
                return hero
            iid = model.new_id()
            place(source, self.root / hid / "images" / f"{iid}.png")
            hero["images"].append({"id": iid, "job_id": job_id, "url": f"/api/film/heroes/{hid}/images/{iid}"})
            return self._save(hero)

    def change_image(self, hid: str, iid: str, *, delete: bool) -> dict:
        with self._lock:
            hero = self.get(hid)
            images = hero["images"]
            item = model.find(images, iid, "Ракурс")
            images.remove(item)
            if not delete:
                images.insert(0, item)
            result = self._save(hero)
            if delete:
                (self.root / hid / "images" / f"{iid}.png").unlink(missing_ok=True)
            return result
