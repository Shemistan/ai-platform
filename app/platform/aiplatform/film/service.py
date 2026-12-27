"""Вкладка «Фильм». API редактора, очередь и файлы под /api/film/."""

from __future__ import annotations

import tempfile
import threading
from http import HTTPStatus
from pathlib import Path

from aiplatform.core import runner, uploads
from aiplatform.core.http import HttpError, Request, bad_request, handle_uploads, not_found
from aiplatform.film import model, render, script
from aiplatform.film.director import Director
from aiplatform.film.heroes import Heroes
from aiplatform.film.projects import Projects
from aiplatform.studio import config as studio_config
from aiplatform.studio.llm import StudioError
from aiplatform.video.timeline import FPS, PRESETS

PREFIX = "film"
URL_BASE = f"/api/{PREFIX}"
BULK = {"lines-all": "line", "frames-all": "frame", "takes-all": "take"}
TAKE_FILES = {"video": "video.mp4", "thumb": "thumb.jpg", "last": "last.png"}
EXPORT_FILES = ("film.mp4", "subtitles.srt", "manifest.json")
MIME = uploads.MIME | {"mp4": "video/mp4", "srt": "application/x-subrip; charset=utf-8", "json": "application/json"}


def _body(req: Request) -> dict:
    value = req.json()
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise bad_request("Ожидается объект JSON.")
    return value


def _options(data: dict) -> dict:
    return {k: data[k] for k in ("prompt", "model", "seed", "start_s", "end_s") if k in data}


def _number(raw: str) -> int:
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 12:
        raise not_found()
    return int(raw)


def _send(req: Request, path: Path) -> None:
    if not path.is_file():
        raise not_found("Файл пока не готов.")
    mime = MIME[path.suffix[1:]]
    req.send_file(
        path,
        mime,
        ranged=mime.startswith(("video/", "audio/")),
        attachment=path.name if "download" in req.query else None,
    )


def _view(project: dict) -> dict:
    base = f"{URL_BASE}/projects/{project['id']}"
    project["music_url"] = f"{base}/music" if project["music"] else None
    for shot in project["shots"]:
        url = f"{base}/shots/{shot['id']}"
        shot["line_url"] = f"{url}/line" if shot["audio"] else None
        shot["frame_url"] = f"{url}/frame" if shot["frame"] else None
        for take in shot["takes"]:
            for key in TAKE_FILES:
                take[f"{key}_url"] = f"{url}/takes/{take['id']}/{key}"
    for export in project["exports"]:
        export["files"] = {name: f"{base}/exports/{export['id']}/{name}" for name in EXPORT_FILES}
    return project


class FilmModule:
    prefix = PREFIX
    label = "Фильм"

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.root = ctx.config.data_dir / PREFIX
        self._cancel = threading.Event()
        self.renderer = render.Renderer(ctx.config.ffmpeg, self._cancel, ctx.config.font)
        self.llm_cmd = studio_config.load(ctx.config).llm_cmd

    def bind(self) -> None:
        self.photo = self.ctx.modules["photo"]
        self.audio = self.ctx.modules["audio"]
        self.heroes = Heroes(self.root / "heroes", self.audio.config)
        self.projects = Projects(self.root / "projects", self.heroes)
        self.director = Director(self.ctx, self.projects)

    def close(self) -> None:
        self._cancel.set()
        self.director.close()

    def describe(self) -> dict:
        return {
            "backend": self.ctx.config.backend,
            "video_model": model.VIDEO_MODEL,
            "fps": FPS,
            "aspects": model.ASPECTS,
            "cameras": list(model.CAMERAS),
            "resolutions": ["native", *render.SIZES],
            "presets": [
                {"id": k, "width": w, "height": h, "label": label}
                for k, (w, h, label) in PRESETS.items()
                if k.startswith(("landscape-", "portrait-"))
            ],
            "engines": self.audio.describe()["engines"],
            "default_engine": self.audio.config.default_engine,
            "photo_models": [m.public() for m in self.photo.config.models()],
            "upload_limits": uploads.limits(),
        }

    def problems(self) -> list[str]:
        return self.heroes.load_problems + self.projects.load_problems + self.director.load_problems

    def handle(self, req: Request) -> None:
        try:
            if handle_uploads(req, self.ctx.uploads, URL_BASE, (uploads.IMAGE, uploads.AUDIO)):
                return
            self._route(req)
        except (model.Missing, FileNotFoundError) as exc:
            raise not_found(str(exc) if isinstance(exc, model.Missing) else "Файл не найден.") from exc
        except (ValueError, StudioError, runner.RunFailed) as exc:
            raise bad_request(str(exc)) from exc
        except runner.Canceled as exc:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, "Сборка остановлена.") from exc

    def _upload(self, data: dict) -> Path:
        path = self.ctx.uploads.path(data.get("upload_id"))
        if path is None:
            raise bad_request("Файл не найден, загрузи его заново.")
        return path

    def _image(self, data: dict, *, hero_id: str = "", pid: str = "", sid: str = "") -> dict:
        job_id = data.get("job_id", "")
        if not isinstance(job_id, str):
            raise bad_request("Укажи номер задачи «Фото».")
        source = self.photo.jobs.image_path(job_id) if job_id else self._upload(data)
        if not source or source.suffix[1:] not in uploads.IMAGE_MIME:
            raise bad_request("Нужна готовая картинка из «Фото» или загруженный файл изображения.")
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            image = Path(tmp) / "image.png"
            self.renderer.image(source, image)
            if hero_id:
                return self.heroes.add_image(hero_id, image, job_id)
            self.projects.put_frame(pid, sid, image, job_id=job_id)
        return _view(self.projects.get(pid))

    def render(self, pid: str, resolution: str) -> dict:
        self.ctx.gate.check("Сборка фильма")
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            work = Path(tmp)
            with self.projects.export(pid, work) as project:
                self.renderer.render(work, project, resolution)
        return _view(self.projects.get(pid))

    def _route(self, req: Request) -> None:
        heroes, projects, queue = self.heroes, self.projects, self.director
        match (req.method, req.sub):
            case ("GET", ["config"]):
                return req.send_json(self.describe())
            case ("GET", ["heroes"]):
                return req.send_json({"heroes": list(heroes.snapshot().values())})
            case ("POST", ["heroes"]):
                return req.send_json(heroes.create(_body(req)), HTTPStatus.CREATED)
            case ("GET", ["heroes", hid]):
                return req.send_json(heroes.get(hid))
            case ("POST", ["heroes", hid]):
                return req.send_json(heroes.update(hid, _body(req)))
            case ("POST", ["heroes", hid, "delete"]):
                projects.delete_hero(hid)
                return req.send_json({"deleted": hid})
            case ("POST", ["heroes", hid, "images"]):
                return req.send_json(self._image(_body(req), hero_id=hid), HTTPStatus.CREATED)
            case ("POST", ["heroes", hid, "images", "generate"]):
                items = queue.enqueue("frame", hero_id=hid, options=_options(_body(req)))
                return req.send_json(items[0], HTTPStatus.ACCEPTED)
            case ("POST", ["heroes", hid, "images", iid, action]) if action in ("main", "delete"):
                return req.send_json(heroes.change_image(hid, iid, delete=action == "delete"))
            case ("GET", ["heroes", hid, "images", iid]):
                return _send(req, heroes.image(hid, iid))
            case ("GET", ["projects"]):
                return req.send_json({"projects": projects.list()})
            case ("POST", ["projects"]):
                return req.send_json(_view(projects.create(_body(req))), HTTPStatus.CREATED)
            case ("GET", ["projects", pid]):
                return req.send_json(_view(projects.get(pid)))
            case ("POST", ["projects", pid]):
                return req.send_json(_view(projects.update(pid, _body(req))))
            case ("POST", ["projects", pid, "delete"]):
                queue.delete(pid)
                return req.send_json({"deleted": pid})
            case ("POST", ["projects", pid, "music"]):
                data = _body(req)
                return req.send_json(_view(projects.music(pid, self._upload(data), data.get("music_name", ""))))
            case ("POST", ["projects", pid, "music", "delete"]):
                return req.send_json(_view(projects.music(pid, None)))
            case ("GET", ["projects", pid, "music"]):
                if name := projects.get(pid)["music"]:
                    return _send(req, projects.root / pid / name)
            case ("POST", ["projects", pid, "scenes"]):
                return req.send_json(_view(projects.add_scene(pid, _body(req))), HTTPStatus.CREATED)
            case ("POST", ["projects", pid, "scenes", sid]):
                return req.send_json(_view(projects.update_scene(pid, sid, _body(req))))
            case ("POST", ["projects", pid, "scenes", sid, "delete"]):
                return req.send_json(_view(projects.delete_scene(pid, sid)))
            case ("POST", ["projects", pid, "shots"]):
                return req.send_json(_view(projects.add_shot(pid, _body(req))), HTTPStatus.CREATED)
            case ("POST", ["projects", pid, "shots", "reorder"]):
                return req.send_json(_view(projects.reorder(pid, _body(req).get("order"))))
            case ("POST", ["projects", pid, "shots", sid]):
                return req.send_json(_view(projects.update_shot(pid, sid, _body(req))))
            case ("POST", ["projects", pid, "shots", sid, "delete"]):
                return req.send_json(_view(queue.delete(pid, sid)))
            case ("POST", ["projects", pid, "shots", sid, action]) if action in ("line", "frame", "take", "retake"):
                data = _body(req)
                if action == "frame" and ("upload_id" in data or "job_id" in data):
                    return req.send_json(self._image(data, pid=pid, sid=sid))
                item = queue.enqueue(action, pid, sid, options=_options(data))[0]
                return req.send_json(item, HTTPStatus.ACCEPTED)
            case ("GET", ["projects", pid, "shots", sid, action]) if action in ("line", "frame"):
                shot = model.find(projects.get(pid)["shots"], sid)
                if action == "line" and shot["audio"]:
                    return _send(req, projects.root / pid / "lines" / f"{sid}.mp3")
                if action == "frame" and shot["frame"]:
                    return _send(req, projects.root / pid / "frames" / f"{sid}.png")
            case ("POST", ["projects", pid, "shots", sid, "takes", n, "select"]):
                return req.send_json(_view(projects.select(pid, sid, _number(n))))
            case ("POST", ["projects", pid, "shots", sid, "takes", n, "archive"]):
                return req.send_json(_view(projects.archive(pid, sid, _number(n), _body(req).get("archived", True))))
            case ("GET", ["projects", pid, "shots", sid, "takes", n, key]) if key in TAKE_FILES:
                shot = model.find(projects.get(pid)["shots"], sid)
                take = model.find(shot["takes"], _number(n), "Дубль")
                return _send(req, model.take_dir(projects.root / pid, shot, take["id"]) / TAKE_FILES[key])
            case ("POST", ["projects", pid, action]) if action in BULK:
                items = queue.enqueue(BULK[action], pid, options=_options(_body(req)))
                return req.send_json({"items": items}, HTTPStatus.ACCEPTED)
            case ("POST", ["projects", pid, "parse-script"]):
                projects.get(pid)
                source = model.text(_body(req).get("text"), "Сценарий", required=True)
                scenes = script.parse(source, heroes.snapshot(), self.llm_cmd, self._cancel)
                return req.send_json(_view(projects.append_script(pid, scenes)))
            case ("POST", ["projects", pid, "render"]):
                resolution = model.text(_body(req).get("resolution", "native"), "Разрешение")
                return req.send_json(self.render(pid, resolution), HTTPStatus.CREATED)
            case ("GET", ["projects", pid, "exports", n, name]) if name in EXPORT_FILES:
                export = model.find(projects.get(pid)["exports"], _number(n), "Экспорт")
                return _send(req, projects.root / pid / "exports" / str(export["id"]) / name)
            case ("GET", ["queue"]):
                return req.send_json(queue.view())
            case ("POST", ["queue", action]) if action in ("pause", "resume"):
                queue.pause(action == "pause")
                return req.send_json(queue.view())
            case ("POST", ["queue", iid, "cancel"]):
                queue.cancel(iid)
                return req.send_json(queue.view())
            case ("POST", ["queue", "clear"]):
                queue.clear()
                return req.send_json(queue.view())
            case ("POST", ["queue", "reorder"]):
                queue.reorder(_body(req).get("order"))
                return req.send_json(queue.view())
        raise not_found()
