"""Вкладка «Модели» (PRD-036): раскладка по разделам, корень из настроек, отчёт, загрузка, перенос."""

import json
import re
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

from aiplatform import config as config_module
from aiplatform.core import layout
from aiplatform.models import catalog
from aiplatform.models import layout as layout_module
from aiplatform.photo import models as photo_models
from tests import TMP_ROOT
from tests.helpers import PlatformCase, isolated_config

NARRATOR_SRC = Path(__file__).resolve().parents[2] / "narrator" / "src" / "narrator"
Usage = namedtuple("Usage", "total used free")


class PlaceTest(unittest.TestCase):
    def test_new_section_wins_old_root_until_moved_new_by_default(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            root = Path(tmp)
            self.assertEqual(layout.place(root, layout.PHOTO, "z"), root / "photo" / "z")
            (root / "z").mkdir()
            self.assertEqual(layout.place(root, layout.PHOTO, "z"), root / "z")
            (root / "photo" / "z").mkdir(parents=True)
            self.assertEqual(layout.place(root, layout.PHOTO, "z"), root / "photo" / "z")

    def test_tts_names_match_narrator(self):
        """Имена моделей озвучки, которые раскладывает платформа, — те же, что ищет движок."""
        models_py = (NARRATOR_SRC / "models.py").read_text(encoding="utf-8")
        names = set(re.findall(r'^[A-Z]+ = "([^"]+)"$', models_py, re.M)) - {
            "/Volumes/External SSD/local_models",
            "voices",
            "tts",
        }
        mlx = re.search(r'^CACHE_DIR = "([^"]+)"', (NARRATOR_SRC / "mlx_engines.py").read_text(), re.M)
        names.add(mlx.group(1))
        self.assertEqual(set(layout_module.TTS_NAMES), names)
        section = re.search(r'^SECTION = "([^"]+)"', models_py, re.M)
        self.assertEqual(section.group(1), layout.TTS)


class LayoutMoveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TMP_ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("z-image-turbo-mflux-q8", "flux2-swift-mlx", "models", "ltx-2.5-mlx-q4", "SadTalker", "ruaccent"):
            (self.root / name).mkdir()
            (self.root / name / "w.bin").write_bytes(b"x")
        (self.root / "voices").mkdir()
        (self.root / "01_photo").mkdir()
        (self.root / "01_photo" / "big.bin").write_bytes(b"x" * 1000)
        (self.root / "avatar" / "sadtalker-cd4c046").mkdir(parents=True)  # программа диктора на диске

    def test_plan_lists_moves_and_keeps_unknown(self):
        plan = layout_module.plan(self.root)
        self.assertIn(("flux2-swift-mlx", "photo/flux2-swift-mlx"), plan.moves)
        self.assertIn(("models", "photo/models"), plan.moves, "энкодер Klein — рядом с Flux2CLI")
        self.assertIn(("ruaccent", "tts/ruaccent"), plan.moves)
        self.assertIn(("SadTalker", "avatar/SadTalker"), plan.moves)
        self.assertEqual([e["name"] for e in plan.extras], ["01_photo"])
        self.assertNotIn("voices", [a for a, _ in plan.moves])

    def test_apply_moves_and_undo_restores(self):
        result = layout_module.apply(self.root)
        self.assertEqual(result["conflicts"], [])
        self.assertTrue((self.root / "photo" / "z-image-turbo-mflux-q8" / "w.bin").is_file())
        self.assertTrue((self.root / "video" / "ltx-2.5-mlx-q4").is_dir())
        self.assertTrue((self.root / "avatar" / "sadtalker-cd4c046").is_dir())
        self.assertFalse((self.root / "ruaccent").exists())
        self.assertEqual(layout_module.plan(self.root).moves, [])
        self.assertEqual(len(layout_module.journal(self.root)), 6)

        result = layout_module.undo(self.root)
        self.assertEqual(result["conflicts"], [])
        self.assertTrue((self.root / "ruaccent" / "w.bin").is_file())
        self.assertFalse((self.root / "photo").exists(), "пустой раздел убран")
        self.assertTrue((self.root / "avatar").is_dir(), "в разделе осталась программа — не трогаем")
        self.assertFalse((self.root / layout_module.JOURNAL).exists())

    def test_existing_target_is_a_conflict_not_overwritten(self):
        (self.root / "tts" / "ruaccent").mkdir(parents=True)
        result = layout_module.apply(self.root)
        self.assertEqual([c["from"] for c in result["conflicts"]], ["ruaccent"])
        self.assertTrue((self.root / "ruaccent" / "w.bin").is_file())

    def test_journal_steps_outside_project_are_skipped(self):
        (self.root / "precious").mkdir()
        steps = [["../x", "photo/x"], ["01_photo", "photo/01_photo"], ["precious", "voices"]]
        (self.root / layout_module.JOURNAL).write_text(json.dumps({"moves": steps}))
        result = layout_module.undo(self.root)
        self.assertEqual(result["moved"], [])
        self.assertEqual(len(result["conflicts"]), 3)
        self.assertTrue((self.root / "precious").is_dir() and (self.root / "01_photo").is_dir())

    def test_symlink_is_not_moved_and_its_target_stays(self):
        (self.root / "voices" / "me.wav").write_bytes(b"v")
        (self.root / "loras").symlink_to(self.root / "voices")
        outside = tempfile.TemporaryDirectory(dir=TMP_ROOT)
        self.addCleanup(outside.cleanup)
        (self.root / "silero").symlink_to(outside.name)
        result = layout_module.apply(self.root)
        self.assertEqual({c["from"] for c in result["conflicts"]}, {"loras", "silero"})
        self.assertTrue((self.root / "voices" / "me.wav").is_file(), "голос человека на месте")
        self.assertTrue((self.root / "loras").is_symlink())
        self.assertEqual(len(layout_module.journal(self.root)), 6, "остальное перенесено и записано")

    def test_failure_midway_still_writes_journal(self):
        real = layout_module.os.rename
        calls = []

        def flaky(src, dst):
            calls.append(src)
            if len(calls) == 2:
                raise OSError(5, "Input/output error")
            real(src, dst)

        with mock.patch.object(layout_module.os, "rename", flaky):
            result = layout_module.apply(self.root)
        self.assertEqual(len(result["moved"]), 5)
        self.assertEqual(len(layout_module.journal(self.root)), 5)
        layout_module.undo(self.root)
        self.assertFalse((self.root / layout_module.JOURNAL).exists())

    def test_journal_that_cannot_be_written_stops_before_any_move(self):
        full = OSError(28, "No space left on device")
        with mock.patch.object(layout_module, "atomic_write", side_effect=full), self.assertRaises(OSError):
            layout_module.apply(self.root)
        self.assertTrue((self.root / "ruaccent").is_dir(), "ничего не перенесено")
        self.assertFalse((self.root / "tts").exists())

    def test_journal_is_written_before_each_rename(self):
        real = layout_module.os.rename
        seen = []

        def spy(src, dst):
            seen.append((Path(dst).relative_to(self.root).as_posix(), layout_module.journal(self.root)))
            real(src, dst)

        with mock.patch.object(layout_module.os, "rename", spy):
            layout_module.apply(self.root)
        for target, recorded in seen:
            self.assertIn(target, [b for _, b in recorded], "шаг в журнале до переименования")

    def test_klein_encoder_moves_only_together_with_flux2cli(self):
        (self.root / "photo" / "models").mkdir(parents=True)
        plan = layout_module.plan(self.root)
        self.assertNotIn("flux2-swift-mlx", [a for a, _ in plan.moves])
        self.assertEqual({c["from"] for c in plan.conflicts}, {"models", "flux2-swift-mlx"})


class VideoReadyTest(unittest.TestCase):
    def test_gemma_in_hf_cache_counts_for_ltx23(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            hf = Path(tmp) / "hf"
            config = mock.Mock(env={"HF_HOME": str(hf)})
            self.assertFalse(catalog._gemma_cached(config))
            (hf / "hub" / "models--mlx-community--gemma-3-12b-it-4bit" / "snapshots").mkdir(parents=True)
            self.assertTrue(catalog._gemma_cached(config))

    def test_partial_ltx_download_is_not_ready(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            folder = Path(tmp)
            files = catalog.VIDEO_FILES["ltx-2.5-q4"]
            for name in files[:-1]:
                (folder / name).write_bytes(b"x")
            self.assertFalse(catalog._video_weights("ltx-2.5-q4", folder))
            (folder / files[-1]).write_bytes(b"x")
            self.assertTrue(catalog._video_weights("ltx-2.5-q4", folder))

    def test_video_files_match_setup_script(self):
        script = (Path(__file__).resolve().parents[1] / "tools" / "setup-model.sh").read_text(encoding="utf-8")
        for model_id, files in catalog.VIDEO_FILES.items():
            block = re.search(rf"^\s+{re.escape(model_id)}\)\n(.*?);;", script, re.M | re.S).group(1)
            listed = re.search(r'files="([^"]*)"', block).group(1).split()
            self.assertEqual(listed, files, model_id)


class LocalMkTest(unittest.TestCase):
    def test_restart_keeps_values_set_outside_local_mk(self):
        from aiplatform import server as server_module

        at_start = {"AIP_DATA_DIR": "/ssd/data", "AIP_X": "old"}
        with mock.patch.dict(server_module.LOCAL_MK_AT_START, at_start, clear=True):
            env = {"AIP_DATA_DIR": "data-demo-prefix", "AIP_X": "old"}
            server_module.merge_local_mk(env, {"AIP_DATA_DIR": "/ssd/data", "AIP_X": "new", "AIP_NEW": "n"})
            self.assertEqual(env, {"AIP_DATA_DIR": "data-demo-prefix", "AIP_X": "new", "AIP_NEW": "n"})
            demo = {"AIP_BACKEND": "fake"}
            server_module.merge_local_mk(demo, {"AIP_DATA_DIR": "/ssd/data"})
            self.assertEqual(demo, {"AIP_BACKEND": "fake"}, "демо local.mk не читает")

    def test_root_helper_reads_and_follows_move(self):
        from aiplatform.models import root as root_helper

        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            out = []
            with (
                mock.patch.dict(root_helper.os.environ, {"AIP_DATA_DIR": tmp}),
                mock.patch("builtins.print", lambda *a, **k: out.append(a[0])),
            ):
                self.assertEqual(root_helper.main(["set", "/new"]), 0)
                self.assertFalse((Path(tmp) / "settings.json").exists(), "выбора не было — не заводим")
                (Path(tmp) / "settings.json").write_text(json.dumps({"models_dir": "/old"}))
                root_helper.main(["set", "/new/"])
                root_helper.main(["get"])
            self.assertEqual(out, ["/new"])  # fmt: skip

    def test_make_references_are_expanded(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            mk = Path(tmp) / "local.mk"
            mk.write_text("AIP_A=/x\nAIP_B=$(AIP_A)/y ${HOME}/z $(NOPE_UNSET_VAR)end\n")
            with mock.patch.dict(config_module.os.environ, {"HOME": "/home/me"}):
                values = config_module.read_local_mk(mk)
            self.assertEqual(values["AIP_B"], "/x/y /home/me/z end")

    def test_secret_file_is_private_from_creation(self):
        from aiplatform.core import fsutil

        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            target = Path(tmp) / "secret"
            seen = []
            real = fsutil.os.replace

            def spy(src, dst):
                seen.append(Path(src).stat().st_mode & 0o777)
                real(src, dst)

            with mock.patch.object(fsutil.os, "replace", spy):
                fsutil.atomic_write(target, "K=v\n", mode=0o600)
            self.assertEqual(seen, [0o600])
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)


class RootFromSettingsTest(unittest.TestCase):
    def test_settings_beat_env_and_reach_narrator(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            data = Path(tmp)
            (data / "settings.json").write_text(json.dumps({"models_dir": "/Volumes/Other/models"}))
            env = isolated_config({"AIP_DATA_DIR": str(data), "AIP_MODELS_DIR": "/old"})
            config = config_module.load(env)
            self.assertEqual(config.models_source, "settings")
            self.assertEqual(config.models_dir, Path("/Volumes/Other/models"))
            self.assertEqual(config.env["NARRATOR_MODELS_DIR"], "/Volumes/Other/models")

    def test_env_used_without_settings_and_own_narrator_dir_kept(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            env = isolated_config({"AIP_DATA_DIR": tmp, "AIP_MODELS_DIR": "/a", "NARRATOR_MODELS_DIR": "/b"})
            config = config_module.load(env)
            self.assertEqual((config.models_source, str(config.models_dir)), ("env", "/a"))
            self.assertEqual(config.env["NARRATOR_MODELS_DIR"], "/b")

    def test_own_narrator_dir_survives_choice_in_tab(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            (Path(tmp) / "settings.json").write_text(json.dumps({"models_dir": "/Volumes/New/models"}))
            env = isolated_config({"AIP_DATA_DIR": tmp, "AIP_MODELS_DIR": "/a", "NARRATOR_MODELS_DIR": "/voices-here"})
            self.assertEqual(config_module.load(env).env["NARRATOR_MODELS_DIR"], "/voices-here")
            env = isolated_config({"AIP_DATA_DIR": tmp, "AIP_MODELS_DIR": "/a", "NARRATOR_MODELS_DIR": "/a"})
            self.assertEqual(config_module.load(env).env["NARRATOR_MODELS_DIR"], "/Volumes/New/models")

    def test_relative_or_garbage_setting_is_ignored(self):
        from aiplatform.core import settings

        self.assertEqual(settings.normalize({"models_dir": "relative/path"})["models_dir"], "")
        self.assertEqual(settings.normalize({"models_dir": 5})["models_dir"], "")
        self.assertEqual(settings.normalize({"models_dir": "/a/b/"})["models_dir"], "/a/b")

    def test_local_mk_values_are_read_as_make_sees_them(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            path = Path(tmp) / "local.mk"
            path.write_text(
                '# комментарий\nAIP_PHOTO_FLUX2_CMD="/p/Flux2CLI"\nAIP_MODELS_DIR=/a\nAIP_MODELS_DIR = /b\nOTHER=1\n'
            )
            values = config_module.read_local_mk(path)
            self.assertEqual(values, {"AIP_PHOTO_FLUX2_CMD": '"/p/Flux2CLI"', "AIP_MODELS_DIR": "/b"})


class SizeTest(unittest.TestCase):
    def test_narrator_set_counted_once(self):
        items = [
            catalog.Item("tts-espeech", "tts", "", "missing", installer=catalog.NARRATOR, size_gb=2.6),
            catalog.Item("tts-silero", "tts", "", "missing", installer=catalog.NARRATOR, size_gb=0.1),
            catalog.Item("z-image-turbo", "photo", "", "missing", installer=catalog.SETUP, size_gb=10),
        ]
        self.assertEqual(catalog.size_of(items), 10 + catalog.NARRATOR_SET_GB)


class ModelsApiTest(PlatformCase):
    process_env = {"FAKE_SETUP_DELAY": "0", "FAKE_NARRATOR_DELAY": "0"}

    def models_root(self) -> Path:
        return Path(self.config.data_dir) / "fake-models"

    def item(self, state: dict, item_id: str) -> dict:
        return next(i for s in state["sections"] for i in s["items"] if i["id"] == item_id)

    def test_missing_folder_reports_nothing_to_scan(self):
        status, state = self.json("GET", "/api/models/state")
        self.assertEqual(status, 200)
        self.assertFalse(state["exists"])
        self.assertEqual(state["sections"], [])
        self.assertTrue(state["restart_supported"] is False)

    def test_empty_folder_offers_download_and_install_fills_it(self):
        self.models_root().mkdir()
        _, state = self.json("GET", "/api/models/state")
        self.assertTrue(state["exists"])
        self.assertEqual(self.item(state, "z-image-turbo")["status"], "missing")
        self.assertTrue(state["missing_gb"] > state["recommended_gb"] > 0)

        status, body = self.json("POST", "/api/models/install", {"ids": ["z-image-turbo", "whisper-large-v3-turbo"]})
        self.assertEqual(status, 202, body)
        task = body["tasks"][0]
        self.wait_job(f"/api/models/tasks/{task['id']}", statuses=("done", "failed"))
        _, state = self.json("GET", "/api/models/state")
        self.assertEqual(self.item(state, "z-image-turbo")["status"], "ready")
        self.assertEqual(self.item(state, "whisper-large-v3-turbo")["status"], "ready")
        marker = self.models_root() / "photo" / "z-image-turbo-mflux-q8" / photo_models.MARKER
        self.assertTrue(marker.is_file(), "новая модель ложится в свой раздел")

    def test_gated_models_need_token(self):
        self.models_root().mkdir()
        status, body = self.json("POST", "/api/models/install", {"ids": ["ltx-2.5-q4"]})
        self.assertEqual(status, 409)
        self.assertEqual(body["skipped"], ["LTX-2.5 Q4"])

    def test_not_enough_space_is_refused_with_numbers(self):
        self.models_root().mkdir()
        with mock.patch("aiplatform.models.service.shutil.disk_usage", return_value=Usage(10**12, 0, 10**9)):
            status, body = self.json("POST", "/api/models/install", {"ids": ["z-image-turbo"]})
        self.assertEqual(status, 409)
        self.assertIn("Не хватает места", body["error"])
        self.assertEqual(body["free_gb"], 1.0)

    def test_unknown_or_lora_ids_are_rejected(self):
        self.models_root().mkdir()
        status, _ = self.json("POST", "/api/models/install", {"ids": ["no-such"]})
        self.assertEqual(status, 400)

    def test_token_is_stored_but_never_returned(self):
        token = "hf_" + "a" * 30
        status, body = self.json("POST", "/api/models/token", {"token": token})
        self.assertEqual((status, body), (200, {"token_set": True}))
        _, raw = self.call("GET", "/api/models/state")[0::2]
        self.assertNotIn(token.encode(), raw)
        stored = Path(self.config.data_dir) / "demo-secrets"
        self.assertEqual(stored.read_text(), f"HF_TOKEN={token}\n")
        self.assertEqual(stored.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.json("POST", "/api/models/token/delete")[1], {"token_set": False})
        self.assertEqual(self.json("POST", "/api/models/token", {"token": "nope"})[0], 400)

    def test_check_any_folder_and_save_it(self):
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as other:
            (Path(other) / "ruaccent").mkdir()
            (Path(other) / "01_photo").mkdir()
            status, report = self.json("POST", "/api/models/check", {"path": other})
            self.assertEqual(status, 200)
            self.assertEqual(report["layout"]["moves"], [{"from": "ruaccent", "to": "tts/ruaccent"}])
            self.assertEqual([e["name"] for e in report["layout"]["extras"]], ["01_photo"])

            self.assertEqual(self.json("POST", "/api/models/root", {"path": "relative"})[0], 400)
            self.assertEqual(self.json("POST", "/api/models/root", {"path": other + "/нет"})[0], 400)
            status, state = self.json("POST", "/api/models/root", {"path": other})
            self.assertEqual(status, 200)
            self.assertEqual(state["saved"], other)
            self.assertIn("перезапуска", state["restart_needed"])
            self.assertEqual(self.json("POST", "/api/models/restart")[0], 409, "в тестах перезапуска нет")

    def test_layout_apply_and_undo_over_api(self):
        root = self.models_root()
        (root / "z-image-turbo-mflux-q8").mkdir(parents=True)
        (root / "z-image-turbo-mflux-q8" / photo_models.MARKER).touch()
        _, state = self.json("GET", "/api/models/state")
        self.assertEqual(self.item(state, "z-image-turbo")["status"], "ready", "старая раскладка видна")
        status, body = self.json("POST", "/api/models/layout/apply")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["moved"], [{"from": "z-image-turbo-mflux-q8", "to": "photo/z-image-turbo-mflux-q8"}])
        self.assertEqual(self.item(body["state"], "z-image-turbo")["status"], "ready", "и после переноса")
        self.assertTrue(body["state"]["layout"]["journal"])
        status, body = self.json("POST", "/api/models/layout/undo")
        self.assertEqual(status, 200)
        self.assertTrue((root / "z-image-turbo-mflux-q8").is_dir())

    def test_restart_and_move_wait_for_work_in_other_tabs(self):
        self.models_root().mkdir()
        module = self.app.modules["models"]
        module.ctx.restart = lambda: None
        self.addCleanup(setattr, module.ctx, "restart", None)
        work = [{"tab": "Фото", "title": "закат", "status": "running"}]
        with mock.patch.object(module.ctx, "activity", lambda: work):
            status, body = self.json("POST", "/api/models/restart")
            self.assertEqual(status, 409, body)
            self.assertIn("Фото: закат", body["error"])
            status, _ = self.json("POST", "/api/models/layout/apply")
            self.assertEqual(status, 409)

    def test_check_of_other_folder_does_not_walk_its_unknown_folders(self):
        other = Path(self.config.data_dir) / "other"
        (other / "big").mkdir(parents=True)
        with mock.patch.object(layout_module, "_size", side_effect=AssertionError("обход папки")):
            status, report = self.json("POST", "/api/models/check", {"path": str(other)})
        self.assertEqual(status, 200, report)
        self.assertEqual(report["layout"]["extras"], [{"name": "big", "gb": None}])

    def test_found_lora_is_listed_not_downloadable(self):
        lora = self.models_root() / "photo" / "loras" / "go-gopher-krea2.safetensors"
        lora.parent.mkdir(parents=True)
        lora.write_bytes(b"x")
        _, state = self.json("GET", "/api/models/state")
        item = self.item(state, "lora-go-gopher")
        self.assertEqual((item["status"], item["installable"]), ("ready", False))

    def test_voice_set_installs_through_narrator(self):
        self.models_root().mkdir()
        status, body = self.json("POST", "/api/models/install", {"ids": ["tts-espeech"]})
        self.assertEqual(status, 202, body)
        self.assertEqual(body["tasks"][0]["title"], "Скачать основную озвучку (≈ 3,8 ГБ)")
        self.wait_job(f"/api/models/tasks/{body['tasks'][0]['id']}", statuses=("done", "failed"))


if __name__ == "__main__":
    unittest.main()
