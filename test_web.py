"""Проверки веб-части и сервисов. Запуск: python3 test_web.py (сеть не нужна: внешние API подменяются)."""
import base64, json, os, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.update(MUSICMAI_SAVED=str(TMP / "saved.json"), MUSICMAI_COVERS=str(TMP / "covers"),
                  MUSICMAI_LOCAL=str(TMP / "my_files"), MUSICMAI_LIBRARY=str(TMP / "lib.json"))
import agents, app, server, services  # noqa: E402


def id3v23(title, artist, genre):
    def frame(fid, text):
        body = b"\x01" + text.encode("utf-16")
        return fid + len(body).to_bytes(4, "big") + b"\x00\x00" + body
    frames = frame(b"TIT2", title) + frame(b"TPE1", artist) + frame(b"TCON", genre)
    n = len(frames)
    size = bytes([(n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127])
    return b"ID3\x03\x00\x00" + size + frames


class Services(unittest.TestCase):
    def test_id3_v2_cyrillic(self):
        t = services.parse_id3(id3v23("Ночной дождь", "Моя Группа", "Инди"))
        self.assertEqual((t["title"], t["artist"], t["genre"]), ("Ночной дождь", "Моя Группа", "Инди"))

    def test_id3_v1_and_garbage(self):
        tail = b"\x00" * 100 + b"TAG" + b"Song".ljust(30, b"\x00") + b"Band".ljust(30, b"\x00") + b"\x00" * 65
        self.assertEqual(services.parse_id3(b"", tail)["title"], "Song")
        self.assertEqual(services.parse_id3(b"ID3\x03\x00\x00\x00\x00\x00\x05abc"), {})
        self.assertEqual(services.parse_id3(b"\xff\x00garbage"), {})

    def test_weather_mapping_and_fetch(self):
        self.assertEqual(services.wmo_to_weather(61), "дождь")
        self.assertEqual(services.wmo_to_weather(73), "снег")
        self.assertEqual(services.wmo_to_weather(45), "туман")
        self.assertEqual(services.wmo_to_weather(0, is_day=0), "ночь")
        self.assertEqual(services.wmo_to_weather(1, wind_kmh=50), "ветер")
        fake = lambda url: {"current": {"temperature_2m": 3.2, "weather_code": 63, "is_day": 1, "wind_speed_10m": 5}}
        r = services.fetch_weather(55.75, 37.62, getter=fake)
        self.assertEqual(r["weather"], "дождь")
        with self.assertRaises(services.WeatherError):
            services.fetch_weather(200, 0, getter=fake)
        def boom(url): raise OSError("нет сети")
        with self.assertRaises(services.WeatherError):
            services.fetch_weather(1, 1, getter=boom)
        self.assertEqual(services.geocode("Москва", getter=lambda u: {"results": [{"latitude": 55.7, "longitude": 37.6, "name": "Москва"}]})[2], "Москва")
        with self.assertRaises(services.WeatherError):
            services.geocode("", getter=lambda u: {})

    def test_media_keywords(self):
        dark_cold = services.media_keywords({"brightness": 0.1, "saturation": 0.1, "warmth": -0.3})
        self.assertIn("ночь", dark_cold["keywords"]); self.assertIn("холодный тон", dark_cold["keywords"])
        bright_warm = services.media_keywords({"brightness": 0.8, "saturation": 0.7, "warmth": 0.4})
        self.assertIn("утро", bright_warm["keywords"]); self.assertIn("тепло", bright_warm["keywords"])
        junk = services.media_keywords({"brightness": "x", "saturation": None, "warmth": 99})
        self.assertTrue(junk["keywords"])  # мусор на входе не ломает


class Agents(unittest.TestCase):
    def test_negation_and_genre_without_words(self):
        w = agents.run_pipeline({"query": "бодро побегать утром, без хип-хопа", "weather": "ясно"})
        hip = {x["title"] for x in app.load_tracks() if x.get("genre") == "хип-хоп"}
        self.assertTrue(hip)
        self.assertFalse(hip & {x["title"] for x in w["tracks"]})
        clean, neg = agents.split_negation("спокойно, без слов")
        self.assertEqual(neg, [])  # «без слов» — жанр, а не исключение

    def test_media_keywords_change_result(self):
        a = agents.run_pipeline({"query": "музыка", "media_keywords": ["ночь", "тишина", "атмосфера"]})
        b = agents.run_pipeline({"query": "музыка", "media_keywords": ["утро", "бодрость", "энергия"]})
        self.assertNotEqual([t["id"] for t in a["tracks"]], [t["id"] for t in b["tracks"]])

    def test_dialog_rules(self):
        w = agents.run_pipeline({"query": "ночь, дорога", "weather": "дождь"})
        reply, w2 = agents.dialog_agent(w, "бодрее, убери инди, добавь ещё")
        self.assertIn("правила", reply)
        self.assertGreater(len(w2["tracks"]), len(w["tracks"]))
        self.assertFalse(any("инди" in (t["why"]) for t in w2["tracks"]))
        with self.assertRaises(app.EmptyInputError):
            agents.dialog_agent(w, "   ")

    def test_catalog_is_rich_and_clean(self):
        cat = app.load_tracks()
        self.assertGreaterEqual(len(cat), 45)
        self.assertGreaterEqual(len({x["genre"] for x in cat}), 10)
        for x in cat:
            self.assertTrue(all(x.get(k) for k in ("title", "artist", "genre", "lang", "moods", "contexts", "vibes", "weather")), x["id"])
            self.assertIn(x["energy"], (1, 2, 3, 4, 5))
            self.assertNotIn("demo", (x["artist"] + x["title"]).lower())
            self.assertNotIn("каталог метаданных", x["artist"].lower())

    def test_similar_and_adjustment(self):
        base = agents.run_pipeline({"seed_id": "trk-01"})
        self.assertNotIn("trk-01", [x["id"] for x in base["tracks"]])
        self.assertTrue(all(x["why"] and x["match"] for x in base["tracks"]))
        self.assertEqual(base["seed"]["title"], "Ночной троллейбус")
        calm = agents.run_pipeline({"seed_id": "trk-01", "query": "но спокойнее"})
        lively = agents.run_pipeline({"seed_id": "trk-01", "query": "но бодрее"})
        avg = lambda w: sum(x["energy"] for x in w["tracks"]) / len(w["tracks"])
        self.assertLess(avg(calm), avg(lively))
        self.assertTrue(any("инструментал" == x["lang"] for x in agents.run_pipeline({"seed_id": "trk-01", "query": "без слов"})["tracks"][:3]
                            for x in [next(c for c in app.load_tracks() if c["id"] == x["id"])]))
        with self.assertRaises(agents.UnknownTrack):
            agents.run_pipeline({"seed_id": "нет-такого"})
        self.assertTrue(agents.guess_genre("Rap/Hip-Hop") == "хип-хоп" and agents.guess_genre("") == "")

    def test_dialog_explain_remove_save_on_similar(self):
        w = agents.run_pipeline({"seed_id": "trk-01"})
        reply, same = agents.dialog_agent(w, "почему 2?")
        self.assertIn(w["tracks"][1]["title"], reply); self.assertEqual(same["tracks"], w["tracks"])
        gone = w["tracks"][0]["id"]
        _, w2 = agents.dialog_agent(w, "спокойнее и убери 1")
        self.assertNotIn(gone, [x["id"] for x in w2["tracks"]]); self.assertEqual(w2["wave_params"]["shift"], -1)
        self.assertEqual(agents.dialog_agent(w2, "сохрани")[1]["action"], "save")
        _, w3 = agents.dialog_agent(w2, "добавь ещё в таком же вайбе")
        self.assertGreater(len(w3["tracks"]), len(w2["tracks"]))

    def test_dialog_llm_mock(self):
        class H(BaseHTTPRequestHandler):
            def do_POST(s):
                s.rfile.read(int(s.headers["Content-Length"]))
                content = json.dumps({"reply": "Сделал бодрее.", "add_context": "бодро энергия", "remove": [], "more": False})
                body = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
                s.send_response(200); s.send_header("Content-Length", str(len(body))); s.end_headers(); s.wfile.write(body)
            def log_message(s, *a): pass
        srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        os.environ.update(MUSICMAI_LLM_URL=f"http://127.0.0.1:{srv.server_port}/v1/chat/completions", MUSICMAI_LLM_KEY="test")
        try:
            w = agents.run_pipeline({"query": "ночь"})
            reply, _ = agents.dialog_agent(w, "сделай поживее")
            self.assertIn("языковая модель", reply); self.assertIn("Сделал бодрее", reply)
        finally:
            srv.shutdown(); srv.server_close()
            os.environ.pop("MUSICMAI_LLM_URL"); os.environ.pop("MUSICMAI_LLM_KEY")
        reply, _ = agents.dialog_agent(w, "сделай поживее")  # без ключа — правила
        self.assertIn("правила", reply)


class Compat(unittest.TestCase):
    """Данные исходной версии (форма записей взята из реального проекта) читаются, не теряются и не портятся."""
    NAME, SIZE = "Хаски - Ветром Снегом Зноем.mp3", 5_123_456
    TID = "lib-" + __import__("hashlib").sha1(f"{NAME}{SIZE}".encode()).hexdigest()[:8]
    LEGACY_LIB = [{"id": TID, "title": "Ветром Снегом Зноем", "artist": "Хаски", "album": "", "moods": [], "weather": [],
                   "tags": ["ветром", "снегом", "зноем", "rap"], "local": True, "file": NAME, "from_tags": True}]
    LEGACY_SAVED = [{"created_at": "2026-12-01T16:11:00", "wave_name": "ночь, дорога", "summary": "дождь · ночь, дорога · 2 треков",
                     "wave_params": {"query": "ночь, дорога", "weather": "дождь", "local_hint": "", "media_hint": ""},
                     "tracks": [{"id": "trk-01", "title": "Старый трек", "artist": "Каталог метаданных / Demo", "score": 7, "why": "погода: дождь", "local": False, "file": None}],
                     "cover_file": "covers/wave_old.svg", "exclude_ids": ["trk-03"], "limit": 5, "keywords": []}]

    def setUp(self):
        self.lib_text = json.dumps(self.LEGACY_LIB, ensure_ascii=False, indent=2)
        self.saved_text = json.dumps(self.LEGACY_SAVED, ensure_ascii=False, indent=2)
        app.LIBRARY_FILE.write_text(self.lib_text, encoding="utf-8"); app.SAVED_FILE.write_text(self.saved_text, encoding="utf-8")
        self.paths = [app.LIBRARY_FILE, app.SAVED_FILE]

    def tearDown(self):
        for p in self.paths:
            for f in (p, p.with_name(p.name + ".bak")):
                if f.exists(): f.unlink()

    def bak(self, p):
        return p.with_name(p.name + ".bak")

    def test_legacy_library_keeps_edits_on_readd_and_is_backed_up(self):
        st = server.api_state({})
        self.assertEqual([t["id"] for t in st["library"]], [self.TID])
        self.assertFalse(self.bak(app.LIBRARY_FILE).exists())  # чтение ничего не меняет
        server.api_library_update({"id": self.TID, "genre": "Хип-хоп", "mood": "ночь", "energy": 4, "tempo": 96, "analysed": True})
        self.assertEqual(self.bak(app.LIBRARY_FILE).read_text(encoding="utf-8"), self.lib_text)  # копия исходных данных
        item = server.api_library_add({"files": [{"name": self.NAME, "size": self.SIZE, "head": "", "tail": ""}]})["library"][0]
        self.assertEqual((item["id"], item["genre"], item["moods"], item["energy"], item["tempo"], item["analysed"]),
                         (self.TID, "хип-хоп", ["ночь"], 4, 96, True))  # правки пользователя не потеряны
        self.assertEqual(item["size"], self.SIZE); self.assertEqual(item["album"], "")  # поле size добавилось, старые остались
        self.assertEqual(self.bak(app.LIBRARY_FILE).read_text(encoding="utf-8"), self.lib_text)  # .bak не перезаписывается
        r = agents.run_pipeline({"seed_id": self.TID})  # своя музыка как исходная точка «Найти похожее»
        self.assertTrue(r["tracks"]); self.assertEqual(r["seed"]["title"], "Ветром Снегом Зноем")

    def test_legacy_saved_waves_and_dialog(self):
        st = server.api_state({}); self.assertEqual(st["saved"][0]["wave_name"], "ночь, дорога")
        legacy = st["saved"][0]
        w = server.api_wave({**legacy["wave_params"], "wave_name": legacy["wave_name"], "limit": 3})  # как «Открыть» старой волны
        self.assertEqual(len(w["tracks"]), 3); self.assertEqual(w["catalog_version"], agents.CATALOG_VERSION)
        reply, w2 = agents.dialog_agent(legacy, "ещё")  # диалог на записи старого формата (нет refinements/seed)
        self.assertTrue(w2["tracks"]); self.assertIn("правил", reply)
        saved = server.api_save({"wave": w})["saved"]
        self.assertEqual(len(saved), 2); self.assertEqual(saved[0]["wave_name"], "ночь, дорога")  # старая запись не тронута
        self.assertEqual(saved[1]["catalog_version"], 2); self.assertIn("refinements", saved[1])
        self.assertEqual(self.bak(app.SAVED_FILE).read_text(encoding="utf-8"), self.saved_text)

    def test_missing_or_broken_data_files_do_not_crash(self):
        app.LIBRARY_FILE.write_text("{не json", encoding="utf-8"); app.SAVED_FILE.unlink()
        st = server.api_state({}); self.assertEqual((st["library"], st["saved"]), ([], []))
        self.assertTrue(agents.run_pipeline({"query": "ночь"})["tracks"])


class FreeStack(unittest.TestCase):
    """Бесплатный стек: Яндекс Погода (тестовый ключ), локальная/облачная модель, распознавание кадра."""

    def setUp(self):
        self._env = dict(os.environ)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._env)

    def test_yandex_weather_mapping_and_fallback(self):
        y = services.yandex_to_weather
        self.assertEqual((y("light-rain"), y("wet-snow"), y("snow-showers"), y("overcast")), ("дождь", "снег", "снег", "пасмурно"))
        self.assertEqual((y("clear", "n"), y("clear", "d", 12), y("thunderstorm-with-rain", "n")), ("ночь", "ветер", "дождь"))
        os.environ["YANDEX_WEATHER_KEY"] = "k"
        urls = []
        def ok(url):
            urls.append(url); return {"fact": {"condition": "light-rain", "temp": 3, "daytime": "d", "wind_speed": 2}}
        r = services.fetch_weather(55.7, 37.6, ygetter=ok)
        self.assertEqual((r["weather"], r["source"], r["temperature"]), ("дождь", "Яндекс Погода", 3)); self.assertIn("/v2/forecast", urls[0])
        def v1_only(url):
            if "/v2/" in url: raise OSError("404")
            return {"fact": {"condition": "clear", "temp": -5, "daytime": "n"}}
        self.assertEqual(services.fetch_weather(55.7, 37.6, ygetter=v1_only)["weather"], "ночь")
        def boom(url): raise OSError("нет сети")
        om = {"current": {"weather_code": 0, "is_day": 1, "temperature_2m": 7, "wind_speed_10m": 3}}
        r = services.fetch_weather(55.7, 37.6, getter=lambda u: om, ygetter=boom)  # запасной Open-Meteo
        self.assertEqual((r["source"], r["weather"]), ("Open-Meteo", "ясно"))
        del os.environ["YANDEX_WEATHER_KEY"]
        self.assertEqual(services.weather_source(), "Open-Meteo")

    def test_llm_key_optional_only_for_localhost(self):
        for k in ("MUSICMAI_LLM_URL", "MUSICMAI_LLM_KEY"): os.environ.pop(k, None)
        self.assertFalse(services.llm_enabled())
        os.environ["MUSICMAI_LLM_URL"] = "http://localhost:11434/v1/chat/completions"  # Ollama
        self.assertTrue(services.llm_enabled()); self.assertTrue(services.vision_enabled()); self.assertIn("локальная", services.llm_label())
        os.environ["MUSICMAI_VISION"] = "0"; self.assertFalse(services.vision_enabled()); del os.environ["MUSICMAI_VISION"]
        os.environ["MUSICMAI_LLM_URL"] = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        self.assertFalse(services.llm_enabled())  # облако без ключа не включаем
        os.environ["MUSICMAI_LLM_KEY"] = "k"; self.assertTrue(services.llm_enabled())

    def _mock_llm(self, content, seen):
        class H(BaseHTTPRequestHandler):
            def do_POST(s):
                seen.append((s.headers.get("Authorization"), json.loads(s.rfile.read(int(s.headers["Content-Length"])))))
                body = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
                s.send_response(200); s.send_header("Content-Length", str(len(body))); s.end_headers(); s.wfile.write(body)
            def log_message(s, *a): pass
        srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        return f"http://127.0.0.1:{srv.server_port}/v1/chat/completions"

    def test_vision_via_api_media_and_fallback(self):
        seen = []
        out = "```json\n" + json.dumps({"description": "Мокрая улица ночью", "keywords": ["Ночь", "дождь", "город", "ночь"]}) + "\n```"
        os.environ["MUSICMAI_LLM_URL"] = self._mock_llm(out, seen); os.environ.pop("MUSICMAI_LLM_KEY", None)  # как Ollama
        srv = server.make_server(0); threading.Thread(target=srv.serve_forever, daemon=True).start(); self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        def post(body):
            r = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/api/media", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            try: return 200, json.load(urllib.request.urlopen(r))
            except urllib.error.HTTPError as e: return e.code, json.load(e)
        feats = {"brightness": 0.2, "saturation": 0.3, "warmth": -0.2}
        st, r = post({"features": feats, "image": {"mime": "image/jpeg", "b64": base64.b64encode(b"\xff\xd8fake").decode()}})
        self.assertEqual((st, r["source"]), (200, "model")); self.assertEqual(r["keywords"], ["ночь", "дождь", "город"])
        auth, req = seen[0]
        self.assertIsNone(auth)  # локальной модели ключ не нужен
        img = req["messages"][1]["content"][1]["image_url"]["url"]
        self.assertTrue(img.startswith("data:image/jpeg;base64,"))
        st, r = post({"features": feats, "image": {"mime": "image/gif", "b64": "AAAA"}})  # недопустимый тип: запасной анализ цвета
        self.assertEqual((st, r["source"]), (200, "color")); self.assertIn("анализ цвета", r["note"]); self.assertIn("ночь", r["keywords"])
        os.environ["MUSICMAI_LLM_URL"] = "http://127.0.0.1:9/x"  # провайдер не отвечает
        st, r = post({"features": feats, "image": {"mime": "image/jpeg", "b64": "AAAA"}})
        self.assertEqual((st, r["source"]), (200, "color"))
        del os.environ["MUSICMAI_LLM_URL"]  # без модели: как раньше, только цвет
        self.assertEqual(post({"features": feats})[1]["source"], "color")
        self.assertEqual(post({})[0], 400)

    def test_env_file_loader(self):
        import tempfile
        p = Path(tempfile.mkdtemp()) / ".env"
        p.write_text('# комментарий\nMUSICMAI_TEST_A="значение"\nMUSICMAI_TEST_B=2\n', encoding="utf-8")
        os.environ["MUSICMAI_TEST_B"] = "keep"
        server.load_env(p)
        self.assertEqual((os.environ["MUSICMAI_TEST_A"], os.environ["MUSICMAI_TEST_B"]), ("значение", "keep"))
        os.environ.pop("MUSICMAI_TEST_A")


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server(0)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def call(self, path, body=None):
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def js(self, path, body=None):
        st, data, _ = self.call(path, body)
        return st, json.loads(data)

    def test_full_flow(self):
        st, page, h = self.call("/")
        self.assertEqual(st, 200); self.assertIn("MusicMAI".encode(), page); self.assertIn("Content-Security-Policy", h)
        # «Мои файлы»: mp3 с тегами
        head = base64.b64encode(id3v23("Дождь над Невой", "Моя Группа", "Инди")).decode()
        st, r = self.js("/api/library", {"files": [{"name": "x.mp3", "size": 1, "head": head, "tail": ""},
                                                    {"name": "virus.exe", "size": 1}]})
        self.assertEqual(st, 200); self.assertEqual(len(r["library"]), 1)
        self.assertEqual(r["library"][0]["title"], "Дождь над Невой"); self.assertTrue(r["library"][0]["from_tags"])
        # волна: загруженный файл должен найтись по слову из тегов/названия
        st, w = self.js("/api/wave", {"query": "вечер", "weather": "дождь", "local_hint": "дождь"})
        self.assertEqual(st, 200); self.assertTrue(any(t["local"] for t in w["tracks"]))
        st, cov, h = self.call("/api/cover?f=" + w["cover_file"].split("/")[-1])
        self.assertEqual((st, h["Content-Type"]), (200, "image/svg+xml"))
        # чат, сохранение, перезапуск (повторное чтение состояния)
        st, c = self.js("/api/chat", {"wave": w, "message": "спокойнее и добавь ещё"})
        self.assertEqual(st, 200); self.assertTrue(c["reply"])
        st, s = self.js("/api/save", {"wave": c["wave"]}); self.assertEqual(len(s["saved"]), 1)
        st, state = self.js("/api/state"); self.assertEqual(len(state["saved"]), 1); self.assertEqual(len(state["library"]), 1)
        st, r = self.js("/api/library/remove", {"id": state["library"][0]["id"]}); self.assertEqual(r["library"], [])

    def test_catalog_similar_library_update(self):
        st, cat = self.js("/api/catalog"); self.assertEqual(st, 200); self.assertGreaterEqual(len(cat["tracks"]), 45)
        st, w = self.js("/api/similar", {"seed_id": cat["tracks"][0]["id"], "adjust": "но спокойнее"})
        self.assertEqual(st, 200); self.assertTrue(w["tracks"]); self.assertEqual(w["wave_params"]["seed_id"], cat["tracks"][0]["id"])
        st, w2 = self.js("/api/wave", {**w["wave_params"], "cover_file": w["cover_file"], "limit": 3})  # перерисовка/лимит сохраняют «похожее»
        self.assertEqual((st, len(w2["tracks"]), w2["seed"]["id"]), (200, 3, w["seed"]["id"]))
        st, c = self.js("/api/chat", {"wave": w, "message": "сохрани"}); self.assertEqual(c["action"], "save")
        self.assertEqual(self.js("/api/similar", {"seed_id": "нет"})[0], 404)
        self.assertEqual(self.js("/api/similar", {})[0], 400)
        head = base64.b64encode(id3v23("Ветер", "Хаски", "Rap")).decode()
        st, r = self.js("/api/library", {"files": [{"name": "h.mp3", "size": 5, "head": head, "tail": ""}]})
        t = r["library"][0]; self.assertEqual((t["genre"], t["size"]), ("хип-хоп", 5))
        st, r = self.js("/api/library/update", {"id": t["id"], "genre": "Инди", "mood": "ночь", "energy": 2})
        self.assertEqual((r["library"][0]["genre"], r["library"][0]["energy"], r["library"][0]["moods"]), ("инди", 2, ["ночь"]))
        self.assertEqual(self.js("/api/library/update", {"id": t["id"], "energy": 9})[0], 400)
        st, r = self.js("/api/library/update", {"id": t["id"], "tempo": 118, "analysed": True})  # частичное обновление
        self.assertEqual((r["library"][0]["tempo"], r["library"][0]["genre"], r["library"][0]["energy"], r["library"][0]["analysed"]), (118, "инди", 2, True))
        self.assertEqual(self.js("/api/library/update", {"id": t["id"], "tempo": 500})[0], 400)
        self.assertEqual(self.js("/api/library/update", {"id": "x"})[0], 404)
        st, s = self.js("/api/similar", {"seed_id": t["id"], "adjust": ""})  # своя музыка как отправная точка
        self.assertEqual(st, 200); self.assertTrue(s["tracks"]); self.assertNotIn(t["id"], [x["id"] for x in s["tracks"]])
        self.js("/api/library/remove", {"id": t["id"]})

    def test_errors_do_not_crash(self):
        self.assertEqual(self.js("/api/wave", {"query": "   "})[0], 400)
        self.assertEqual(self.js("/api/chat", {"wave": {}, "message": "x"})[0], 400)
        empty = {"wave_params": {}, "tracks": [], "wave_name": "x"}
        self.assertEqual(self.js("/api/save", {"wave": empty})[0], 400)
        self.assertEqual(self.js("/api/media", {"features": 5})[0], 400)
        self.assertEqual(self.js("/api/weather", {"lat": 999, "lon": 0})[0], 502)
        self.assertEqual(self.js("/api/nope", {})[0], 404)
        req = urllib.request.Request(self.base + "/api/wave", data=b"{not json", method="POST")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req)
        self.assertEqual(cm.exception.code, 400)
        self.assertEqual(self.call("/api/cover?f=../../etc/passwd")[0], 404)
        self.assertEqual(self.js("/api/wave", {"query": "<script>" * 80 + "\x07", "weather": "<b>"})[0], 200)
        self.assertEqual(self.js("/api/wave", {"query": "ночь", "limit": "много"})[0], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
