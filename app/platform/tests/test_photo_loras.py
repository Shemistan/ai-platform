"""LoRA персонажей: выбор в запросе, «сам по промпту», флаг --lora и слово-триггер."""

import tempfile
import unittest
from pathlib import Path

from aiplatform.photo import loras, mflux, models, params

AVAILABLE = models.resolve(models_dir=Path("/models"), fake=True)
BY_ID = {m.id: m for m in AVAILABLE}
OUT = Path("/jobs/x/output.png")


def installed(models_dir=Path("/models")):
    return loras.resolve(models_dir=models_dir, fake=True)


def spec_for(found=None, **payload):
    return params.build_spec({"prompt": "the Go gopher runs", "seed": 1, **payload}, AVAILABLE, {}.get, found)


class ResolveTest(unittest.TestCase):
    def test_installed_only_when_file_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (gopher,) = [x for x in loras.resolve(models_dir=root, fake=False) if x.id == "go-gopher"]
            self.assertFalse(gopher.installed)
            self.assertEqual(gopher.path, root / "photo" / "loras" / "go-gopher-krea2.safetensors")
            gopher.path.parent.mkdir(parents=True)
            gopher.path.write_bytes(b"x")
            (gopher,) = [x for x in loras.resolve(models_dir=root, fake=False) if x.id == "go-gopher"]
            self.assertTrue(gopher.installed)
            self.assertEqual(gopher.public()["models"], ["krea-2"])

    def test_match_by_keyword_and_model(self):
        found = installed()
        self.assertEqual(loras.match(found, "krea-2", "A GOPHER on a pier").id, "go-gopher")
        self.assertEqual(loras.match(found, "krea-2", "Гофер в снегу").id, "go-gopher")
        self.assertIsNone(loras.match(found, "krea-2", "a red fox"))
        self.assertIsNone(loras.match(found, "z-image-turbo", "a gopher"))


class SpecTest(unittest.TestCase):
    def test_none_by_default(self):
        self.assertIsNone(spec_for(installed(), model="krea-2").lora)
        self.assertIsNone(spec_for(installed(), model="krea-2", lora="").lora)

    def test_auto_picks_by_prompt_and_skips_other_models(self):
        self.assertEqual(spec_for(installed(), model="krea-2", lora="auto").lora, "go-gopher")
        self.assertIsNone(spec_for(installed(), model="z-image-turbo", lora="auto").lora)
        self.assertIsNone(spec_for(installed(), model="krea-2", lora="auto", prompt="a fox").lora)
        # LoRA не обучена — «сам» молча без неё: студия не должна падать.
        with tempfile.TemporaryDirectory() as tmp:
            missing = loras.resolve(models_dir=Path(tmp), fake=False)
            self.assertIsNone(spec_for(missing, model="krea-2", lora="auto").lora)

    def test_explicit_lora_is_checked(self):
        self.assertEqual(spec_for(installed(), model="krea-2", lora="go-gopher").lora, "go-gopher")
        with self.assertRaisesRegex(params.ValidationError, "Неизвестная LoRA"):
            spec_for(installed(), model="krea-2", lora="cat")
        with self.assertRaisesRegex(params.ValidationError, "не для"):
            spec_for(installed(), model="z-image-turbo", lora="go-gopher")
        with tempfile.TemporaryDirectory() as tmp:
            missing = loras.resolve(models_dir=Path(tmp), fake=False)
            with self.assertRaisesRegex(params.ValidationError, "make lora L=go-gopher"):
                spec_for(missing, model="krea-2", lora="go-gopher")


class ArgvTest(unittest.TestCase):
    def test_lora_flag_and_trigger(self):
        found = installed()
        spec = spec_for(found, model="krea-2", lora="go-gopher")
        model = BY_ID["krea-2"]
        lora = next(x for x in found if x.id == spec.lora)
        argv = mflux.build_argv(("k",), model.model, spec, OUT, weights=model.path, lora=lora)
        self.assertIn("--prompt=g0pher, the Go gopher runs", argv)
        at = argv.index("--lora")
        self.assertEqual(argv[at : at + 3], ["--lora", "/models/photo/loras/go-gopher-krea2.safetensors", "1"])

    def test_no_lora_no_flag(self):
        spec = spec_for(installed(), model="krea-2")
        model = BY_ID["krea-2"]
        argv = mflux.build_argv(("k",), model.model, spec, OUT, weights=model.path)
        self.assertNotIn("--lora", argv)
        self.assertIn("--prompt=the Go gopher runs", argv)

    def test_trigger_not_doubled(self):
        lora = loras.CATALOG[0]
        self.assertEqual(loras.prompt_with_trigger("g0pher jumps", lora), "g0pher jumps")


if __name__ == "__main__":
    unittest.main()
