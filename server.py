"""Веб-интерфейс MusicMAI (только стандартная библиотека). Запуск: python3 server.py  ->  http://127.0.0.1:8000"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import agents
import app
import services

STATIC = Path(__file__).resolve().parent / "static" / "index.html"
MAX_BODY = 6_000_000
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'")


class ApiError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def _b64(s) -> bytes:
    try:
        return base64.b64decode(s or "", validate=False)[:70000]
    except Exception:
        return b""


def api_state(_):
    return {"saved": app.load_saved(), "library": app.load_library(), "llm": services.llm_enabled(), "llm_label": services.llm_label() if services.llm_enabled() else "",
            "vision": services.vision_enabled(), "weather_source": services.weather_source(),
            "genres": sorted({t.get("genre") for t in app.load_tracks() if t.get("genre")})}


def api_catalog(_):
    tracks = app.load_tracks()
    return {"tracks": tracks, "genres": sorted({t.get("genre") for t in tracks if t.get("genre")})}


def api_weather(b):
    try:
        if b.get("city"):
            lat, lon, place = services.geocode(b["city"])
        else:
            lat, lon, place = b.get("lat"), b.get("lon"), "ваше местоположение"
        res = services.fetch_weather(lat, lon)
    except services.WeatherError as e:
        raise ApiError(str(e), 502)
    return {**res, "place": place}


def api_media(b):
    """Фото/кадр -> ключевые слова. Если подключена модель с изображениями, сцену описывает она,
    иначе (или при ошибке) используются яркость и цвет, посчитанные в браузере."""
    feats = b.get("features") if isinstance(b.get("features"), dict) else None
    img = b.get("image") if isinstance(b.get("image"), dict) else None
    note = ""
    if img and services.vision_enabled():
        data = img.get("b64")
        if not isinstance(data, str) or len(data) > 2_500_000:
            raise ApiError("Кадр слишком большой.")
        try:
            vocab = sorted({w for t in app.load_tracks() for w in t.get("moods", []) + t.get("contexts", [])})
            return {**services.vision_describe(data, str(img.get("mime", "")), vocab), "source": "model"}
        except Exception as e:  # noqa: BLE001
            note = f"Модель не ответила ({type(e).__name__}), использован анализ цвета."
    if not feats:
        raise ApiError("Нет признаков изображения.")
    return {**services.media_keywords(feats), "source": "color", "note": note}


def _wave_request(b: dict) -> dict:
    keys = ("query", "weather", "local_hint", "media_hint", "media_keywords", "wave_name", "limit",
            "exclude_ids", "cover_file", "refinements", "seed_id", "shift")
    return {k: b[k] for k in keys if k in b}


def api_wave(b):
    try:
        return agents.run_pipeline(_wave_request(b))
    except agents.UnknownTrack as e:
        raise ApiError(str(e), 404)
    except app.EmptyInputError as e:
        raise ApiError(str(e))


def api_similar(b):
    if not isinstance(b.get("seed_id"), str):
        raise ApiError("Выберите трек, на который должно быть похоже.")
    return api_wave({**b, "query": b.get("adjust", b.get("query", ""))})


def _valid_wave(w) -> dict:
    if not (isinstance(w, dict) and isinstance(w.get("wave_params"), dict) and isinstance(w.get("tracks"), list)):
        raise ApiError("Сначала соберите волну.")
    w["wave_name"] = app.clean_text(w.get("wave_name"), 120) or "Волна"
    return w


def api_chat(b):
    w = _valid_wave(b.get("wave"))
    try:
        reply, new = agents.dialog_agent(w, b.get("message"))
    except app.EmptyInputError as e:
        raise ApiError(str(e))
    action = new.pop("action", None)
    return {"reply": reply, "wave": new, "action": action}


def api_save(b):
    w = _valid_wave(b.get("wave"))
    if not w["tracks"]:
        raise ApiError("Нельзя сохранить пустую подборку: оставьте хотя бы один трек.")
    app.save_playlist_record({k: w[k] for k in w if k in (
        "wave_name", "wave_params", "tracks", "cover_file", "summary", "exclude_ids", "limit", "keywords",
        "refinements", "seed", "catalog_version")})
    return {"saved": app.load_saved()}


def api_library_add(b):
    files = b.get("files")
    if not isinstance(files, list) or not files:
        raise ApiError("Файлы не выбраны.")
    lib = {t["id"]: t for t in app.load_library()}
    for f in files[:30]:
        name = app.clean_text(f.get("name"), 160)
        ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in app.AUDIO_EXT:
            continue
        stem = name.rsplit(".", 1)[0]
        tags = services.parse_id3(_b64(f.get("head")), _b64(f.get("tail"))) if ext == ".mp3" else {}
        if " - " in stem:
            fa, ft = [s.strip() for s in stem.split(" - ", 1)]
        else:
            fa, ft = "Мои файлы", stem
        words = re.findall(r"\w+", (stem + " " + tags.get("title", "") + " " + tags.get("genre", "") + " " + tags.get("album", "")).lower())
        tid = "lib-" + hashlib.sha1(f"{name}{f.get('size')}".encode()).hexdigest()[:8]
        new = {"id": tid, "title": tags.get("title") or ft, "artist": tags.get("artist") or fa,
               "album": tags.get("album", ""), "moods": [], "weather": [],
               "tags": [w for w in dict.fromkeys(words) if len(w) >= 3][:20],
               "genre": agents.guess_genre(tags.get("genre", "")), "size": f.get("size"),
               "local": True, "file": name, "from_tags": bool(tags)}
        prev = lib.get(tid)
        if prev:  # файл добавлен повторно: всё, что пользователь уточнил вручную (или оценил анализ звука), сохраняем
            new = {**prev, **new}
            for k in ("genre", "moods", "energy", "tempo", "analysed"):
                if prev.get(k) not in (None, "", []):
                    new[k] = prev[k]
        lib[tid] = new
    app.save_library(list(lib.values()))
    return {"library": list(lib.values())}


def api_library_update(b):
    """Уточнение тегов своего трека: жанр, настроение, энергия, темп (метаданные, не звук).
    Меняются только переданные поля."""
    items = app.load_library()
    for t in items:
        if t.get("id") != b.get("id"):
            continue
        if "genre" in b:
            t["genre"] = app.clean_text(b.get("genre"), 40).lower()
        if "mood" in b:
            mood = app.clean_text(b.get("mood"), 40).lower()
            t["moods"] = [mood] if mood else []
        for key, lo, hi, label in (("energy", 1, 5, "Энергия — число от 1 до 5."), ("tempo", 40, 220, "Темп — число от 40 до 220.")):
            if key in b:
                try:
                    val = int(b[key]) if b[key] not in (None, "") else None
                except (TypeError, ValueError):
                    raise ApiError(label)
                if val is not None and not lo <= val <= hi:
                    raise ApiError(label)
                t[key] = val
        if b.get("analysed"):
            t["analysed"] = True
        app.save_library(items)
        return {"library": items}
    raise ApiError("Трек не найден в «Моей музыке».", 404)


def api_library_remove(b):
    items = [t for t in app.load_library() if t.get("id") != b.get("id")]
    app.save_library(items)
    return {"library": items}


POST = {"/api/weather": api_weather, "/api/media": api_media, "/api/wave": api_wave, "/api/chat": api_chat,
        "/api/save": api_save, "/api/library": api_library_add, "/api/library/remove": api_library_remove,
        "/api/similar": api_similar, "/api/library/update": api_library_update}


class Handler(BaseHTTPRequestHandler):
    server_version = "MusicMAI/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body: bytes, ctype: str):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path in ("/", "/index.html"):
            return self._send(200, STATIC.read_bytes(), "text/html; charset=utf-8")
        if path == "/api/state":
            return self._json(api_state({}))
        if path == "/api/catalog":
            return self._json(api_catalog({}))
        if path == "/api/cover":
            m = re.search(r"(?:^|&)f=([\w.-]+\.svg)(?:&|$)", query)
            f = app.COVERS_DIR / m.group(1) if m else None
            if f and f.is_file():
                return self._send(200, f.read_bytes(), "image/svg+xml")
        self._json({"error": "Не найдено"}, 404)

    def do_POST(self):
        fn = POST.get(self.path)
        if not fn:
            return self._json({"error": "Не найдено"}, 404)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ApiError("Слишком большой запрос.", 413)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                raise ApiError("Некорректный JSON.")
            if not isinstance(body, dict):
                raise ApiError("Некорректный запрос.")
            self._json(fn(body))
        except ApiError as e:
            self._json({"error": str(e)}, e.status)
        except Exception as e:  # не роняем сервер и не показываем трассировку пользователю
            print("Ошибка сервера:", repr(e), file=sys.stderr)
            self._json({"error": "Внутренняя ошибка сервера."}, 500)


def make_server(port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def load_env(path: Path | None = None) -> None:
    """Читает KEY=VALUE из .env рядом с проектом (если есть). Уже заданные переменные не трогает."""
    path = path or Path(__file__).resolve().parent / ".env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, val = line.partition("=")
            os.environ.setdefault(k.strip(), val.strip().strip("\"'"))


if __name__ == "__main__":
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    srv = make_server(ap.parse_args().port)
    print(f"MusicMAI: http://127.0.0.1:{srv.server_port}  (Ctrl+C — остановить)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")
