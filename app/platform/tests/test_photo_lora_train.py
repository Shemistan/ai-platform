"""make lora: набор из картинок и подписей git, конфиг mflux-train, распаковка последнего чекпоинта."""

import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from aiplatform.photo import lora_train, loras

GOPHER = next(x for x in loras.CATALOG if x.id == "go-gopher")


def fake_captions(n=12):
    out = {f"{i:02d}.png": f"g0pher, pose {i}" for i in range(1, n + 1)}
    out["preview"] = "g0pher waves"
    return out


class CaptionsFileTest(unittest.TestCase):
    def test_gopher_captions_have_trigger_and_enough_images(self):
        texts = lora_train.captions("go-gopher")
        images = {k: v for k, v in texts.items() if k != "preview"}
        self.assertGreaterEqual(len(images), 20)
        for name, text in texts.items():
            self.assertIn(GOPHER.trigger, text, name)


class DatasetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.src, self.dataset = self.tmp / "src", self.tmp / "ds"
        self.src.mkdir()
        for i in range(1, 13):
            (self.src / f"{i:02d}.png").write_bytes(b"png")

    def test_copies_images_and_writes_captions(self):
        with mock.patch.object(lora_train, "captions", return_value=fake_captions()):
            self.assertEqual(lora_train.prepare_dataset(GOPHER, self.dataset, self.src), 12)
        self.assertEqual((self.dataset / "03.txt").read_text(), "g0pher, pose 3\n")
        self.assertTrue((self.dataset / "03.png").is_file())
        self.assertEqual((self.dataset / "preview.txt").read_text(), "g0pher waves\n")

    def test_errors(self):
        with (
            mock.patch.object(lora_train, "captions", return_value=fake_captions()),
            self.assertRaisesRegex(lora_train.TrainError, "FROM="),
        ):
            lora_train.prepare_dataset(GOPHER, self.dataset, None)
        (self.src / "05.png").unlink()
        with (
            mock.patch.object(lora_train, "captions", return_value=fake_captions()),
            self.assertRaisesRegex(lora_train.TrainError, "05.png"),
        ):
            lora_train.prepare_dataset(GOPHER, self.dataset, self.src)
        with (
            mock.patch.object(lora_train, "captions", return_value={"01.png": "no trigger"}),
            self.assertRaisesRegex(lora_train.TrainError, "триггер"),
        ):
            lora_train.prepare_dataset(GOPHER, self.dataset, self.src)
        with (
            mock.patch.object(lora_train, "captions", return_value=fake_captions(3)),
            self.assertRaisesRegex(lora_train.TrainError, "хотя бы 10"),
        ):
            lora_train.prepare_dataset(GOPHER, self.dataset, self.src)


class ConfigTest(unittest.TestCase):
    def test_krea2_recipe(self):
        cfg = lora_train.train_config(GOPHER, weights=Path("/w"), dataset=Path("/d"), run_dir=Path("/r"), pairs=24)
        self.assertEqual((cfg["model"], cfg["model_path"], cfg["data"]), ("krea-2", "/w", "/d"))
        self.assertIsNone(cfg["quantize"])
        self.assertEqual(cfg["checkpoint"]["output_path"], "/r/out")
        targets = cfg["lora_layers"]["targets"]
        self.assertIn("blocks.{block}.attn.wq", [t["module_path"] for t in targets])
        self.assertTrue(all(t["blocks"] == {"start": 0, "end": 28} for t in targets))
        self.assertEqual((cfg["training_loop"]["num_epochs"], cfg["checkpoint"]["save_frequency"]), (33, 198))

    def test_schedule_ends_on_checkpoint(self):
        for pairs in (10, 13, 24, 25, 31):
            epochs, every = lora_train.schedule(pairs)
            self.assertEqual(epochs * pairs % every, 0, pairs)
            self.assertLessEqual(abs(epochs * pairs - lora_train.TARGET_STEPS), pairs)

    def test_launcher_patches_gelu_before_mflux(self):
        src = lora_train.TRAIN_LAUNCHER
        self.assertLess(src.index("nn.gelu_approx ="), src.index("from mflux"))
        compile(src, "launcher", "exec")


class AdapterTest(unittest.TestCase):
    def test_latest_checkpoint_is_unpacked(self):
        tmp = Path(tempfile.mkdtemp())
        ckpt = tmp / "run" / "out_20261225_222957" / "checkpoints"
        ckpt.mkdir(parents=True)
        for step, payload in ((200, b"old"), (1200, b"new")):
            with zipfile.ZipFile(ckpt / f"{step:07d}_checkpoint.zip", "w") as z:
                z.writestr(f"{step:07d}_adapter.safetensors", payload)
                z.writestr(f"{step:07d}_optimizer.safetensors", b"x")
        target = lora_train.latest_adapter(tmp / "run", tmp / "loras" / "g.safetensors")
        self.assertEqual(target.read_bytes(), b"new")
        with self.assertRaisesRegex(lora_train.TrainError, "нет чекпоинтов"):
            lora_train.latest_adapter(tmp / "empty", tmp / "x.safetensors")


if __name__ == "__main__":
    unittest.main()
