"""Очередь фильма. В соседних вкладках одновременно держим не больше одной задачи."""

from __future__ import annotations

import copy
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from aiplatform.core import log, media, runner, schema
from aiplatform.core.fsutil import atomic_write_json
from aiplatform.core.uploads import AUDIO
from aiplatform.film import model
from aiplatform.film.projects import Projects
from aiplatform.film.render import Renderer
from aiplatform.photo import models, params
from aiplatform.video import timeline

QUEUE_SCHEMA = 1
ACTIVE = ("queued", "running")
TABS = {"line": "audio", "frame": "photo", "take": "video", "retake": "video"}
POLL_S = 0.2
HISTORY_LIMIT = 200


def _check(data: dict) -> str | None:
    if reason := schema.require(types={"items": list, "paused": bool})(data):
        return reason
    fields = schema.require(
        types={
            "id": str,
            "kind": str,
            "status": str,
            "project_id": str,
            "shot_id": str,
            "hero_id": str,
            "options": dict,
            "attempts": int,
            "job_id": str,
        }
    )
    for item in data["items"]:
        if not isinstance(item, dict) or fields(item) or item["kind"] not in TABS:
            return "неверная задача в очереди"
        if item["status"] not in (*ACTIVE, "done", "failed", "canceled"):
            return "неизвестное состояние задачи"
    stats = data.get("stats", {})
    if not isinstance(stats, dict):
        return "повреждена статистика очереди"
    for stat in stats.values():
        if not isinstance(stat, dict) or not isinstance(stat.get("seconds"), int | float):
            return "неверная длительность задач"
        if type(stat.get("count")) is not int or stat["count"] <= 0:
            return "неверное число задач"
    return None


class Director:
    def __init__(self, ctx, projects: Projects) -> None:
        self.ctx = ctx
        self.projects = projects
        self.heroes = projects.heroes
        self.root = projects.root.parent
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "queue.json"
        self.jobs = {kind: ctx.modules[tab].jobs for kind, tab in TABS.items()}
        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._cancel = threading.Event()
        self.load_problems: list[str] = []
        data, _ = schema.load_record(
            self.path, QUEUE_SCHEMA, check=_check, problems=self.load_problems, label="Очередь фильма"
        )
        self._readonly = data is None and self.path.exists()
        self._state = data or {"items": [], "paused": False}
        self._items = self._state["items"]
        self._stats = self._state.setdefault("stats", {})
        for item in self._items:
            if item["status"] == "running":
                item["status"] = "queued"
        self._worker = threading.Thread(target=self._work, name="film-worker", daemon=True)
        self._worker.start()

    def close(self) -> None:
        with self._cond:
            self._stop.set()
            self._cancel.set()
            self._cond.notify_all()
        self._worker.join(timeout=35)

    def _writable(self) -> None:
        if self._readonly:
            raise model.ValidationError("Очередь фильма недоступна. Проверь версию файла в данных платформы.")

    def _save(self) -> None:
        self._writable()
        finished = [i for i in self._items if i["status"] not in ACTIVE]
        if len(finished) > HISTORY_LIMIT:
            finished.sort(key=lambda i: i.get("finished_at") or 0)
            expired = {i["id"] for i in finished[:-HISTORY_LIMIT]}
            self._items[:] = [i for i in self._items if i["id"] not in expired]
        atomic_write_json(self.path, schema.stamp(self._state, QUEUE_SCHEMA))
        self._cond.notify_all()

    def _waiting(self, item: dict, takes: set[tuple[str, str]]) -> bool:
        if item["kind"] != "take" or item["status"] != "queued" or item["job_id"]:
            return False
        pid = item["project_id"]
        try:
            prior = self.projects.waiting_for(pid, item["shot_id"])
        except model.Missing:
            return False
        # Без задачи-предшественника не ждём: first_frame сразу объяснит, что нужно сделать.
        return prior is not None and (pid, prior) in takes

    @staticmethod
    def _active_takes(items: list[dict]) -> set[tuple[str, str]]:
        return {(i["project_id"], i["shot_id"]) for i in items if i["kind"] == "take" and i["status"] in ACTIVE}

    def view(self) -> dict:
        with self._cond:
            items = copy.deepcopy(self._items)
            paused = self._state["paused"]
            stats = copy.deepcopy(self._stats)
        total = 0.0
        known = True
        titles = {p["id"]: p["title"] for p in self.projects.list()}
        takes = self._active_takes(items)
        for item in items:
            item["project_title"] = titles.get(item["project_id"])
            if item["status"] not in ACTIVE:
                continue
            if self._waiting(item, takes):
                item["waiting"] = "Ждёт дубля предыдущего шота"
            if item["status"] == "running" and item["job_id"]:
                current = self.jobs[item["kind"]].get(item["job_id"])
                item["progress"] = current.get("progress") if current else None
            stat = stats.get(item["kind"])
            if stat:
                elapsed = time.time() - item["started_at"] if item["status"] == "running" else 0
                total += max(0, stat["seconds"] / stat["count"] - elapsed)
            else:
                known = False
        return {"items": items, "paused": paused, "eta_s": round(total) if known else None}

    def pause(self, paused: bool) -> None:
        with self._cond:
            self._writable()
            self._state["paused"] = paused
            self._save()

    def cancel(self, item_id: str) -> None:
        with self._cond:
            item = model.find(self._items, item_id, "Элемент очереди")
            if item["status"] in ACTIVE:
                self._cancel_item(item)
                self._save()

    def _cancel_item(self, item: dict) -> None:
        if item["status"] == "running":
            self._cancel.set()
        if item["job_id"]:
            self.jobs[item["kind"]].cancel(item["job_id"])
        item.update(status="canceled", finished_at=time.time())

    def delete(self, pid: str, sid: str = "") -> dict | None:
        """Удаление и отмена идут под тем же замком, что постановка и запись результата."""
        with self._cond:
            project = self.projects.delete_shot(pid, sid) if sid else self.projects.delete(pid)
            changed = False
            for item in self._items:
                if item["status"] in ACTIVE and item["project_id"] == pid and (not sid or item["shot_id"] == sid):
                    self._cancel_item(item)
                    changed = True
            if changed:
                self._save()
            return project

    def clear(self) -> None:
        """Очистить список и снять ожидающие задачи. Текущую можно отменить отдельно."""
        with self._cond:
            self._writable()
            self._items[:] = [
                i for i in self._items if i["status"] == "running" or (i["status"] == "queued" and i["job_id"])
            ]
            self._save()

    def reorder(self, order: object) -> None:
        with self._cond:
            self._writable()
            queued = {i["id"]: i for i in self._items if i["status"] == "queued"}
            if (
                not isinstance(order, list)
                or not all(isinstance(k, str) for k in order)
                or sorted(order) != sorted(queued)
            ):
                raise model.ValidationError("Укажи все ожидающие задачи по одному разу.")
            pending = iter(order)
            self._items[:] = [queued[next(pending)] if i["status"] == "queued" else i for i in self._items]
            self._save()

    def enqueue(
        self, kind: str, pid: str = "", sid: str = "", *, hero_id: str = "", options: dict | None = None
    ) -> list[dict]:
        with self._cond:
            self._writable()
            return self._enqueue(kind, pid, sid, hero_id, options or {})

    def _enqueue(self, kind: str, pid: str, sid: str, hero_id: str, options: dict) -> list[dict]:
        frame_ids = {}
        if hero_id:
            self.heroes.get(hero_id)
            targets = [""]
        else:
            project = self.projects.get(pid)
            shots = project["shots"]
            if kind == "frame":
                frame_ids = {s["id"]: (s["frame"] or {}).get("id", "") for s in shots}
            if sid:
                shot = model.find(shots, sid)
                if kind == "line" and not shot["line"]:
                    raise model.ValidationError("Сначала добавь реплику.")
                if kind == "retake":
                    active = shot["active_take"]
                    if not active:
                        raise model.ValidationError("Выбери активный дубль.")
                    take = model.find(shot["takes"], active, "Дубль")
                    start = model.number(options.get("start_s"), 0, take["duration_s"], "Начало")
                    end = model.number(options.get("end_s"), 0, take["duration_s"], "Конец")
                    if start >= end:
                        raise model.ValidationError("Конец отрезка должен быть позже начала.")
                    options = options | {
                        "take_id": active,
                        "prompt": model.text(options.get("prompt"), "Промпт", required=True),
                    }
                targets = [sid]
            else:
                targets = [
                    shot["id"]
                    for shot in shots
                    if (kind == "line" and shot["line"] and (not shot["audio"] or shot["line_stale"]))
                    or (kind == "frame" and (not shot["frame"] or shot["frame_stale"]))
                    or (kind == "take" and not shot["active_take"])
                ]
        added = []
        for target in targets:
            if (
                not sid
                and not hero_id
                and any(
                    i["project_id"] == pid and i["shot_id"] == target and i["kind"] == kind and i["status"] in ACTIVE
                    for i in self._items
                )
            ):
                continue
            item = {
                "id": model.new_id(),
                "kind": kind,
                "project_id": pid,
                "shot_id": target,
                "hero_id": hero_id,
                "options": options,
                "status": "queued",
                "attempts": 0,
                "job_id": "",
                "error": None,
                "created_at": time.time(),
                "started_at": None,
                "finished_at": None,
            }
            if target in frame_ids:
                item["frame_id"] = frame_ids[target]
            added.append(item)
            self._items.append(item)
        self._save()
        return copy.deepcopy(added)

    def _next(self) -> dict | None:
        if self._state["paused"]:
            return None
        waiting = [i for i in self._items if i["status"] == "queued"]
        # Сначала забрать результат прерванного запуска, даже если порядок шотов уже другой.
        for item in waiting:
            if item["job_id"]:
                return item
        takes = self._active_takes(waiting)
        return next((item for item in waiting if not self._waiting(item, takes)), None)

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                with self._cond:
                    if self._stop.is_set():
                        return
                    item = self._next()
                    if not item or runner.stopping():
                        self._cond.wait()
                        continue
                    self._cancel.clear()
                    item.update(status="running", started_at=time.time())
                    try:
                        self._save()
                    except Exception:
                        item.update(status="queued", started_at=None)
                        raise
                self._process(item)
            except Exception as exc:  # ошибка диска или уведомления не должна погасить воркер
                log.internal_error(exc, task="film")
                self._stop.wait(1)

    def _process(self, item: dict) -> None:
        status, error = "done", None
        try:
            self._execute(item)
        except runner.Canceled:
            status = "canceled"
        except (ValueError, model.Missing, runner.RunFailed) as exc:
            status, error = "failed", str(exc)
        except Exception as exc:
            log.internal_error(exc, task=item["id"])
            status, error = "failed", log.TASK_INTERNAL
        with self._cond:
            if self._stop.is_set() or runner.stopping():
                return  # оставляем running и job_id для восстановления
            if item["status"] == "canceled":
                return
            if item["status"] == "done":
                stat = self._stats.setdefault(item["kind"], {"count": 0, "seconds": 0.0})
                stat["count"] += 1
                stat["seconds"] += item["finished_at"] - item["started_at"]
            else:
                item.update(status=status, error=error, finished_at=time.time())
            self._save()
            finished = item["status"] != "canceled" and not any(i["status"] in ACTIVE for i in self._items)
        if finished:
            show = self.ctx.config.settings.load()["notify"]["enabled"]
            self.ctx.notifier.send("Фильм", "Очередь обработана. Проверь результаты генерации.", show=show)

    def _execute(self, item: dict) -> None:
        jobs = self.jobs[item["kind"]]
        recovering = bool(item["job_id"])
        while not self._cancel.is_set() and not self._stop.is_set():
            if not item["job_id"]:
                job, signature = self._submit(item)
                with self._cond:
                    item.update(job_id=job["id"], attempts=item["attempts"] + 1, signature=signature)
                    if item["status"] == "canceled":
                        jobs.cancel(job["id"])
                    self._save()
                recovering = False
            job = jobs.get(item["job_id"])
            if job and job["status"] in ACTIVE:
                self._cancel.wait(POLL_S)
                continue
            if not job:
                raise model.ValidationError("Задача вкладки больше не доступна.")
            if job["status"] == "done":
                self._collect(item, job)
                return
            # При штатной остановке runner успевает записать canceled, при аварийной — failed при загрузке.
            interrupted = job["status"] == "canceled" or "перезапущен" in (job.get("error") or "")
            if recovering and interrupted and item["attempts"] < 2:
                with self._cond:
                    item["job_id"] = ""
                    self._save()
                continue
            if job["status"] == "canceled":
                raise runner.Canceled
            raise model.ValidationError(job.get("error") or "Задачу отменили во вкладке.")
        raise runner.Canceled

    def _photo(self, prompt: str, source: Path | None, size: str, options: dict) -> dict:
        mode = models.IMG2IMG if source else models.TXT2IMG
        available = self.ctx.modules["photo"].config.models()
        if source:
            available = [m for m in available if m.model.edit_by_instruction]
        if options.get("model"):
            available = [m for m in available if m.id == options["model"]]
        selected = models.default(available, mode)
        if not selected:
            raise model.ValidationError(
                "Включи модель «Фото» для правки по инструкции." if source else "Включи модель «Фото»."
            )
        payload = {"mode": mode, "model": selected.id, "size": size, "prompt": prompt, "seed": options.get("seed")}
        if source:
            with tempfile.TemporaryDirectory(dir=self.root) as folder:
                path = Path(folder) / "source.png"
                Renderer(self.ctx.config.ffmpeg, self._cancel).image(source, path, params.SIZES[size][:2])
                payload["source"] = self.ctx.uploads.save(path.read_bytes())
        return self.jobs["frame"].create(payload)

    def _submit(self, item: dict) -> tuple[dict, str]:
        options = item["options"]
        if hid := item["hero_id"]:
            hero = self.heroes.get(hid)
            source = self.heroes.image(hid, hero["images"][0]["id"]) if hero["images"] else None
            prompt = options.get("prompt") or hero["description"] or hero["name"]
            return self._photo(prompt, source, params.DEFAULT_SIZE, options), ""
        pid, sid, kind = item["project_id"], item["shot_id"], item["kind"]
        project = self.projects.get(pid)
        shot = model.find(project["shots"], sid)
        heroes = self.heroes.snapshot()
        signature = model.signature(kind, project, shot, heroes)
        line = shot["line"]
        if kind == "line":
            if not line or line["hero_id"] not in heroes:
                raise model.ValidationError("Для озвучки нужны герой и реплика.")
            voice = heroes[line["hero_id"]]["voice"]
            return self.jobs[kind].create({"text": line["text"], **voice}), signature
        action = model.text(options.get("prompt", shot["prompt"]), "Действие")
        prompt = model.prompt(project, shot | {"prompt": action}, heroes)
        if kind == "frame":
            source = None
            if shot["hero_ids"]:
                hid = shot["hero_ids"][0]
                hero = self.heroes.get(hid)
                if hero["images"]:
                    source = self.heroes.image(hid, hero["images"][0]["id"])
                    # Модели правки по инструкции (FLUX.2) лучше слушают английский.
                    prompt = f"Keep this character's appearance exactly and place them in the scene: {prompt}"
            size = "1344x768" if project["aspect"] == "16:9" else "768x1344"
            return self._photo(prompt, source, size, options), signature

        folder = self.projects.root / pid
        jobs = self.jobs[kind]
        payload = {
            "prompt": prompt,
            "model": model.VIDEO_MODEL,
            "audio": False,
            "preset": project["preset"],
            "seed": options.get("seed", shot["seed"]),
        }
        if kind == "retake":
            take = model.find(shot["takes"], options["take_id"], "Дубль")
            source = model.take_dir(folder, shot, take["id"]) / "video.mp4"
            part = timeline.Retake(source, options["start_s"], options["end_s"])
            payload.update(prompt=options["prompt"], duration_s=take["duration_s"], preset=take["preset"])
            return jobs.submit_retake(replace(timeline.build_spec(payload), retake=part)), take["signature"]

        first = model.first_frame(self.root, project, shot, heroes)
        limits = jobs.pick(model.VIDEO_MODEL).limits
        duration = model.gen_duration(shot["trim_start_s"] + shot["duration_s"], limits.durations_s)
        payload["duration_s"] = duration
        if line and line["on_camera"]:
            if not shot["audio"] or shot["line_stale"]:
                raise model.ValidationError("Сначала озвучь реплику героя.")
            with tempfile.TemporaryDirectory(dir=self.root) as temp:
                wav = Path(temp) / "line.wav"
                Renderer(self.ctx.config.ffmpeg, self._cancel).padded_line(
                    folder / "lines" / f"{sid}.mp3", wav, duration
                )
                payload["audio_upload_id"] = self.ctx.uploads.save(wav.read_bytes(), (AUDIO,))
        if isinstance(first, tuple):
            with tempfile.TemporaryDirectory(dir=self.root) as temp:
                image = Path(temp) / "first.png"
                Renderer(self.ctx.config.ffmpeg, self._cancel).frame_at(*first, image)
                payload["frames"] = [{"upload_id": self.ctx.uploads.save(image.read_bytes())}]
        elif first:
            payload["frames"] = [{"upload_id": self.ctx.uploads.save(first.read_bytes())}]
        return jobs.create(payload), signature

    @contextmanager
    def _collecting(self, item: dict) -> Iterator[None]:
        # ffmpeg и ffprobe уже отработали. Отмена может выиграть только до записи в проект.
        with self._cond:
            if self._cancel.is_set() or item["status"] == "canceled":
                raise runner.Canceled
            yield
            item.update(status="done", finished_at=time.time())

    def _collect(self, item: dict, job: dict) -> None:
        pid, sid, kind = item["project_id"], item["shot_id"], item["kind"]
        jobs = self.jobs[kind]
        jid = job["id"]
        sig = item["signature"]
        if kind == "line":
            source = jobs.audio_path(jid)
        elif kind == "frame":
            source = jobs.image_path(jid)
        else:
            source = jobs.video_path(jid)
        if not source:
            raise model.ValidationError("Файл результата пропал из вкладки.")
        if kind == "line":
            seconds = media.duration(source, self.ctx.config.ffmpeg)
            if not seconds:
                raise model.ValidationError("Не удалось измерить длину реплики. Проверь ffprobe.")
            with self._collecting(item):
                self.projects.put_line(pid, sid, source, seconds, sig, jid)
        elif item["hero_id"]:
            with self._collecting(item):
                self.heroes.add_image(item["hero_id"], source, jid)
        elif kind == "frame":
            with self._collecting(item):
                if not self.projects.put_frame(pid, sid, source, sig, jid, expected_id=item.get("frame_id", "")):
                    item["note"] = "кадр уже заменён вручную"
        else:
            meta = {k: job[k] for k in ("mode", "seed", "prompt", "model", "duration_s", "preset")}
            meta.update(job_id=jid, signature=sig, created_at=time.time())
            if kind == "retake":
                meta.update({k: item["options"][k] for k in ("take_id", "start_s", "end_s")})
            with tempfile.TemporaryDirectory(dir=self.root) as temp:
                prepared = Path(temp) / "take"
                Renderer(self.ctx.config.ffmpeg, self._cancel).prepare_take(source, prepared)
                with self._collecting(item):
                    self.projects.add_take(pid, sid, prepared, meta)
