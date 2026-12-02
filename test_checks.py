"""Пять проверок из паспорта проекта. Запуск: python3 test_checks.py"""
import json, os, subprocess, sys, tempfile, unittest
import xml.etree.ElementTree as ET
from pathlib import Path

APP = str(Path(__file__).resolve().parent / "app.py")


class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "my_files").mkdir()
        self.env = {**os.environ, "PYTHONIOENCODING": "utf-8",
                    "MUSICMAI_SAVED": str(self.tmp / "saved.json"),
                    "MUSICMAI_COVERS": str(self.tmp / "covers"),
                    "MUSICMAI_LOCAL": str(self.tmp / "my_files")}

    def run_app(self, *args, stdin=None):
        return subprocess.run([sys.executable, APP, *args], env=self.env, input=stdin,
                              capture_output=True, text=True, encoding="utf-8")

    def wave(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.split("\n\nСохранено")[0])

    def test1_text_and_weather(self):
        w = self.wave(self.run_app("--query", "ночь, фокус, дорога", "--weather", "дождь", "--no-save"))
        top = w["tracks"][0]
        self.assertIn("погода: дождь", top["why"])
        self.assertTrue(top["why"])  # у каждого трека есть пояснение

    def test2_local_file_media_and_cover(self):
        (self.tmp / "my_files" / "Band - Ночной дождь.mp3").touch()
        w = self.wave(self.run_app("--query", "вечер", "--local", "дождь",
                                   "--media", "мокрый асфальт", "--no-save"))
        self.assertTrue(any(t["local"] for t in w["tracks"]), "локальный файл не попал в подборку")
        self.assertEqual(w["wave_params"]["media_hint"], "мокрый асфальт")
        ET.parse(self.tmp / "covers" / Path(w["cover_file"]).name)  # SVG валиден

    def test3_empty_input(self):
        r = self.run_app("--query", "   ")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Пустой запрос", r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        r = self.run_app("--sandbox", stdin="\n\n\n\n")
        self.assertIn("Пустой запрос", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test4_save_survives_restart(self):
        self.wave(self.run_app("--query", "уют", "--weather", "снег", "--name", "Тест-волна"))
        r = self.run_app("--list")  # отдельный процесс = «перезапуск»
        self.assertIn("Тест-волна", r.stdout)
        r = self.run_app("--sandbox", stdin="уют\nснег\n\n\nr\n1\nr\n1\nr\n1\nr\n1\nr\n1\nr\n1\nr\n1\nr\n1\ns\nq\n")
        self.assertIn("Нельзя сохранить пустую подборку", r.stdout)

    def test5_long_and_special_input(self):
        nasty = '<b>"&\'</b>' * 60 + "\x07\t\n"
        r = self.run_app("--query", nasty, "--weather", "<script>", "--no-save")
        w = self.wave(r)
        self.assertLessEqual(len(w["wave_params"]["query"]), 300)
        ET.parse(self.tmp / "covers" / Path(w["cover_file"]).name)  # SVG не сломан


if __name__ == "__main__":
    unittest.main(verbosity=2)
