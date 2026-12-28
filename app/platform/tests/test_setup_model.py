"""tools/setup-model.sh: ставит модели фото и видео без соседних репозиториев."""

import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from aiplatform.avatar import models as avatar_models
from aiplatform.montage import asr
from aiplatform.photo import models as photo_models
from aiplatform.updates import checks
from aiplatform.video import models as video_models

SERVICE_DIR = Path(__file__).resolve().parent.parent
SCRIPT = SERVICE_DIR / "tools" / "setup-model.sh"
README = SERVICE_DIR / "README.md"


def pinned(name: str) -> str:
    """Версия пайплайна, закреплённая в setup-model.sh (MFLUX_VERSION=…)."""
    found = re.search(rf"^{name}=(\S+)$", SCRIPT.read_text(), re.M)
    assert found, name
    return found.group(1)


MFLUX = f"mflux-{pinned('MFLUX_VERSION')}"
FLUX2 = f"flux2cli-{pinned('FLUX2_VERSION')}"


def run(*args: str, cwd: Path = SERVICE_DIR, env: dict | None = None) -> subprocess.CompletedProcess:
    full = {**os.environ, "PYTHON": sys.executable, "PYTHONPATH": str(SERVICE_DIR), **(env or {})}
    return subprocess.run(
        ["sh", str(cwd / "tools" / "setup-model.sh"), *args],
        capture_output=True,
        text=True,
        timeout=60,
        env=full,
    )


class CatalogTest(unittest.TestCase):
    def test_lists_every_catalog_model(self):
        proc = run("--list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        listed = proc.stdout.replace(";", " ").split()
        for model in (*photo_models.CATALOG, *video_models.CATALOG, *avatar_models.CATALOG):
            with self.subTest(model=model.id):
                self.assertIn(model.id, listed)

    def test_unknown_model_fails(self):
        proc = run("no-such-model")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("неизвестная модель «no-such-model»", proc.stderr)
        self.assertIn("z-image-turbo", proc.stderr)

    def test_readme_gives_size_of_every_model(self):
        text = README.read_text(encoding="utf-8")
        section = text[text.index("### Установка моделей") :]
        section = section[: section.index("\n### ", 1)]
        for model in (*photo_models.CATALOG, *video_models.CATALOG, *avatar_models.CATALOG):
            row = next((line for line in section.splitlines() if f"`{model.id}`" in line), "")
            with self.subTest(model=model.id):
                self.assertIn("ГБ", row, f"нет строки с размером весов для {model.id}")

    def test_hints_point_to_script_in_this_repo(self):
        from aiplatform.photo import jobs as photo_jobs
        from aiplatform.video import jobs as video_jobs

        for hint in (photo_jobs.INSTALL_HINT, video_jobs.INSTALL_HINT, checks.PHOTOGEN_SETUP, checks.VIDEOGEN_SETUP):
            with self.subTest(hint=hint):
                self.assertNotIn("_generator", hint)
        self.assertTrue((SERVICE_DIR.parent.parent / checks.PHOTOGEN_SETUP).is_file())
        self.assertTrue((SERVICE_DIR.parent.parent / checks.VIDEOGEN_SETUP).is_file())

    def test_script_keeps_versions_the_updates_tab_talks_about(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for name in ("MFLUX_VERSION=", "FLUX2_VERSION=", "LTX_VERSION=", "WAN_REVISION=", "SADTALKER_REVISION="):
            self.assertIn(name, text)

    def test_hyperframes_is_the_unscoped_npm_package(self):
        """CLI в npm — `hyperframes`; `@hyperframes/cli` не существует (DX-019)."""
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("HYPERFRAMES_PKG=hyperframes\n", text)
        self.assertNotIn("@hyperframes/cli", text)
        self.assertIn("node_modules/$HYPERFRAMES_PKG/bin/hyperframes.mjs", text)


@unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64", "только Mac на Apple Silicon")
@unittest.skipUnless(shutil.which("uv"), "нет uv")
class SettingsTest(unittest.TestCase):
    """Уже поставленная модель не качается, а local.mk дописывается, не теряя своих строк."""

    def test_installed_model_updates_local_mk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            shutil.copy(SCRIPT, root / "tools" / SCRIPT.name)
            models_dir = root / "models"
            model = next(m for m in photo_models.CATALOG if m.id == "z-image-turbo")
            (models_dir / model.weights).mkdir(parents=True)
            (models_dir / model.weights / photo_models.MARKER).touch()
            photo_home = root / "photogen"
            mflux_bin = photo_home / MFLUX / "bin"
            mflux_bin.mkdir(parents=True)
            (mflux_bin / "mflux-generate-qwen").write_text("#!/bin/sh\n")
            (mflux_bin / "mflux-generate-qwen").chmod(0o755)
            (root / "local.mk").write_text("AIP_LLM_CMD=claude -p\nAIP_MODELS_DIR=/старый/путь\n")

            proc = run(
                "z-image-turbo",
                cwd=root,
                env={
                    "AIP_MODELS_DIR": str(models_dir),
                    "PHOTOGEN_HOME": str(photo_home),
                    "VIDEOGEN_HOME": str(root / "videogen"),
                },
            )

            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("z-image-turbo уже установлена", proc.stdout)
            lines = (root / "local.mk").read_text().splitlines()
            self.assertIn("AIP_LLM_CMD=claude -p", lines)
            self.assertIn(f"AIP_MODELS_DIR={models_dir}", lines)
            self.assertNotIn("AIP_MODELS_DIR=/старый/путь", lines)
            self.assertIn(f"AIP_PHOTO_MFLUX_BIN={mflux_bin}", lines)
            self.assertFalse(any(line.startswith("AIP_VIDEO_") for line in lines))


def fake_tree(root: Path) -> None:
    """Каталог сервиса для прогона копии скрипта: tools/setup-model.sh."""
    (root / "tools").mkdir()
    shutil.copy(SCRIPT, root / "tools" / SCRIPT.name)


@unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64", "только Mac на Apple Silicon")
class MfluxEnvTest(unittest.TestCase):
    """Веса пережили смену машины, а окружения mflux нет или оно не запускается — ставится заново (на фейках)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fake_tree(self.root)
        models_dir = self.root / "models"
        model = next(m for m in photo_models.CATALOG if m.id == "z-image-turbo")
        (models_dir / model.weights).mkdir(parents=True)
        (models_dir / model.weights / photo_models.MARKER).touch()
        self.mflux_bin = self.root / "photogen" / MFLUX / "bin"
        self.calls = self.root / "uv-calls"
        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        # uv запоминает аргументы, а на pip install кладёт в окружение рабочую команду mflux.
        (fake_bin / "uv").write_text(
            f'#!/bin/sh\necho "$*" >> "{self.calls}"\n'
            f'[ "$1" = pip ] || exit 0\nmkdir -p "{self.mflux_bin}"\n'
            f'printf "#!/bin/sh\\n" > "{self.mflux_bin}/mflux-generate-qwen"\n'
            f'chmod +x "{self.mflux_bin}/mflux-generate-qwen"\n'
        )
        (fake_bin / "uv").chmod(0o755)
        self.env = {
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "AIP_MODELS_DIR": str(models_dir),
            "PHOTOGEN_HOME": str(self.root / "photogen"),
            "VIDEOGEN_HOME": str(self.root / "videogen"),
        }

    def install(self) -> subprocess.CompletedProcess:
        proc = run("z-image-turbo", cwd=self.root, env=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("z-image-turbo уже установлена", proc.stdout)
        return proc

    def test_installs_env_for_existing_weights_once(self):
        self.install()

        calls = self.calls.read_text().splitlines()
        self.assertIn(f"mflux=={pinned('MFLUX_VERSION')}", calls[-1])
        self.assertIn(f"AIP_PHOTO_MFLUX_BIN={self.mflux_bin}", (self.root / "local.mk").read_text())

        self.install()
        self.assertEqual(self.calls.read_text().splitlines(), calls, "второй прогон ничего не ставит")

    def test_broken_env_is_reinstalled(self):
        self.mflux_bin.mkdir(parents=True)
        (self.mflux_bin / "mflux-generate-qwen").write_text("#!/bin/sh\nexit 1\n")
        (self.mflux_bin / "mflux-generate-qwen").chmod(0o755)

        self.install()

        self.assertIn(f"mflux=={pinned('MFLUX_VERSION')}", self.calls.read_text())

    def test_env_that_still_fails_stops_the_install(self):
        uv = self.root / "bin" / "uv"
        uv.write_text(uv.read_text().replace('printf "#!/bin/sh\\n"', 'printf "#!/bin/sh\\nexit 1\\n"'))

        proc = run("z-image-turbo", cwd=self.root, env=self.env)

        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("mflux не запускается", proc.stderr)
        self.assertFalse((self.root / "local.mk").exists())


class MoveToTest(unittest.TestCase):
    """--move-to переносит веса целиком и правит AIP_MODELS_DIR в local.mk (без сети и uv)."""

    def test_moves_weights_and_updates_local_mk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_tree(root)
            old, new = root / "old", root / "new disk"
            (old / "z-image-turbo-mflux-q8").mkdir(parents=True)
            (old / "z-image-turbo-mflux-q8" / "w.safetensors").write_text("веса")
            (old / ".photogen-cache" / "hf").mkdir(parents=True)
            (root / "local.mk").write_text(f"AIP_LLM_CMD=claude -p\nAIP_MODELS_DIR={old}\n")

            proc = run("--move-to", str(new), cwd=root, env={"AIP_MODELS_DIR": ""})  # каталог — из local.mk

            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual((new / "z-image-turbo-mflux-q8" / "w.safetensors").read_text(), "веса")
            self.assertTrue((new / ".photogen-cache" / "hf").is_dir())
            self.assertFalse(old.exists())
            lines = (root / "local.mk").read_text().splitlines()
            self.assertIn("AIP_LLM_CMD=claude -p", lines)
            self.assertIn(f"AIP_MODELS_DIR={new}", lines)
            self.assertNotIn(f"AIP_MODELS_DIR={old}", lines)

    def test_clash_moves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_tree(root)
            old, new = root / "old", root / "new"
            (old / "krea").mkdir(parents=True)
            (old / "zimage").mkdir()
            (new / "krea").mkdir(parents=True)

            proc = run("--move-to", str(new), cwd=root, env={"AIP_MODELS_DIR": str(old)})

            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("уже есть: krea", proc.stderr)
            self.assertTrue((old / "zimage").is_dir())
            self.assertFalse((root / "local.mk").exists())

    def test_makefile_target_needs_destination(self):
        proc = subprocess.run(["make", "-s", "-C", str(SERVICE_DIR), "move-models", f"PYTHON={sys.executable}"],
                              capture_output=True, text=True, timeout=60)  # fmt: skip
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("make move-models TO=", proc.stderr)


class EncoderCatalogTest(unittest.TestCase):
    def test_klein_encoder_matches_flux2_text_quant(self):
        klein = next(m for m in photo_models.CATALOG if m.id == "flux2-klein-9b")
        self.assertEqual(photo_models.text_encoder(klein), f"lmstudio-community/Qwen3-8B-MLX-{klein.text_quant}")
        mflux = next(m for m in photo_models.CATALOG if m.backend == photo_models.MFLUX)
        self.assertEqual(photo_models.text_encoder(mflux), "")
        for model in photo_models.CATALOG:
            with self.subTest(model=model.id):
                self.assertEqual(len(photo_models.setup_line(model).split()), 7)


@unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64", "только Mac на Apple Silicon")
@unittest.skipUnless(shutil.which("uv"), "нет uv")
class Flux2ExtrasTest(unittest.TestCase):
    """У поставленной FLUX.2 Klein проверяются шейдеры MLX и докачивается текстовый энкодер (на фейках)."""

    def test_metallib_and_encoder_for_installed_klein(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_tree(root)
            models_dir = root / "models"
            flux_dir = models_dir / photo_models.FLUX2_DIR
            flux_dir.mkdir(parents=True)
            (flux_dir / f"{photo_models.MARKER}-klein-9b").touch()
            photo_home = root / "photogen"
            flux_bin = photo_home / FLUX2 / "Flux2CLI"
            flux_bin.parent.mkdir(parents=True)
            exports = root / "export-calls"
            # Первый экспорт падает, как настоящий на GPU Timeout, — скрипт обязан повторить.
            flux_bin.write_text(f'#!/bin/sh\necho "$*" >> "{exports}"\n[ "$(wc -l < "{exports}")" -gt 1 ]\n')
            flux_bin.chmod(0o755)
            # mflux «стоит»: его hf пишет, с чем его позвали, и кладёт веса как настоящий.
            mflux_bin = photo_home / MFLUX / "bin"
            mflux_bin.mkdir(parents=True)
            (mflux_bin / "mflux-generate-qwen").write_text("#!/bin/sh\n")
            (mflux_bin / "mflux-generate-qwen").chmod(0o755)
            calls = root / "hf-calls"
            (mflux_bin / "hf").write_text(
                f'#!/bin/sh\necho "$HF_HOME $*" >> "{calls}"\nmkdir -p "$4" && touch "$4/model.safetensors"\n'
            )
            (mflux_bin / "hf").chmod(0o755)
            env = {
                "AIP_MODELS_DIR": str(models_dir),
                "PHOTOGEN_HOME": str(photo_home),
                "VIDEOGEN_HOME": str(root / "videogen"),
            }

            # Без шейдеров в бандле установка останавливается с понятной причиной.
            proc = run("flux2-klein-9b", cwd=root, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("mlx-swift_Cmlx.bundle", proc.stderr + proc.stdout)

            metallib = flux_bin.parent / "mlx-swift_Cmlx.bundle" / "Contents" / "Resources" / "default.metallib"
            metallib.parent.mkdir(parents=True)
            metallib.write_bytes(b"metal")
            proc = run("flux2-klein-9b", cwd=root, env=env)

            self.assertEqual(proc.returncode, 0, proc.stderr)
            # Кэша нет нигде — он в разделе photo/; энкодер — рядом с Flux2CLI на старом месте (PRD-036).
            hf_home = models_dir / "photo" / photo_models.CACHE_DIR / "hf"
            repo = "lmstudio-community/Qwen3-8B-MLX-4bit"
            expected = [str(hf_home), "download", repo, "--local-dir", str(models_dir / "models" / repo)]
            self.assertEqual(calls.read_text().split(), expected)
            self.assertIn(f'AIP_PHOTO_FLUX2_CMD="{flux_bin}"', (root / "local.mk").read_text())
            export = f"export-quantized --flux-model klein-9b --transformer-quant qint8 --models-dir {flux_dir}"
            self.assertEqual(exports.read_text().splitlines(), [export, export])

            # Второй прогон: всё на месте — ни копирования, ни скачивания.
            proc = run("flux2-klein-9b", cwd=root, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(len(calls.read_text().splitlines()), 1)


class WhisperProcessorTest(unittest.TestCase):
    """К уже скачанным весам Whisper докачивается WhisperProcessor из openai (BE-015, на фейках)."""

    def test_processor_is_fetched_into_weights_dir_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_tree(root)
            models_dir = root / "models"
            model = asr.get("whisper-large-v3-turbo")
            weights = models_dir / "asr" / model.weights.dirname
            weights.mkdir(parents=True)
            (weights / f".aip-{model.weights.revision}").touch()  # веса стоят с прошлой установки
            montage_home = root / "montage"
            env_bin = montage_home / "mlx-audio-0.5.8" / ".venv" / "bin"
            env_bin.mkdir(parents=True)
            calls = root / "hf-calls"
            # hf пишет, с чем его позвали, и кладёт названные файлы в --local-dir.
            (env_bin / "hf").write_text(
                f'#!/bin/sh\necho "$*" >> "{calls}"\nshift 2\nfiles=""\n'
                'while [ "$1" != "--revision" ]; do files="$files $1"; shift; done\n'
                'for f in $files; do touch "$4/$f"; done\n'
            )
            # python окружения: проверка процессора проходит, только если токенизатор на месте.
            (env_bin / "python").write_text('#!/bin/sh\n[ -f "$4/tokenizer.json" ]\n')
            for name in ("hf", "python"):
                (env_bin / name).chmod(0o755)
            env = {"AIP_MODELS_DIR": str(models_dir), "MONTAGE_HOME": str(montage_home)}

            proc = run("whisper-large-v3-turbo", cwd=root, env=env)

            self.assertEqual(proc.returncode, 0, proc.stderr)
            call = calls.read_text().split()
            self.assertEqual(call[:2], ["download", model.processor.repo])
            self.assertEqual(call[2:-4], list(model.processor.files))
            self.assertNotIn("config.json", call, "config.json оригинала затёр бы config.json весов MLX")
            self.assertEqual(call[-3:], [model.processor.revision, "--local-dir", str(weights)])
            self.assertTrue((weights / "tokenizer.json").is_file())

            proc = run("whisper-large-v3-turbo", cwd=root, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(len(calls.read_text().splitlines()), 1, "второй прогон ничего не качает")


@unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64", "только Mac на Apple Silicon")
@unittest.skipUnless(shutil.which("uv"), "нет uv")
class HyperframesTest(unittest.TestCase):
    """`hyperframes` ставится npm под Node 22+, local.mk получает полный путь к node и bin (DX-019, на фейках)."""

    def test_installs_unscoped_package_and_writes_local_mk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_tree(root)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            calls = root / "npm-calls"
            (fake_bin / "node").write_text(
                '#!/bin/sh\ncase "$1" in --version) echo v22.21.1;; -p) echo 22;; *) exit 0;; esac\n'
            )
            # npm запоминает аргументы и «ставит» пакет туда, куда просит --prefix.
            (fake_bin / "npm").write_text(
                f'#!/bin/sh\necho "$*" >> "{calls}"\nprefix=""\n'
                'while [ $# -gt 1 ]; do [ "$1" = --prefix ] && prefix="$2"; shift; done\n'
                'bin="$prefix/node_modules/hyperframes/bin"\nmkdir -p "$bin" && touch "$bin/hyperframes.mjs"\n'
            )
            for name in ("node", "npm"):
                (fake_bin / name).chmod(0o755)
            montage_home = root / "montage"
            env = {
                "PATH": f"{fake_bin}:{os.environ['PATH']}",
                "AIP_MODELS_DIR": str(root / "models"),
                "MONTAGE_HOME": str(montage_home),
            }

            proc = run("hyperframes", cwd=root, env=env)

            self.assertEqual(proc.returncode, 0, proc.stderr)
            call = calls.read_text().split()
            self.assertEqual(call[-1], "hyperframes@0.8.172")
            self.assertNotIn("--silent", call, "вывод npm нужен, чтобы видеть причину отказа")
            bin_path = montage_home / "hyperframes-0.8.172" / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
            expected = f'AIP_MONTAGE_HYPERFRAMES_CMD="{fake_bin / "node"}" "{bin_path}"'
            self.assertIn(expected, (root / "local.mk").read_text())

            proc = run("hyperframes", cwd=root, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(len(calls.read_text().splitlines()), 1, "второй прогон ничего не ставит")

    def test_old_node_is_refused_before_npm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_tree(root)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            (fake_bin / "node").write_text('#!/bin/sh\ncase "$1" in --version) echo v20.20.0;; -p) echo 20;; esac\n')
            (fake_bin / "node").chmod(0o755)
            env = {"PATH": f"{fake_bin}:{os.environ['PATH']}", "AIP_MODELS_DIR": str(root / "models"),
                   "MONTAGE_HOME": str(root / "montage")}  # fmt: skip

            proc = run("hyperframes", cwd=root, env=env)

            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("нужен Node 22+, сейчас v20.20.0", proc.stderr)


if __name__ == "__main__":
    unittest.main()
