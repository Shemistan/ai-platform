"""Теги подачи для Drama 3 (эмоции) и латиница в тексте озвучки."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from aiplatform.studio import prompts, steps
from aiplatform.studio.llm import StudioError

TEXT = "# Начнём с больших новостей\n\nВышла новая версия базы. Автор так и не признал дыру.\n\nНа этом всё."


class InsertTest(unittest.TestCase):
    def test_start_of_sentence_only(self):
        items = [
            {"start": "Автор так и не", "tag": "[Sarcastic]"},
            {"start": "новая версия базы", "tag": "amused"},  # середина фразы
            {"start": "Начнём с больших", "tag": "excited"},  # заголовок
            {"start": "Такой фразы тут нет", "tag": "sad"},
            {"start": "Вышла новая версия", "tag": "screaming"},  # не из списка
            "мусор",
        ]
        got = prompts.insert_cues(TEXT, items, 5)
        self.assertEqual(got, TEXT.replace("Автор так", "[sarcastic] Автор так"))
        self.assertEqual(prompts.insert_cues(TEXT, None, 5), TEXT)

    def test_limit(self):
        items = [{"start": "Вышла новая", "tag": "serious"}, {"start": "Автор так и", "tag": "amused"}]
        self.assertEqual(prompts.insert_cues(TEXT, items, 1).count("["), 1)

    def test_rules_by_engine(self):
        self.assertIn("«Постгрес»", prompts.narration("т", "н"))
        latin = prompts.narration("т", "н", latin=True)
        self.assertIn("PostgreSQL", latin)
        self.assertNotIn("«Постгрес»", latin)
        self.assertIn("код, запросы", latin)


class WithCuesTest(unittest.TestCase):
    def ctx(self, folder, engine, state=None):
        return SimpleNamespace(
            settings={"engine": engine},
            state=state or {},
            path=lambda name: Path(folder) / name,
            write=lambda name, text: (Path(folder) / name).write_text(text, encoding="utf-8"),
            log=lambda line: None,
            cancel=threading.Event(),
        )

    def test_drama_gets_cues_once_and_others_never(self):
        text = "Вышла новая версия базы. " * 60 + "Автор так и не признал дыру."
        answer = json.dumps({"cues": [{"start": "Автор так и не", "tag": "sarcastic"}]})
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(steps, "llm", return_value=answer) as llm:
            self.assertEqual(steps.with_cues(self.ctx(tmp, "higgs"), text), text)
            self.assertEqual(llm.call_count, 0)
            first = steps.with_cues(self.ctx(tmp, "drama3"), text)
            self.assertIn("[sarcastic] Автор", first)
            self.assertEqual(steps.with_cues(self.ctx(tmp, "drama3"), text), first)
            self.assertEqual(llm.call_count, 1)
            llm.return_value = json.dumps({"cues": []})  # «перезапустить шаг» — LLM спрашиваем заново
            self.assertEqual(steps.with_cues(self.ctx(tmp, "drama3", {"fresh": True}), text), text)
            self.assertEqual(llm.call_count, 2)
            llm.return_value = "[]"  # ответ не того вида не запоминается
            (Path(tmp) / steps.CUES_FILE).unlink()
            self.assertEqual(steps.with_cues(self.ctx(tmp, "drama3"), text), text)
            self.assertFalse((Path(tmp) / steps.CUES_FILE).exists())

    def test_cancel_goes_up(self):
        text = "Вышла новая версия базы. " * 60
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(steps, "llm", side_effect=steps.Canceled()),
            self.assertRaises(steps.Canceled),
        ):
            steps.with_cues(self.ctx(tmp, "drama3"), text)

    def test_llm_failure_keeps_plain_text(self):
        text = "Вышла новая версия базы. " * 60
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(steps, "llm", side_effect=StudioError("нет")):
            self.assertEqual(steps.with_cues(self.ctx(tmp, "drama3"), text), text)


if __name__ == "__main__":
    unittest.main()
