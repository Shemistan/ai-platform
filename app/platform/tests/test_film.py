"""Редактор фильма без HTTP: чистая модель, файлы, настоящие очереди на фейках и ffmpeg."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import unittest
from array import array
from pathlib import Path
from unittest import mock

from aiplatform import config, server
from aiplatform.audio.service import AudioModule
from aiplatform.core import media
from aiplatform.core.fsutil import atomic_write_json
from aiplatform.film import model, script
from aiplatform.film.heroes import Heroes
from aiplatform.film.projects import Projects
from aiplatform.film.service import FilmModule
from aiplatform.photo.service import PhotoModule
from aiplatform.video.service import VideoModule
from tests.fixtures import FAST, NEEDS_FFMPEG, png
from tests.helpers import isolated_config, poll


def modules(ctx):
    return [AudioModule(ctx), PhotoModule(ctx), VideoModule(ctx), FilmModule(ctx)]


def probe(path: Path, ffmpeg: str = "ffmpeg") -> dict:
    cmd = [media.ffprobe_for(ffmpeg), "-v", "error", "-of", "json", "-show_streams", "-show_format", str(path)]
    return json.loads(subprocess.check_output(cmd))


class ProjectTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.heroes = Heroes(self.root / "heroes")
        self.hid = self.heroes.create({"name": "Лис", "description": "рыжий лис"})["id"]
        self.projects = Projects(self.root / "projects", self.heroes)
        self.pid = self.projects.create({"title": "Лес", "style": "акварель"})["id"]
        project = self.projects.add_scene(self.pid, {"title": "Утро", "location": "у реки"})
        self.scene = project["scenes"][0]["id"]
        shot = {"prompt": "ловит рыбу", "scene_id": self.scene, "hero_ids": [self.hid], "camera": "панорама"}
        self.sid = self.projects.add_shot(self.pid, shot)["shots"][0]["id"]
        self.frame = self.root / "image.png"
        self.frame.write_bytes(png())

    def test_durations_and_presets(self):
        self.assertEqual([model.gen_duration(s) for s in (1, 2, 2.01, 4, 6.1, 8)], [2, 2, 3, 4, 8, 8])
        self.assertEqual(model.gen_duration(2.5, (2, 5, 8)), 5)
        self.assertEqual(model.line_duration(0.5), 2)
        self.assertAlmostEqual(model.line_duration(3.1), 3.4)
        self.assertEqual(model.line_duration(7.7), 8)
        with self.assertRaisesRegex(model.ValidationError, "Разбей шот"):
            model.line_duration(7.701)
        with self.assertRaises(model.ValidationError):
            model.gen_duration(8.01)
        self.assertEqual(self.projects.get(self.pid)["preset"], "landscape-m")
        self.assertEqual(self.projects.update(self.pid, {"aspect": "9:16"})["preset"], "portrait-m")
        with self.assertRaises(model.ValidationError):
            self.projects.update(self.pid, {"preset": "landscape-l"})
        self.projects.update_shot(self.pid, self.sid, {"trim_start_s": 4})
        with self.assertRaisesRegex(model.ValidationError, "Подрезка.*8 с"):
            self.projects.update_shot(self.pid, self.sid, {"duration_s": 4.01})

    def test_deleted_heroes_only_ignored_in_old_state(self):
        old = {"hero_ids": ["missing", self.hid], "line": {"hero_id": "missing", "text": "Привет"}}
        heroes = self.heroes.snapshot()
        shot = model.shot({"prompt": "Лес"}, old, {}, heroes)
        self.assertEqual(shot["hero_ids"], [self.hid])
        self.assertIsNone(shot["line"])
        for key, value in old.items():
            with self.assertRaises(model.ValidationError):
                model.shot({key: value}, old, {}, heroes)
        other = self.projects.create({"title": "Поле"})["id"]
        self.projects.add_shot(other, {"line": {"hero_id": self.hid, "text": "Да"}})
        with self.assertRaisesRegex(model.ValidationError, "Лес, Поле"):
            self.projects.delete_hero(self.hid)

    def test_music_name_survives_reload(self):
        source = self.root / "upload.mp3"
        source.write_bytes(b"ID3")
        self.projects.music(self.pid, source, "Лесная песня.mp3")
        project = Projects(self.projects.root, self.heroes).get(self.pid)
        self.assertEqual((project["music"], project["music_name"]), ("music.mp3", "Лесная песня.mp3"))
        self.assertIsNone(self.projects.music(self.pid, None)["music_name"])

    def add_take(self, job_id):
        project = self.projects.get(self.pid)
        sig = model.signature("take", project, project["shots"][0], self.heroes.snapshot())
        folder = self.root / job_id
        folder.mkdir()
        (folder / "video.mp4").write_bytes(job_id.encode())
        meta = {
            "signature": sig,
            "seed": 42,
            "mode": "generate",
            "job_id": job_id,
            "duration_s": 4,
            "preset": "landscape-m",
        }
        self.projects.add_take(self.pid, self.sid, folder, meta)

    def test_prompt_first_frame_and_stale(self):
        p = self.projects
        project = p.get(self.pid)
        one = project["shots"][0]
        cast = self.heroes.snapshot()
        self.assertEqual(model.prompt(project, one, cast), "акварель, у реки, рыжий лис, панорама, ловит рыбу")
        self.assertIsNone(model.first_frame(self.root, project, one, cast))
        angle = self.heroes.add_image(self.hid, self.frame)["images"][0]
        cast = self.heroes.snapshot()
        self.assertEqual(model.first_frame(self.root, project, one, cast), self.heroes.image(self.hid, angle["id"]))
        self.add_take("first")
        project = p.add_shot(self.pid, {"continue_previous": True, "hero_ids": [self.hid]})
        two = project["shots"][1]
        sig = model.signature("take", project, two, cast)
        project = p.update_shot(self.pid, self.sid, {"duration_s": 2})
        shorter = model.signature("take", project, two, cast)
        self.assertNotEqual(shorter, sig)
        project = p.update_shot(self.pid, self.sid, {"trim_start_s": 0.5})
        self.assertNotEqual(model.signature("take", project, two, cast), shorter)
        source, at = model.first_frame(self.root, project, two, cast)
        self.assertEqual(source, model.take_dir(p.root / self.pid, one, 1) / "video.mp4")
        self.assertAlmostEqual(at, 2.5 - 1 / 24)
        p.put_frame(self.pid, two["id"], self.frame)
        project = p.get(self.pid)
        two = project["shots"][1]
        self.assertEqual(model.first_frame(self.root, project, two, cast).name, f"{two['id']}.png")
        sig = model.signature("take", project, two, cast)
        self.add_take("second")
        project = p.select(self.pid, self.sid, 2)
        self.assertEqual(model.signature("take", project, two, cast), sig)
        p.put_frame(self.pid, self.sid, self.frame)
        self.assertFalse(p.get(self.pid)["shots"][0]["frame_stale"])
        for change in (
            lambda: p.update(self.pid, {"style": "гуашь"}),
            lambda: p.update_scene(self.pid, self.scene, {"location": "на берегу"}),
            lambda: p.update_shot(self.pid, self.sid, {"prompt": "идёт"}),
            lambda: self.heroes.update(self.hid, {"description": "лисенок"}),
        ):
            change()
            self.assertTrue(p.get(self.pid)["shots"][0]["frame_stale"])
            p.put_frame(self.pid, self.sid, self.frame)

    def test_crud_order_and_atomic_script(self):
        p = self.projects
        sid = p.add_shot(self.pid, {"duration_s": 1})["shots"][1]["id"]
        self.assertEqual(p.reorder(self.pid, [sid, self.sid])["shots"][0]["id"], sid)
        with self.assertRaises(model.ValidationError):
            p.reorder(self.pid, [sid, sid])
        with self.assertRaises(model.ValidationError):
            p.append_script(self.pid, [{"title": "Парк", "shots": [{"prompt": "ночь"}, {"duration_s": 9}]}])
        self.assertEqual(len(p.get(self.pid)["scenes"]), 1)
        self.assertEqual(p.delete_shot(self.pid, sid)["shots"][0]["id"], self.sid)
        self.assertEqual(p.delete_scene(self.pid, self.scene)["shots"][0]["scene_id"], "")
        self.assertEqual(p.update(self.pid, {"title": "Озеро"})["title"], "Озеро")
        self.assertEqual(p.list()[0]["shot_count"], 1)
        p.delete(self.pid)
        self.assertEqual(p.list(), [])
        with self.assertRaises(model.Missing):
            p.get(self.pid)

    def test_immutable_takes_archive_and_reload(self):
        self.add_take("first")
        self.add_take("second")
        p = self.projects
        one = p.get(self.pid)["shots"][0]
        self.assertEqual(one["active_take"], 1)
        folder = model.take_dir(p.root / self.pid, one, 1)
        original = (folder / "take.json").read_bytes()
        self.assertEqual(json.loads(original)["schema"], 1)
        self.assertIsNone(p.archive(self.pid, self.sid, 1)["shots"][0]["active_take"])
        with self.assertRaises(model.ValidationError):
            p.select(self.pid, self.sid, 1)
        p.select(self.pid, self.sid, 2)
        loaded = Projects(p.root, self.heroes)
        self.assertTrue(loaded.get(self.pid)["shots"][0]["takes"][0]["archived"])
        loaded.archive(self.pid, self.sid, 1, False)
        self.assertEqual(loaded.select(self.pid, self.sid, 1)["shots"][0]["active_take"], 1)
        self.assertEqual((folder / "take.json").read_bytes(), original)
        self.assertEqual((folder / "video.mp4").read_bytes(), b"first")

    def test_damaged_take_does_not_hide_other_takes(self):
        self.add_take("first")
        self.add_take("second")
        folder = self.projects.root / self.pid / "shots" / self.sid / "takes" / "1"
        atomic_write_json(folder / "take.json", {"seed": 2})
        loaded = Projects(self.projects.root, self.heroes)
        shot = loaded.get(self.pid)["shots"][0]
        self.assertTrue((folder / "take.json.bad").exists())
        self.assertIsNone(shot["active_take"])
        self.assertEqual([take["id"] for take in shot["takes"]], [2])
        loaded.update(self.pid, {"title": "Луг"})
        self.assertEqual(len(json.loads((loaded.root / self.pid / "project.json").read_text())["shots"][0]["takes"]), 1)

    def test_unreadable_takes_survive_project_edits(self):
        self.add_take("first")
        self.add_take("second")
        folder = self.projects.root / self.pid / "shots" / self.sid / "takes"
        future = folder / "1" / "take.json"
        missing = folder / "2" / "take.json"
        original = future.read_bytes()
        atomic_write_json(future, {"schema": 999})
        missing.rename(missing.with_suffix(".tmp"))
        loaded = Projects(self.projects.root, self.heroes)
        shot = loaded.update_shot(self.pid, self.sid, {"prompt": "лето"})["shots"][0]
        self.assertEqual(shot["takes"], [])
        self.assertEqual(shot["active_take"], 1)
        self.assertNotIn("_unreadable", shot)
        self.assertEqual(json.loads(future.read_text()), {"schema": 999})
        future.write_bytes(original)
        missing.with_suffix(".tmp").rename(missing)
        restored = Projects(self.projects.root, self.heroes).get(self.pid)["shots"][0]
        self.assertEqual(restored["active_take"], 1)
        self.assertEqual([t["id"] for t in restored["takes"]], [1, 2])

    def test_schema_quarantine_and_future_data(self):
        root = self.projects.root
        path = root / self.pid / "project.json"
        self.assertEqual(json.loads(path.read_text())["schema"], 1)
        broken = root / "broken" / "project.json"
        future = root / "future" / "project.json"
        atomic_write_json(broken, {"schema": 1, "id": "broken"})
        atomic_write_json(future, {"schema": 999})
        loaded = Projects(root, self.heroes)
        self.assertEqual(len(loaded.list()), 1)
        self.assertTrue(broken.with_suffix(".json.bad").exists())
        self.assertTrue(future.exists())
        self.assertEqual(len(loaded.load_problems), 2)
        (self.heroes.root / self.hid / "hero.json").write_text("!")
        self.assertFalse(Heroes(self.heroes.root).snapshot())


@NEEDS_FFMPEG
class QueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = mock.patch.dict(os.environ, FAST | {"FAKE_LTX_STEP_DELAY": "0.002", "FAKE_LTX_NO_FFMPEG": ""})
        env.start()
        self.addCleanup(env.stop)
        self.config = config.load(isolated_config({"AIP_DATA_DIR": tmp.name, "AIP_BACKEND": "fake"}))
        self.start()
        self.hero = self.film.heroes.create({"name": "Лис", "voice": {"engine": "espeech", "voice": "M1"}})
        self.pid = self.projects.create({"title": "Тропа", "preset": "landscape-s"})["id"]
        self.line = {"text": "Как здесь красиво!", "hero_id": self.hero["id"], "on_camera": True}
        self.sid = self.projects.add_shot(self.pid, {"prompt": "Лис говорит", "line": self.line})["shots"][0]["id"]

    def start(self):
        self.app = server.App(self.config, modules)
        self.addCleanup(self.app.close)
        self.film = self.app.modules["film"]
        self.queue = self.film.director
        self.projects = self.film.projects

    def settle(self):
        items = poll(
            lambda: self.queue.view()["items"], lambda rows: all(i["status"] not in ("queued", "running") for i in rows)
        )
        self.assertTrue(all(i["status"] == "done" for i in items), items)
        return items

    def test_dependency_pause_restart_and_retake(self):
        self.projects.update_shot(self.pid, self.sid, {"trim_start_s": 0.5})
        two = self.projects.add_shot(self.pid, {"prompt": "уходит", "duration_s": 1.23, "continue_previous": True})[
            "shots"
        ][1]
        self.queue.pause(True)
        self.queue.enqueue("line", self.pid)
        self.queue.enqueue("take", self.pid, two["id"])
        self.queue.enqueue("take", self.pid, self.sid)
        self.app.close()
        self.start()
        self.assertTrue(self.queue.view()["paused"])
        self.assertEqual({i["status"] for i in self.queue.view()["items"]}, {"queued"})
        self.assertIn("предыдущего", self.queue.view()["items"][1]["waiting"])
        self.assertEqual(self.queue.view()["items"][1]["project_title"], "Тропа")
        self.queue.pause(False)
        line, second, first = self.settle()
        self.assertLessEqual(line["finished_at"], first["started_at"])
        self.assertLessEqual(first["finished_at"], second["started_at"])
        video = self.app.modules["video"].jobs
        job = video.get(first["job_id"])
        self.assertEqual(job["mode"], "a2v")
        self.assertTrue(any(s["codec_type"] == "audio" for s in probe(video.video_path(job["id"]))["streams"]))
        wav = self.app.ctx.uploads.path(job["audio_upload_id"])
        self.assertAlmostEqual(media.duration(wav), job["duration_s"] + 1 / 24 + 0.05, places=3)
        frame = video.get(second["job_id"])["frames"][0]
        prior = self.projects.get(self.pid)["shots"][0]
        self.assertEqual(job["duration_s"], model.gen_duration(prior["duration_s"] + 0.5))
        folder = model.take_dir(self.projects.root / self.pid, prior, 1)
        visible = self.app.ctx.uploads.path(frame["upload_id"]).read_bytes()
        self.assertNotEqual(visible, (folder / "last.png").read_bytes())
        expected = self.root / "visible.png"
        subprocess.run([
            self.config.ffmpeg, "-loglevel", "error", "-i", str(folder / "video.mp4"),
            "-ss", str(0.5 + prior["duration_s"] - 1 / 24), "-frames:v", "1", str(expected),
        ], check=True)  # fmt: skip
        self.assertEqual(visible, expected.read_bytes())
        self.queue.enqueue(
            "retake", self.pid, self.sid, options={"start_s": 0.25, "end_s": 1.25, "prompt": "улыбается"}
        )
        self.settle()
        first = self.projects.get(self.pid)["shots"][0]
        self.assertEqual([take["mode"] for take in first["takes"]], ["a2v", "retake"])
        self.assertTrue(self.projects.select(self.pid, self.sid, 2)["shots"][1]["stale"])
        poll(lambda: (self.root / "notifications.log").exists(), bool)

    def test_restart_collects_ready_job_and_retries_interruption(self):
        self.queue.pause(True)
        self.queue.enqueue("line", self.pid)
        self.queue.enqueue("frame", self.pid, self.sid)
        jobs = self.app.modules["audio"].jobs
        done = jobs.wait(jobs.create({"text": self.line["text"], **self.hero["voice"]})["id"])
        self.app.close()
        state = json.loads(self.queue.path.read_text())
        state["paused"] = False
        project = self.projects.get(self.pid)
        sig = model.signature("line", project, project["shots"][0], self.film.heroes.snapshot())
        state["items"][0].update(job_id=done["id"], attempts=1, status="running", signature=sig)
        state["items"][1].update(job_id="123456abcdef", attempts=1, status="running")
        atomic_write_json(self.queue.path, state)
        path = self.root / "photo" / "jobs" / "123456abcdef" / "job.json"
        atomic_write_json(
            path,
            {"id": "123456abcdef", "status": "running", "created_at": 1, "started_at": 1, "progress": {}, "log": []},
        )
        self.start()
        line, frame = self.settle()
        self.assertEqual((line["job_id"], line["attempts"]), (done["id"], 1))
        self.assertEqual(frame["attempts"], 2)
        self.assertTrue((self.projects.root / self.pid / "lines" / f"{self.sid}.mp3").exists())
        self.assertEqual(len(self.app.modules["audio"].jobs.list()), 1)

    def test_close_while_photo_waits_for_gpu(self):
        with self.app.ctx.gate.hold("Проверка"):
            self.queue.enqueue("frame", self.pid)
            poll(self.app.ctx.gate.waiting, bool)
            poll(lambda: self.queue.view()["items"][0]["job_id"], bool)
            self.app.close()
        self.assertFalse(self.queue._worker.is_alive())
        self.start()
        self.assertEqual(self.settle()[0]["attempts"], 2)
        self.assertTrue(self.projects.get(self.pid)["shots"][0]["frame"])

    def test_queue_quarantine_and_future_version(self):
        self.app.close()
        atomic_write_json(self.queue.path, {"schema": 1, "items": [{}], "paused": False})
        self.start()
        self.assertTrue(self.queue.path.with_suffix(".json.bad").exists())
        self.assertTrue(self.film.problems())
        self.app.close()
        atomic_write_json(self.queue.path, {"schema": 999})
        self.start()
        with self.assertRaises(model.ValidationError):
            self.queue.pause(True)
        self.assertEqual(json.loads(self.queue.path.read_text()), {"schema": 999})

    def test_vertical_still_without_dialogue(self):
        self.projects.update(self.pid, {"aspect": "9:16", "ai_badge": media.has_filter(self.config.ffmpeg, "drawtext")})
        self.projects.update_shot(self.pid, self.sid, {"line": None, "duration_s": 1})
        source = self.root / "still.png"
        source.write_bytes(png(256, 320))
        self.projects.put_frame(self.pid, self.sid, source)
        self.film.render(self.pid, "720p")
        folder = self.projects.root / self.pid / "exports" / "1"
        self.assertEqual(media.video_size(folder / "film.mp4"), (720, 1280))
        self.assertEqual((folder / "subtitles.srt").read_text(), "")
        self.assertEqual(probe(folder / "film.mp4")["format"]["tags"]["comment"], "AI-generated")

    def test_cancel_reorder_and_failure_isolated(self):
        self.queue.pause(True)
        good = self.queue.enqueue("line", self.pid)[0]
        bad = self.queue.enqueue("take", self.pid)[0]
        canceled = self.queue.enqueue("frame", self.pid)[0]
        self.queue.cancel(canceled["id"])
        self.queue.reorder([bad["id"], good["id"]])
        self.queue.pause(False)
        items = poll(lambda: self.queue.view()["items"], lambda rows: rows[1]["status"] == "done")
        self.assertEqual([i["status"] for i in items], ["failed", "done", "canceled"])
        self.queue.clear()
        self.assertEqual(self.queue.view()["items"], [])
        self.queue.pause(True)
        self.queue.enqueue("line", self.pid, self.sid)
        self.assertIsNotNone(self.queue.view()["eta_s"])

    def test_missing_or_failed_dependency_and_own_frame(self):
        two = self.projects.add_shot(self.pid, {"prompt": "лес", "continue_previous": True})["shots"][1]
        for enqueue_first in (False, True):
            self.queue.pause(True)
            self.queue.enqueue("take", self.pid, two["id"])
            if enqueue_first:
                self.queue.enqueue("take", self.pid, self.sid)  # нет озвучки
            self.queue.pause(False)
            items = poll(lambda: self.queue.view()["items"], lambda rows: rows[0]["status"] == "failed")
            self.assertEqual(items[0]["error"], "Предыдущий шот без дубля — сгенерируй его сначала")
            self.assertTrue(all(i["status"] == "failed" for i in items))
            self.queue.clear()
        frame = self.root / "own.png"
        frame.write_bytes(png())
        self.projects.put_frame(self.pid, two["id"], frame)
        self.queue.enqueue("take", self.pid, two["id"])
        self.settle()

    def test_running_write_failure_retries(self):
        failed = threading.Event()
        save = self.queue._save

        def fail_once():
            if not failed.is_set() and self.queue._items[0]["status"] == "running":
                failed.set()
                raise OSError("нет места")
            save()

        with (
            mock.patch.object(self.queue, "_save", fail_once),
            mock.patch("aiplatform.film.director.log.internal_error"),
        ):
            self.queue.enqueue("line", self.pid)
            self.assertTrue(failed.wait(5))
            self.assertEqual(self.queue.view()["items"][0]["status"], "queued")
            self.settle()

    def test_history_by_finish_time_keeps_pending(self):
        self.queue.pause(True)
        pending = self.queue.enqueue("line", self.pid)[0]
        with self.queue._cond:
            for n in reversed(range(203)):
                status = ("done", "canceled", "failed")[n % 3]
                self.queue._items.append(pending | {"id": str(n), "status": status, "finished_at": n})
            self.queue._save()
        items = json.loads(self.queue.path.read_text())["items"]
        self.assertEqual(items, self.queue._items)
        self.assertEqual(items[0], pending)
        self.assertEqual([i["finished_at"] for i in items[1:]], list(reversed(range(3, 203))))

    def test_manual_frame_wins_even_before_worker_starts(self):
        self.queue.pause(True)
        self.queue.enqueue("frame", self.pid, self.sid)
        manual = self.root / "manual.png"
        manual.write_bytes(png(128, 128))
        self.projects.put_frame(self.pid, self.sid, manual, job_id="from-photo")
        self.queue.pause(False)
        item = self.settle()[0]
        self.assertEqual(item["note"], "кадр уже заменён вручную")
        self.assertEqual(
            (self.projects.root / self.pid / "frames" / f"{self.sid}.png").read_bytes(), manual.read_bytes()
        )
        self.assertEqual(self.projects.get(self.pid)["shots"][0]["frame"]["job_id"], "from-photo")

    def test_cancel_during_probe_and_after_collection(self):
        def cancel_during_probe(*args):
            self.queue.cancel(self.queue.view()["items"][0]["id"])
            return 1.0

        collect = self.queue._collect

        def cancel_after(item, job):
            collect(item, job)
            self.queue.cancel(item["id"])

        with mock.patch.object(self.app.ctx.notifier, "send") as notify:
            with mock.patch.object(media, "duration", cancel_during_probe):
                self.queue.enqueue("line", self.pid)
                poll(lambda: self.queue.view()["items"][0]["status"], lambda s: s == "canceled")
            self.queue.clear()
            with mock.patch.object(self.queue, "_collect", cancel_after):
                self.queue.enqueue("frame", self.pid)
                self.settle()
                poll(lambda: notify.call_count, bool)
            self.assertEqual(notify.call_count, 1)
        shot = self.projects.get(self.pid)["shots"][0]
        self.assertIsNone(shot["audio"])
        self.assertTrue(shot["frame"])

    def test_delete_cancels_submitted_job_and_pending_items(self):
        two = self.projects.add_shot(self.pid, {"prompt": "снег"})["shots"][1]
        with self.app.ctx.gate.hold("Проверка"):
            self.queue.enqueue("frame", self.pid)
            poll(self.app.ctx.gate.waiting, bool)
            jid = poll(lambda: self.queue.view()["items"][0]["job_id"], bool)
            self.queue.pause(True)
            self.queue.delete(self.pid, self.sid)
            self.assertEqual([i["status"] for i in self.queue.view()["items"]], ["canceled", "queued"])
            self.assertEqual(self.queue.view()["items"][1]["shot_id"], two["id"])
            self.queue.delete(self.pid)
        poll(lambda: self.app.modules["photo"].jobs.get(jid)["status"], lambda s: s == "canceled")
        self.assertEqual([i["status"] for i in self.queue.view()["items"]], ["canceled", "canceled"])

    def test_portrait_fills_landscape_without_bars(self):
        portrait = self.root / "hero.png"
        target = self.root / "shot.png"
        portrait.write_bytes(png(128, 256))
        self.film.renderer.image(portrait, target, (320, 160))
        self.assertEqual(media.video_size(target), (320, 160))
        raw = subprocess.check_output([
            self.config.ffmpeg, "-loglevel", "error", "-i", str(target), "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ])  # fmt: skip
        self.assertTrue(any(raw[:60]))
        self.assertTrue(any(raw[-60:]))

    def test_a2v_trim_and_subtitles(self):
        self.projects.update_shot(self.pid, self.sid, {"trim_start_s": 0.5})
        self.queue.enqueue("line", self.pid)
        self.queue.enqueue("take", self.pid)
        self.settle()
        folder = self.projects.root / self.pid / "exports"
        for n, trim in enumerate((0.5, 0.05), 1):
            self.projects.update_shot(self.pid, self.sid, {"trim_start_s": trim})
            project = self.film.render(self.pid, "native")
            out = folder / str(n)
            cue = json.loads((out / "manifest.json").read_text())["lines"][0]
            self.assertAlmostEqual(cue["s"], max(0, 0.15 - trim))
            self.assertAlmostEqual(cue["e"], project["shots"][0]["audio"]["duration_s"] + 0.15 - trim)
            self.assertAlmostEqual(cue["trim_s"], max(0, trim - 0.15))
            start = "00:00:00,000" if n == 1 else "00:00:00,100"
            self.assertIn(start + " --> ", (out / "subtitles.srt").read_text())
            # Фейковая озвучка — непрерывный тон. Проверяем границы звука и после кодирования в AAC.
            raw = subprocess.check_output([
                self.config.ffmpeg, "-loglevel", "error", "-i", str(out / "film.mp4"),
                "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
            ])  # fmt: skip
            audible = [i / 8000 for i, sample in enumerate(array("h", raw)) if abs(sample) > 300]
            self.assertAlmostEqual(audible[0], cue["s"], delta=0.03)
            self.assertAlmostEqual(audible[-1], cue["e"], delta=0.06)

    def test_script_and_export_still_music_and_rounding(self):
        scenes = script.parse(
            "Лис: Как здесь красиво!\nЛис исчезает.", self.film.heroes.snapshot(), self.film.llm_cmd, self.film._cancel
        )
        project = self.projects.append_script(self.pid, scenes)
        self.assertEqual(len(project["shots"]), 3)
        self.assertEqual(project["shots"][1]["line"]["hero_id"], self.hero["id"])
        self.queue.enqueue("line", self.pid)
        self.queue.enqueue("frame", self.pid)
        self.queue.enqueue("take", self.pid, self.sid)
        self.settle()
        source = self.projects.root / self.pid / "lines" / f"{self.sid}.mp3"
        self.projects.music(self.pid, source)
        self.projects.update_shot(self.pid, project["shots"][-1]["id"], {"duration_s": 1.23})
        for _ in range(4):
            sid = self.projects.add_shot(self.pid, {"duration_s": 1.23})["shots"][-1]["id"]
            self.projects.put_frame(self.pid, sid, self.projects.root / self.pid / "frames" / f"{self.sid}.png")
        project = self.film.render(self.pid, "native")
        self.assertIn("manifest.json", project["exports"][0]["files"])
        out = self.projects.root / self.pid / "exports" / "1"
        info = probe(out / "film.mp4")
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual(video["avg_frame_rate"], "24/1")
        self.assertEqual((video["width"], video["height"]), (512, 320))
        self.assertTrue(any(s["codec_type"] == "audio" for s in info["streams"]))
        seconds = sum(s["duration_s"] for s in project["shots"])
        self.assertAlmostEqual(float(info["format"]["duration"]), seconds, delta=1 / 24)
        self.assertEqual(int(video["nb_frames"]), round(seconds * 24))
        packets = json.loads(subprocess.check_output([
            media.ffprobe_for(self.config.ffmpeg), "-v", "error", "-select_streams", "a",
            "-show_entries", "packet=pts", "-of", "json", str(out / "film.mp4"),
        ]))["packets"]  # fmt: skip
        pts = [p["pts"] for p in packets]
        self.assertGreater(len(pts), 100)
        self.assertEqual({b - a for a, b in zip(pts, pts[1:], strict=False)}, {1024})
        self.assertIn("00:00:00,150", (out / "subtitles.srt").read_text())
        self.assertEqual((out / "subtitles.srt").read_text().count(self.line["text"]), 2)
        self.assertEqual(json.loads((out / "manifest.json").read_text())["frames"], round(seconds * 24))


class SpeechSyncedTest(unittest.TestCase):
    """Подрезка сдвигает реплику и для доработки a2v-дубля: retake не меняет звук исходника."""

    def test_retake_of_a2v_is_synced(self):
        shot = {"takes": [
            {"id": 1, "mode": "a2v"},
            {"id": 2, "mode": "retake", "take_id": 1},
            {"id": 3, "mode": "generate"},
            {"id": 4, "mode": "retake", "take_id": 3},
        ]}  # fmt: skip
        takes = {t["id"]: t for t in shot["takes"]}
        self.assertTrue(model.speech_synced(shot, takes[1]))
        self.assertTrue(model.speech_synced(shot, takes[2]))
        self.assertFalse(model.speech_synced(shot, takes[3]))
        self.assertFalse(model.speech_synced(shot, takes[4]))

    def test_cycle_does_not_hang(self):
        shot = {"takes": [{"id": 1, "mode": "retake", "take_id": 2}, {"id": 2, "mode": "retake", "take_id": 1}]}
        self.assertFalse(model.speech_synced(shot, shot["takes"][0]))
