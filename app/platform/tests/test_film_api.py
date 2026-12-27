"""Сквозной путь от героя до фильма через HTTP платформы."""

from __future__ import annotations

import json

from aiplatform.core import media
from tests.fixtures import FAST, NEEDS_FFMPEG, png
from tests.helpers import PlatformCase

API = "/api/film"


@NEEDS_FFMPEG
class FilmApiTest(PlatformCase):
    process_env = FAST | {"FAKE_LTX_STEP_DELAY": "0.002", "FAKE_LTX_NO_FFMPEG": ""}

    def post(self, path, data=None, expected=200):
        status, body = self.json("POST", API + path, data)
        self.assertEqual(status, expected, body)
        return body

    def get(self, path):
        status, body = self.json("GET", API + path)
        self.assertEqual(status, 200, body)
        return body

    def settle(self):
        queue = self.poll(
            API + "/queue", lambda q: all(i["status"] not in ("queued", "running") for i in q["items"]), timeout=90
        )
        for item in queue["items"]:
            self.assertEqual(item["status"], "done", item)
        return queue["items"]

    def test_three_shots_to_film(self):
        self.assertEqual(self.get("/config")["video_model"], "ltx-2.5-q4")
        voice = {"engine": "espeech", "voice": "M1", "speed": 1.0}
        hero = self.post("/heroes", {"name": "Лис", "description": "рыжий лис", "voice": voice}, 201)
        hid = hero["id"]
        image = png(320, 256)
        upload = self.post("/uploads", image, 201)
        hero = self.post(f"/heroes/{hid}/images", {"upload_id": upload["id"]}, 201)
        self.assertEqual(self.call("GET", hero["images"][0]["url"])[2], image)
        self.assertEqual(hero["voice"], voice)

        project = self.post("/projects", {"title": "Лес", "preset": "landscape-s", "style": "акварель"}, 201)
        base = f"/projects/{project['id']}"
        scene = self.post(base + "/scenes", {"title": "Парк", "location": "у ручья"}, 201)["scenes"][0]
        for n, action in enumerate(("Лис идёт", "Лис говорит", "Лис убегает")):
            data = {"prompt": action, "hero_ids": [hid], "scene_id": scene["id"], "duration_s": 1.4}
            if n < 2:
                data["line"] = {"hero_id": hid, "text": ("Я уже здесь.", "Пойдём со мной.")[n], "on_camera": n == 1}
            project = self.post(base + "/shots", data, 201)
        for action, count in (("lines-all", 2), ("frames-all", 3), ("takes-all", 3)):
            jobs = self.post(f"{base}/{action}", expected=202)
            self.assertEqual(len(jobs["items"]), count)
            self.settle()
        project = self.get(base)
        self.assertEqual([s["takes"][0]["mode"] for s in project["shots"]], ["generate", "a2v", "generate"])
        self.assertEqual(self.post(base + "/takes-all", expected=202)["items"], [])
        for shot in project["shots"]:
            take = shot["takes"][0]
            self.assertEqual(self.call("GET", take["thumb_url"])[0], 200)
            self.assertEqual(self.call("GET", take["video_url"], headers={"Range": "bytes=0-9"})[0], 206)
            self.assertEqual(self.call("GET", shot["frame_url"])[0], 200)
            if shot["line"]:
                self.assertEqual(self.call("GET", shot["line_url"])[0], 200)
            video = self.json("GET", "/api/video/jobs/" + take["job_id"])[1]
            self.assertEqual(video["frames"][0]["frame_idx"], 0)
            self.assertEqual(video["mode"], take["mode"])
            self.post(f"{base}/shots/{shot['id']}/takes/1/select")
        photos = self.json("GET", "/api/photo/jobs")[1]["jobs"]
        self.assertEqual([j["mode"] for j in photos], ["img2img"] * 3)

        result = self.post(base + "/render", expected=201)
        files = result["exports"][0]["files"]
        status, headers, data = self.call("GET", files["film.mp4"], headers={"Range": "bytes=0-15"})
        self.assertEqual((status, headers["Content-Type"], len(data)), (206, "video/mp4", 16))
        srt = self.call("GET", files["subtitles.srt"])[2].decode()
        self.assertIn("Пойдём со мной.", srt)
        manifest = json.loads(self.call("GET", files["manifest.json"])[2])
        self.assertEqual((manifest["fps"], len(manifest["shots"])), (24, 3))
        out = self.config.data_dir / "film" / "projects" / project["id"] / "exports" / "1" / "film.mp4"
        self.assertAlmostEqual(media.duration(out), sum(s["duration_s"] for s in project["shots"]), delta=1 / 24)
        self.assertEqual(self.call("GET", files["film.mp4"].replace("film.mp4", "project.json"))[0], 404)

    def test_hero_angles_script_and_actions(self):
        hid = self.post("/heroes", {"name": "Лис"}, 201)["id"]
        base = f"/heroes/{hid}"
        photo = self.post(base + "/images/generate", {"prompt": "Лис в лесу"}, 202)
        self.assertEqual(photo["kind"], "frame")
        self.settle()
        self.post(base + "/images/generate", {"prompt": "поверни героя в профиль"}, 202)
        last = self.settle()[-1]
        angle = self.get(base)["images"][1]
        self.assertEqual(self.json("GET", "/api/photo/jobs/" + last["job_id"])[1]["mode"], "img2img")
        self.assertEqual(self.post(f"{base}/images/{angle['id']}/main")["images"][0], angle)
        self.post(f"{base}/images/{angle['id']}/delete")
        self.post(base + "/images", {"job_id": last["job_id"]}, 201)
        pid = self.post("/projects", {"title": "Прогулка"}, 201)["id"]
        path = f"/projects/{pid}"
        project = self.post(path + "/parse-script", {"text": "Лис: Слышишь этот шум?\nЛис оборачивается."})
        sid = project["shots"][0]["id"]
        self.assertEqual(project["shots"][0]["line"]["hero_id"], hid)
        shot = f"{path}/shots/{sid}"
        self.post(shot + "/retake", {"source_video": "/tmp/file.mp4", "prompt": "другой"}, 400)
        self.post(shot + "/frame", {"upload_id": self.post("/uploads", png(), 201)["id"]})
        self.assertEqual(self.call("GET", API + shot + "/frame")[0], 200)
        self.post("/queue/pause")
        item = self.post(shot + "/line", expected=202)
        self.post(f"/queue/{item['id']}/cancel")
        self.assertEqual(self.post("/queue/clear")["items"], [])
        self.assertFalse(self.post("/queue/resume")["paused"])
        self.post(path + "/delete")
        self.assertEqual(self.json("GET", API + path)[0], 404)
        self.post(base + "/delete")
        self.assertEqual(self.get("/heroes")["heroes"], [])

    def test_music_name_hero_guard_and_queue_actions(self):
        hid = self.post("/heroes", {"name": "Лис"}, 201)["id"]
        pid = self.post("/projects", {"title": "Лес"}, 201)["id"]
        base = f"/projects/{pid}"
        upload = self.post("/uploads", b"ID3" + bytes(128), 201)
        self.post(base + "/music", {"upload_id": upload["id"], "music_name": "Песня лиса.mp3"})
        self.assertEqual(self.get(base)["music_name"], "Песня лиса.mp3")
        self.assertIsNone(self.post(base + "/music/delete")["music_name"])
        scene = self.post(base + "/scenes", {"title": "Утро"}, 201)["scenes"][0]
        for _ in range(2):
            project = self.post(base + "/shots", {"scene_id": scene["id"], "hero_ids": [hid]}, 201)
        self.assertIn("Лес", self.post(f"/heroes/{hid}/delete", expected=400)["error"])
        project = self.post(f"{base}/scenes/{scene['id']}/delete")
        self.assertEqual(project["shots"][0]["scene_id"], "")
        self.post("/queue/pause")
        first, second = self.post(base + "/takes-all", expected=202)["items"]
        order = [second["id"], first["id"]]
        queue = self.post("/queue/reorder", {"order": order})["items"]
        self.assertEqual([i["id"] for i in queue], order)
        self.assertEqual(queue[0]["project_title"], "Лес")
        self.post(f"{base}/shots/{first['shot_id']}/delete")
        self.assertEqual([i["status"] for i in self.get("/queue")["items"]], ["queued", "canceled"])
        self.post(base + "/delete")
        self.assertEqual([i["status"] for i in self.get("/queue")["items"]], ["canceled", "canceled"])
        self.post(f"/heroes/{hid}/delete")
