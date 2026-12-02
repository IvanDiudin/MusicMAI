"""MusicMAI: расширение «Моей волны» (учебный прототип).

Запуск:
  python3 app.py                       демо-сценарий + сохранение подборки
  python3 app.py --query "ночь, дорога" --weather дождь --local "дождь" --media "мокрый асфальт"
  python3 app.py --sandbox             интерактивная «песочница»
  python3 app.py --list                показать сохранённые подборки
Только стандартная библиотека, Python 3.8+.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

if __name__ == "__main__":  # чтобы agents.py видел этот же модуль, а не вторую копию
    sys.modules.setdefault("app", sys.modules[__name__])

BASE_DIR = Path(__file__).resolve().parent
TRACKS_FILE = BASE_DIR / "data" / "tracks.json"
# Пути можно переопределить переменными окружения (нужно для автотестов).
SAVED_FILE = Path(os.environ.get("MUSICMAI_SAVED", BASE_DIR / "data" / "saved_playlists.json"))
COVERS_DIR = Path(os.environ.get("MUSICMAI_COVERS", BASE_DIR / "covers"))
LIBRARY_FILE = Path(os.environ.get("MUSICMAI_LIBRARY", BASE_DIR / "data" / "my_library.json"))
LOCAL_DIR = Path(os.environ.get("MUSICMAI_LOCAL", BASE_DIR / "my_files"))

MAX_INPUT = 300  # максимальная длина любого текстового поля
AUDIO_EXT = {".mp3", ".flac", ".wav", ".m4a", ".ogg", ".aac"}

PALETTES = [
    ("#0b1021", "#1d2b64", "#7ee8fa"),
    ("#141326", "#3a1c71", "#ffaf7b"),
    ("#0d1b2a", "#1b263b", "#778da9"),
    ("#191724", "#31748f", "#ebbcba"),
    ("#101820", "#2c5e4f", "#f2aa4c"),
]

WEATHER_ALIASES = {
    "дождь": "дождь", "rain": "дождь", "ливень": "дождь",
    "пасмурно": "пасмурно", "облачно": "пасмурно",
    "ясно": "ясно", "солнечно": "ясно",
    "ночь": "ночь", "вечер": "ночь",
    "туман": "туман", "снег": "снег", "ветер": "ветер",
}


class EmptyInputError(ValueError):
    """Не задан ни один контекст для подбора."""


def clean_text(value: str | None, limit: int = MAX_INPUT) -> str:
    """Убирает управляющие символы, схлопывает пробелы, режет по длине."""
    if not value:
        return ""
    value = re.sub(r"[\x00-\x1f\x7f]", " ", str(value))
    return re.sub(r"\s+", " ", value).strip()[:limit]


def load_tracks() -> list[dict]:
    with TRACKS_FILE.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return data["tracks"] if isinstance(data, dict) and "tracks" in data else data


def _backup_once(path: Path) -> None:
    """Перед первой записью новой версией кладёт рядом копию файла данных (<имя>.bak): старые данные не теряются."""
    bak = path.with_name(path.name + ".bak")
    if path.exists() and not bak.exists():
        try:
            shutil.copy2(path, bak)
        except OSError:
            pass


def load_library() -> list[dict]:
    """Библиотека «Моих файлов», добавленных через веб-интерфейс: только метаданные, звук не хранится."""
    try:
        data = json.loads(LIBRARY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [t for t in data if isinstance(t, dict) and t.get("id")] if isinstance(data, list) else []


def save_library(items: list[dict]) -> None:
    LIBRARY_FILE.parent.mkdir(parents=True, exist_ok=True)
    _backup_once(LIBRARY_FILE)
    tmp = LIBRARY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(LIBRARY_FILE)


def scan_local_files() -> list[dict]:
    """«Мои файлы» = библиотека из веб-интерфейса + аудиофайлы из папки my_files/ (для консоли).
    У файлов из папки название и исполнитель берутся из имени «Исполнитель - Название.mp3»."""
    items = {t["id"]: t for t in load_library()}
    if LOCAL_DIR.exists():
        for p in sorted(LOCAL_DIR.iterdir()):
            if not p.is_file() or p.suffix.lower() not in AUDIO_EXT:
                continue
            if " - " in p.stem:
                artist, title = [x.strip() for x in p.stem.split(" - ", 1)]
            else:
                artist, title = "Мои файлы", p.stem
            tid = "loc-" + hashlib.sha1(p.name.encode("utf-8")).hexdigest()[:6]
            items.setdefault(tid, {
                "id": tid, "title": title, "artist": artist, "moods": [], "weather": [],
                "tags": sorted({w for w in re.findall(r"\w+", p.stem.lower()) if len(w) >= 3}),
                "local": True, "file": p.name, "from_tags": False})
    return list(items.values())


def load_saved() -> list[dict]:
    if not SAVED_FILE.exists():
        return []
    try:
        with SAVED_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return []
    return data if isinstance(data, list) else []


def save_playlist_record(record: dict) -> None:
    SAVED_FILE.parent.mkdir(parents=True, exist_ok=True)
    _backup_once(SAVED_FILE)
    items = load_saved()
    items.append({"created_at": datetime.now().isoformat(timespec="seconds"), **record})
    tmp = SAVED_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SAVED_FILE)


def normalize_weather(weather: str | None) -> str:
    w = clean_text(weather, 40).lower()
    return WEATHER_ALIASES.get(w, w)


def generate_cover_svg(title, weather="", tags=None, track_titles=None,
                       seed_key="", out_path=None) -> Path:
    COVERS_DIR.mkdir(parents=True, exist_ok=True)
    tags, track_titles = tags or [], track_titles or []
    raw_seed = seed_key or f"{title}|{weather}|{','.join(tags)}|{','.join(track_titles)}"
    digest = hashlib.sha256(raw_seed.encode("utf-8")).hexdigest()
    rng = random.Random(int(digest[:16], 16))
    bg_top, bg_bot, accent = PALETTES[rng.randrange(len(PALETTES))]

    p = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">',
        "  <defs>",
        '    <linearGradient id="sky" x1="0%" y1="0%" x2="100%" y2="100%">',
        f'      <stop offset="0%" stop-color="{bg_top}"/>',
        f'      <stop offset="100%" stop-color="{bg_bot}"/>',
        "    </linearGradient>",
        '    <radialGradient id="aura" cx="50%" cy="42%" r="55%">',
        f'      <stop offset="0%" stop-color="{accent}" stop-opacity="0.35"/>',
        '      <stop offset="100%" stop-color="#000000" stop-opacity="0"/>',
        "    </radialGradient>",
        "  </defs>",
        '  <rect width="512" height="512" rx="24" fill="url(#sky)"/>',
        '  <rect width="512" height="512" rx="24" fill="url(#aura)"/>',
    ]
    for _ in range(3):
        cx, cy, r = rng.randint(90, 420), rng.randint(80, 290), rng.randint(45, 95)
        op = round(rng.uniform(0.14, 0.28), 2)
        p.append(f'  <circle cx="{cx}" cy="{cy}" r="{r}" fill="{accent}" fill-opacity="{op}"/>')
    base_y = rng.randint(170, 235)
    for i in range(5):
        amp, freq = rng.randint(12, 32), round(rng.uniform(0.014, 0.025), 4)
        phase = round(rng.uniform(0.0, 6.28), 2)
        w, op = (2.5, 0.85) if i == 2 else (1.2, round(0.22 + i * 0.08, 2))
        col = accent if i in (1, 2) else "#ffffff"
        pts = " ".join(f"{x},{base_y + i * 16 + amp * math.sin(freq * x + phase):.1f}"
                       for x in range(36, 477, 6))
        p.append(f'  <polyline fill="none" stroke="{col}" stroke-opacity="{op}" '
                 f'stroke-width="{w}" points="{pts}"/>')

    # Весь пользовательский текст экранируется: <, >, & и кавычки не ломают SVG.
    safe_title = escape(title[:42], {'"': "&quot;"})
    safe_sub = escape(f"{weather or 'контекст'} · {len(track_titles)} треков")
    p.append(f'  <text x="36" y="422" fill="#ffffff" font-family="sans-serif" '
             f'font-size="24" font-weight="700">{safe_title}</text>')
    p.append(f'  <text x="36" y="454" fill="#ffffff" fill-opacity="0.72" '
             f'font-family="sans-serif" font-size="14">{safe_sub}</text>')
    p.append("</svg>")

    target = out_path or (COVERS_DIR / f"cover_{digest[:10]}.svg")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(p), encoding="utf-8")
    return target


def build_wave(query="", weather="", local_hint="", media_hint="", wave_name=None, limit=5,
               media_keywords=None) -> dict:
    """Подбор волны агентным конвейером (см. agents.py)."""
    import agents  # импорт внутри функции: agents сам импортирует app
    return agents.run_pipeline({"query": query, "weather": weather, "local_hint": local_hint,
                                "media_hint": media_hint, "media_keywords": media_keywords,
                                "wave_name": wave_name, "limit": limit})


def print_wave(wave: dict) -> None:
    print(f"\nВолна: {wave['wave_name']} | Обложка: {wave['cover_file']}")
    for i, tr in enumerate(wave["tracks"], 1):
        mark = " [мой файл]" if tr.get("local") else ""
        print(f"  {i}. {tr['artist']} — {tr['title']}{mark} (score={tr['score']}; {tr['why']})")


def run_sandbox() -> int:
    try:
        wave = build_wave(
            input("Запрос / настроение волны: "), input("Погода (дождь / ночь / ясно ...): "),
            input("Локальный файл (слово из названия, опционально): "),
            input("Описание фото/видео (опционально): "))
    except EmptyInputError as e:
        print(e); return 1
    except EOFError:
        print("Ввод прерван."); return 1

    while True:
        print_wave(wave)
        print("\nКоманды: [r] удалить трек, [c] переименовать и обновить обложку, [s] сохранить, [q] выход")
        try:
            cmd = input("> ").strip().lower()
        except EOFError:
            cmd = "q"
        if cmd == "r":
            try:
                n = int(input("Номер трека для удаления: ").strip())
                if 1 <= n <= len(wave["tracks"]):
                    rm = wave["tracks"].pop(n - 1)
                    print(f"Удалено: {rm['artist']} — {rm['title']}")
                else:
                    print("Неверный номер.")
            except ValueError:
                print("Нужно ввести число.")
        elif cmd == "c":
            new = clean_text(input("Новый заголовок (Enter — оставить): "), 120)
            if new:
                wave["wave_name"] = new
            w = wave["wave_params"]["weather"]
            generate_cover_svg(wave["wave_name"], w, [w] if w else [],
                               [t["title"] for t in wave["tracks"]],
                               f"{wave['wave_name']}|{datetime.now().isoformat()}",
                               COVERS_DIR / Path(wave["cover_file"]).name)
            print("Обложка обновлена:", wave["cover_file"])
        elif cmd == "s":
            if not wave["tracks"]:
                print("Нельзя сохранить пустую подборку: оставьте хотя бы один трек.")
                continue
            save_playlist_record(wave)
            print(f"Сохранено в {SAVED_FILE.name}"); return 0
        elif cmd == "q":
            print("Выход без сохранения."); return 0
        else:
            print("Неизвестная команда.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="MusicMAI: расширение «Моей волны»")
    ap.add_argument("--sandbox", action="store_true", help="интерактивная песочница")
    ap.add_argument("--list", action="store_true", help="показать сохранённые подборки")
    ap.add_argument("--query", default=None, help="текст / настроение")
    ap.add_argument("--weather", default="", help="погода: дождь, ясно, ночь, ...")
    ap.add_argument("--local", default="", help="слово из названия вашего локального файла")
    ap.add_argument("--media", default="", help="текстовое описание фото/видео")
    ap.add_argument("--city", default="", help="город: погода берётся из Open-Meteo (нужен интернет)")
    ap.add_argument("--name", default=None, help="название волны")
    ap.add_argument("--no-save", action="store_true", help="не сохранять результат")
    a = ap.parse_args(argv)

    if a.sandbox:
        return run_sandbox()
    if a.list:
        for i, r in enumerate(load_saved(), 1):
            print(f"{i}. {r.get('created_at', '?')} | {r.get('wave_name', '?')} | "
                  f"треков: {len(r.get('tracks', []))} | {r.get('cover_file', '')}")
        return 0
    if a.query is None and not (a.weather or a.local or a.media):  # демо-сценарий
        a.query, a.weather, a.local = "ночь, фокус и дорога под спокойный ритм", "дождь", "бас"
        a.media = "мокрый асфальт и огни фонарей"
    if a.city:
        import services
        try:
            lat, lon, _ = services.geocode(a.city)
            a.weather = services.fetch_weather(lat, lon)["weather"]
            print(f"Погода в {a.city}: {a.weather}", file=sys.stderr)
        except services.WeatherError as e:
            print(f"Погода не определена: {e}", file=sys.stderr)
    try:
        wave = build_wave(a.query or "", a.weather, a.local, a.media, a.name)
    except EmptyInputError as e:
        print(e); return 1
    print(json.dumps(wave, ensure_ascii=False, indent=2))
    if not a.no_save:
        save_playlist_record(wave)
        print(f"\nСохранено в {SAVED_FILE}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
