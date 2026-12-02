"""Сервисы MusicMAI: теги аудиофайлов (ID3), погода и геокодинг (Open-Meteo),
анализ изображения/кадра по цветовым признакам, необязательная языковая модель."""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request

# ---------------------------------------------------------------- ID3 (mp3)
def _decode(enc: int, raw: bytes) -> str:
    codec = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(enc, "latin-1")
    try:
        s = raw.decode(codec)
    except UnicodeDecodeError:
        s = raw.decode("latin-1", "replace")
    return s.replace("\x00", "").strip()


def _synchsafe(b: bytes) -> int:
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def parse_id3(head: bytes, tail: bytes = b"") -> dict:
    """Достаёт title/artist/album/genre из ID3v2 (начало файла) и ID3v1 (конец файла).
    Читает только метаданные; звук не обрабатывается и не сохраняется."""
    out: dict = {}
    if head[:3] == b"ID3" and len(head) >= 10:
        ver = head[3]
        end = min(len(head), 10 + _synchsafe(head[6:10]))
        pos = 10
        names = {b"TIT2": "title", b"TPE1": "artist", b"TALB": "album", b"TCON": "genre"}
        while pos + 10 <= end:
            fid = head[pos:pos + 4]
            if not fid.strip(b"\x00"):
                break
            fsz = _synchsafe(head[pos + 4:pos + 8]) if ver == 4 else int.from_bytes(head[pos + 4:pos + 8], "big")
            if fsz <= 0:
                break
            body = head[pos + 10:pos + 10 + fsz]
            if fid in names and body:
                out[names[fid]] = _decode(body[0], body[1:])
            pos += 10 + fsz
    if len(tail) >= 128 and tail[-128:-125] == b"TAG":
        t = tail[-128:]
        for key, sl in (("title", slice(3, 33)), ("artist", slice(33, 63)), ("album", slice(63, 93))):
            val = t[sl].split(b"\x00")[0].decode("latin-1", "replace").strip()
            if val:
                out.setdefault(key, val)
    return {k: v[:120] for k, v in out.items() if v}


# ---------------------------------------------------------------- Погода
class WeatherError(RuntimeError):
    pass


def _get_json(url: str, timeout: int = 8, headers: dict | None = None) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "MusicMAI-student-project/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wmo_to_weather(code: int, is_day: int = 1, wind_kmh: float = 0.0) -> str:
    """Код погоды WMO -> словарь MusicMAI (дождь, снег, туман, ясно, пасмурно, ночь, ветер)."""
    if code in (45, 48):
        w = "туман"
    elif 51 <= code <= 67 or 80 <= code <= 82 or 95 <= code <= 99:
        w = "дождь"
    elif 71 <= code <= 77 or code in (85, 86):
        w = "снег"
    elif code in (2, 3):
        w = "пасмурно"
    else:
        w = "ясно"
    if w in ("ясно", "пасмурно") and wind_kmh >= 35:
        return "ветер"
    if w in ("ясно", "пасмурно") and not is_day:
        return "ночь"
    return w


def yandex_to_weather(condition: str, daytime: str = "d", wind_ms: float = 0.0) -> str:
    """Код погоды Яндекса (clear, light-rain, wet-snow, ...) -> словарь MusicMAI."""
    c = (condition or "").lower()
    if "snow" in c or "sleet" in c:
        w = "снег"
    elif any(k in c for k in ("rain", "shower", "thunderstorm", "hail")):
        w = "дождь"
    elif c in ("overcast", "cloudy"):
        w = "пасмурно"
    else:
        w = "ясно"
    if w in ("ясно", "пасмурно") and wind_ms >= 10:
        return "ветер"
    if w in ("ясно", "пасмурно") and daytime == "n":
        return "ночь"
    return w


def fetch_weather_yandex(lat: float, lon: float, key: str, getter=None) -> dict:
    """Яндекс Погода: бесплатный тариф «Тестовый» (ключ в заголовке X-Yandex-Weather-Key).
    Запрос идёт с сервера: из браузера API Яндекса не вызывается. Пробуем v2, затем v1."""
    last = None
    for ver in ("v2", "v1"):
        url = f"https://api.weather.yandex.ru/{ver}/forecast?lat={lat:.4f}&lon={lon:.4f}&limit=1&hours=false"
        try:
            d = (getter or (lambda u: _get_json(u, headers={"X-Yandex-Weather-Key": key})))(url)
            fact = d["fact"]
            return {"weather": yandex_to_weather(fact.get("condition"), fact.get("daytime", "d"),
                                                 float(fact.get("wind_speed") or 0)),
                    "temperature": fact.get("temp"), "source": "Яндекс Погода"}
        except Exception as e:  # noqa: BLE001
            last = e
    raise WeatherError(f"Яндекс Погода недоступна: {type(last).__name__}")


def fetch_weather(lat: float, lon: float, getter=None, ygetter=None) -> dict:
    """Текущая погода по координатам. Если задан YANDEX_WEATHER_KEY, сначала Яндекс Погода,
    при любой ошибке запасной вариант Open-Meteo (без ключа)."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        raise WeatherError("Некорректные координаты.")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise WeatherError("Координаты вне допустимого диапазона.")
    key = os.environ.get("YANDEX_WEATHER_KEY", "").strip()
    if key:
        try:
            return fetch_weather_yandex(lat, lon, key, ygetter)
        except WeatherError:
            pass
    url = ("https://api.open-meteo.com/v1/forecast?latitude=%.4f&longitude=%.4f"
           "&current=temperature_2m,weather_code,is_day,wind_speed_10m&timezone=auto" % (lat, lon))
    try:
        cur = (getter or _get_json)(url)["current"]
        return {"weather": wmo_to_weather(int(cur["weather_code"]), int(cur.get("is_day", 1)),
                                          float(cur.get("wind_speed_10m", 0))),
                "temperature": cur.get("temperature_2m"), "source": "Open-Meteo"}
    except WeatherError:
        raise
    except Exception:
        raise WeatherError("Не удалось получить погоду (нет сети или сервис недоступен). Выберите погоду вручную.")


def weather_source() -> str:
    return "Яндекс Погода (запасной: Open-Meteo)" if os.environ.get("YANDEX_WEATHER_KEY", "").strip() else "Open-Meteo"


def geocode(city: str, getter=None) -> tuple:
    city = re.sub(r"\s+", " ", (city or "")).strip()[:80]
    if not city:
        raise WeatherError("Введите название города.")
    url = "https://geocoding-api.open-meteo.com/v1/search?name=%s&count=1&language=ru" % urllib.parse.quote(city)
    try:
        res = (getter or _get_json)(url).get("results") or []
    except Exception:
        raise WeatherError("Не удалось найти город (нет сети). Выберите погоду вручную.")
    if not res:
        raise WeatherError("Город не найден.")
    return res[0]["latitude"], res[0]["longitude"], res[0].get("name", city)


# ---------------------------------------------------------------- Фото / видео
def _num(v, lo, hi, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def media_keywords(features: dict) -> dict:
    """Цветовые признаки изображения/кадра -> ключевые слова настроения.
    Это НЕ распознавание объектов: используются только яркость, тёплость и насыщенность."""
    b = _num(features.get("brightness"), 0, 1, 0.5)
    s = _num(features.get("saturation"), 0, 1, 0.3)
    w = _num(features.get("warmth"), -1, 1, 0.0)
    kw, desc = [], []
    if b < 0.30:
        kw += ["ночь", "тишина", "атмосфера"]; desc.append("тёмное")
    elif b > 0.65:
        kw += ["утро", "ясность", "бодрость"]; desc.append("светлое")
    else:
        kw += ["вечер"]; desc.append("со средней яркостью")
    if w > 0.12:
        kw += ["тепло", "уют"]; desc.append("тёплое")
    elif w < -0.12:
        kw += ["холодный тон", "одиночество"]; desc.append("холодное")
    if s > 0.5:
        kw += ["энергия", "драйв"]; desc.append("насыщенное")
    elif s < 0.15:
        kw += ["меланхолия"]; desc.append("приглушённое")
    return {"keywords": list(dict.fromkeys(kw)), "description": ", ".join(desc) + " изображение"}


# ---------------------------------------------------------------- Языковая модель (необязательно)
# Работает с любым OpenAI-совместимым провайдером. Бесплатные варианты:
#   локально: Ollama   MUSICMAI_LLM_URL=http://localhost:11434/v1/chat/completions   (ключ не нужен)
#   облако:   Gemini   MUSICMAI_LLM_URL=https://generativelanguage.googleapis.com/v1beta/openai/chat/completions + ключ
def _llm_url() -> str:
    return os.environ.get("MUSICMAI_LLM_URL", "").strip()


def _is_local(url: str) -> bool:
    return (urllib.parse.urlparse(url).hostname or "") in ("localhost", "127.0.0.1", "::1")


def llm_enabled() -> bool:
    url = _llm_url()
    return bool(url and (os.environ.get("MUSICMAI_LLM_KEY") or _is_local(url)))


def llm_label() -> str:
    url = _llm_url()
    return "локальная модель на этом компьютере" if _is_local(url) else (urllib.parse.urlparse(url).hostname or "")


def vision_enabled() -> bool:
    return llm_enabled() and os.environ.get("MUSICMAI_VISION", "1") != "0"


def _chat(messages: list, model: str | None = None, timeout: int = 30) -> str:
    headers = {"Content-Type": "application/json"}
    if os.environ.get("MUSICMAI_LLM_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["MUSICMAI_LLM_KEY"]
    body = json.dumps({"model": model or os.environ.get("MUSICMAI_LLM_MODEL", "gpt-4o-mini"),
                       "temperature": 0.2, "messages": messages}).encode()
    req = urllib.request.Request(_llm_url(), data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())["choices"][0]["message"]["content"]


def _parse_json(text: str):
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0) if m else text)
    return data if isinstance(data, dict) else None


def llm_interpret(message: str, summary: str):
    """Просит языковую модель разобрать реплику. Возвращает dict или None;
    при любой ошибке сервис продолжает работать по правилам."""
    if not llm_enabled():
        return None
    system = ("Ты ассистент музыкального сервиса. Пользователь уточняет подборку. Верни ТОЛЬКО JSON: "
              '{"reply": "1-2 предложения по-русски", "add_context": "ключевые слова настроения/жанра", '
              '"remove": ["слова, которые нужно исключить"], "more": false}')
    try:
        return _parse_json(_chat([{"role": "system", "content": system},
                                  {"role": "user", "content": f"Подборка: {summary}\nРеплика: {message}"}], timeout=20))
    except Exception:
        return None


def vision_describe(image_b64: str, mime: str, vocab: list | None = None) -> dict:
    """Модель с поддержкой изображений описывает сцену и настроение кадра.
    Кадр уже уменьшен в браузере; уходит только настроенному провайдеру (для Ollama он остаётся на компьютере)."""
    if mime not in ("image/jpeg", "image/png", "image/webp"):
        raise ValueError("Поддерживаются JPEG, PNG и WebP.")
    system = ("Ты помощник музыкального сервиса. Посмотри на кадр и опиши сцену и настроение для подбора музыки. "
              'Верни ТОЛЬКО JSON: {"description": "одно предложение по-русски", "keywords": ["до 8 слов настроения, '
              'ситуации, погоды"]}. Слова по возможности из списка: ' + ", ".join((vocab or [])[:80]))
    data = _parse_json(_chat([
        {"role": "system", "content": system},
        {"role": "user", "content": [{"type": "text", "text": "Опиши кадр."},
                                     {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}"}}]}],
        model=os.environ.get("MUSICMAI_VISION_MODEL") or None, timeout=90)) or {}
    kws = [re.sub(r"\s+", " ", str(k)).strip().lower()[:40] for k in (data.get("keywords") or []) if str(k).strip()][:12]
    if not kws:
        raise ValueError("модель не вернула ключевых слов")
    return {"keywords": list(dict.fromkeys(kws)), "description": re.sub(r"\s+", " ", str(data.get("description") or "")).strip()[:200] or "сцена распознана моделью"}
