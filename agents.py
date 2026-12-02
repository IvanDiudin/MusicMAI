"""Агенты MusicMAI (концепт для Яндекс Музыки).

Волна по описанию момента:  ContextAgent → PickerAgent → ExplainerAgent → CoverAgent
Поиск похожего:             SeedAgent → ContextAgent → SimilarityAgent → ExplainerAgent → CoverAgent
Уточнение в диалоге:        DialogAgent (правила или языковая модель) → тот же конвейер.
Каждый шаг пишет строку в agents_trace: интерфейс показывает её как «что сделал ассистент».
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path

import app
import services
from app import EmptyInputError, clean_text, normalize_weather

SYNONYMS = {  # основа слова из реплики -> слова каталога
    "побега": "тренировка энергия", "пробеж": "тренировка энергия", "трениров": "тренировка энергия",
    "бег": "тренировка энергия", "бодр": "бодрость энергия", "учу": "учёба фокус", "учёб": "учёба фокус",
    "учеб": "учёба фокус", "сесси": "учёба фокус ночь", "экзамен": "учёба фокус", "работ": "работа фокус",
    "спокой": "спокойствие тишина", "расслаб": "спокойствие уют", "груст": "меланхолия одиночество",
    "уют": "уют тепло", "романт": "романтика", "танц": "драйв энергия", "дорог": "дорога",
    "лето": "лето радость", "гулят": "прогулка", "прогул": "прогулка", "засып": "сон спокойствие",
    "готов": "готовка уют", "вечеринк": "вечеринка радость",
    " еду": "дорога поездка", " еде": "дорога поездка", " езжу": "дорога поездка", " поездк": "дорога поездка",
    " в пути": "дорога поездка", " электричк": "дорога поездка", " метро": "дорога поездка",
}
DIALOG_MODS = [  # реплика уточнения -> добавляемый контекст
    (("бодрее", "энергичн", "быстрее", "поживее", "веселее", "громче"), "бодрость энергия быстрый темп"),
    (("спокойн", "тише", "медленн", "мягче", "расслаб"), "спокойствие тишина медленный темп"),
    (("грустн", "меланхол"), "меланхолия одиночество"),
]
UP = ("бодрее", "бодр", "энергичн", "быстрее", "быстр", "поживее", "веселее", "громче", "драйв", "трениров", "побега")
DOWN = ("спокойн", "тише", "тихо", "медленн", "мягче", "расслаб", "уют", "засып", "тишин")
NEG_RE = re.compile(r"(?:\bбез|\bубери|\bисключи|\bкроме|\bне надо|\bне хочу)\s+([\w-]+)", re.I)
MORE_WORDS = ("ещё", "еще", "добавь", "больше", "побольше")
REMOVE_NUM_RE = re.compile(r"(?:убери|удали)\s+(?:трек\s*)?(?:№\s*)?(\d+)", re.I)
EXPLAIN_RE = re.compile(r"(?:почему|объясни|чем похож|расскажи про)\D{0,14}(\d+)", re.I)
ENERGY_LABEL = {1: "очень спокойно", 2: "спокойно", 3: "ровно", 4: "бодро", 5: "энергично"}
GENRE_ALIASES = {  # теги mp3 и английские названия -> жанры каталога
    "hip-hop": "хип-хоп", "hip hop": "хип-хоп", "hiphop": "хип-хоп", "rap": "хип-хоп", "рэп": "хип-хоп",
    "рэп-": "хип-хоп", "хип-хоп": "хип-хоп", "indie": "инди", "инди": "инди", "alternative": "инди",
    "electronic": "электроника", "electro": "электроника", "электрон": "электроника", "edm": "электроника",
    "dance": "танцевальная", "танц": "танцевальная", "pop": "поп", "поп": "поп", "rock": "рок", "рок": "рок",
    "jazz": "джаз", "джаз": "джаз", "classic": "нео-классика", "классик": "нео-классика", "piano": "нео-классика",
    "lo-fi": "лоу-фай", "lofi": "лоу-фай", "лоу-фай": "лоу-фай", "ambient": "эмбиент", "эмбиент": "эмбиент",
    "folk": "фолк", "acoustic": "фолк", "фолк": "фолк", "r&b": "r&b", "rnb": "r&b", "soul": "r&b",
    "synthwave": "синтвейв", "synth": "синтвейв", "синтвейв": "синтвейв", "post-punk": "пост-панк",
    "punk": "пост-панк", "пост-панк": "пост-панк",
}


CATALOG_VERSION = 2  # сохранённые волны без этого поля сделаны на прежнем каталоге (23 трека)


class UnknownTrack(ValueError):
    pass


def guess_genre(text: str) -> str:
    low = (text or "").lower()
    return next((v for k, v in GENRE_ALIASES.items() if k in low), "")


# ---------------------------------------------------------------- вспомогательное
def _stem(w: str) -> str:
    return w if len(w) <= 4 else w[:max(4, len(w) - 2)]


def _same(a: str, b: str) -> bool:
    a, b = a.lower(), b.lower()
    return a.startswith(_stem(b)) or b.startswith(_stem(a))


def split_negation(text: str):
    """Делит реплику на позитивную часть и список исключений («без хип-хопа», «убери инди»).
    «без слов» — жанр, а не исключение."""
    text = clean_text(text)
    negs = []

    def repl(m):
        word = m.group(1).lower()
        if m.group(0).lower().startswith("без") and word == "слов":
            return m.group(0)
        if not word.isdigit():
            negs.append(word)
        return " "

    return clean_text(NEG_RE.sub(repl, text)), negs


def _words(text: str) -> list[str]:
    return re.findall(r"[\w-]+", text.lower())


def _hit(term: str, text: str, words: list[str]) -> bool:
    term = term.lower()
    if " " in term:
        return term in text
    return term in text or any(_same(w, term) for w in words if len(w) >= 3)


def _expand(text: str) -> str:
    low = " " + text.lower()  # пробел впереди: ключи с пробелом ловят только начало слова
    return " ".join([text] + [add for k, add in SYNONYMS.items() if k in low])


def _int(v, default, lo, hi):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _pool(t: dict) -> list[str]:
    return [*t.get("moods", []), *t.get("tags", []), *t.get("contexts", []), *t.get("vibes", []),
            *([t["genre"]] if t.get("genre") else [])]


def all_tracks() -> list[dict]:
    return app.load_tracks() + app.scan_local_files()


def find_track(tid) -> dict:
    for t in all_tracks():
        if t.get("id") == tid:
            return t
    raise UnknownTrack("Трек не найден: выберите трек из каталога или «Моей музыки».")


def _pick(t: dict, score: float, why: list, **extra) -> dict:
    return {"id": t.get("id"), "title": t.get("title", "Без названия"),
            "artist": t.get("artist", "Неизвестный исполнитель"), "score": round(score, 1),
            "why": " · ".join(why), "local": bool(t.get("local")), "file": t.get("file"),
            "genre": t.get("genre", ""), "energy": t.get("energy"), "tempo": t.get("tempo"), **extra}


def _cover(name, weather, picks, req_cover, trace):
    cover_name = Path(str(req_cover or "")).name
    if not re.fullmatch(r"[\w.-]+\.svg", cover_name):
        cover_name = "wave_" + hashlib.sha256(f"{name}|{datetime.now().isoformat()}".encode()).hexdigest()[:10] + ".svg"
    app.generate_cover_svg(title=name, weather=weather, tags=[weather] if weather else [],
                           track_titles=[p["title"] for p in picks],
                           seed_key=f"{name}|{weather}|{','.join(p['title'] for p in picks)}",
                           out_path=app.COVERS_DIR / cover_name)
    trace.append("CoverAgent: нарисована обложка волны")
    return str(Path("covers") / cover_name)


# ---------------------------------------------------------------- волна по описанию момента
def run_pipeline(req: dict) -> dict:
    if req.get("seed_id"):
        return similar_pipeline(req)
    trace = []
    query = clean_text(req.get("query"))
    weather = normalize_weather(req.get("weather"))
    local_hint, media_hint = clean_text(req.get("local_hint")), clean_text(req.get("media_hint"))
    kws = [clean_text(k, 40) for k in (req.get("media_keywords") or []) if isinstance(k, str)][:12]
    if not (query or weather or local_hint or media_hint or kws):
        raise EmptyInputError(
            "Пустой запрос: укажите текст/настроение, погоду, локальный файл или описание фото/видео.")
    # ---- ContextAgent
    positive, negs = split_negation(query)
    negs = list(dict.fromkeys(negs + [clean_text(x, 40).lower() for x in (req.get("refinements") or [])
                                       if isinstance(x, str) and x.strip()]))
    context = _expand(" ".join([positive, local_hint, media_hint] + kws)).lower()
    words = _words(context)
    want_up, want_down = any(k in context for k in UP), any(k in context for k in DOWN)
    trace.append(f"ContextAgent: погода «{weather or '—'}», слов с фото/видео: {len(kws)}, "
                 f"исключений: {len(negs)}, мой файл: «{local_hint or '—'}»")

    # ---- PickerAgent
    limit = _int(req.get("limit"), 5, 1, 20)
    exclude = {x for x in (req.get("exclude_ids") or []) if isinstance(x, str)}
    local_words = [w for w in _words(local_hint) if len(w) >= 3]
    scored = []
    for t in all_tracks():
        if t.get("id") in exclude:
            continue
        if any(_same(n, p) or p.lower() in n for n in negs for p in _pool(t) if len(n) >= 3):
            continue
        score, why, grp = 0.0, [], {}
        for key, label, w in (("moods", "настроение", 2), ("contexts", "ситуация", 2), ("vibes", "вайб", 1.5),
                              ("tags", "звучание", 1.5)):
            for m in t.get(key, []):
                if _hit(m, context, words):
                    score += w; grp.setdefault(label, []).append(m)
        why = [f"{k}: {', '.join(v)}" for k, v in grp.items()]
        if t.get("genre") and _hit(t["genre"], context, words):
            score += 2.5; why.append(f"жанр: {t['genre']}")
        if t.get("lang") and _hit(t["lang"], context, words):
            score += 1.5; why.append(f"формат: {t['lang']}")
        if weather and weather in [normalize_weather(w) for w in t.get("weather", [])]:
            score += 3; why.append(f"погода: {weather}")
        e = t.get("energy")
        if e and want_up and not want_down and e >= 4:
            score += 1; why.append("энергия: бодро")
        if e and want_down and not want_up and e <= 2:
            score += 1; why.append("энергия: спокойно")
        if t.get("local"):
            name = f"{t.get('file', '')} {t.get('title', '')}".lower()
            if any(w in name for w in local_words):
                score += 3; why.append("совпадение с вашим файлом")
            if weather and weather in name:
                score += 3; why.append(f"погода в названии файла: {weather}")
        if score == 0:
            score, why = 1, ["подобрано под общий контекст волны"]
        scored.append((score, t, why))
    scored.sort(key=lambda x: (-x[0], str(x[1].get("id"))))
    picks = [_pick(t, s, w) for s, t, w in scored[:limit]]
    n_local = sum(p["local"] for p in picks)
    trace.append(f"PickerAgent: просмотрел {len(scored)} треков (каталог и «Моя музыка»), выбрал {len(picks)}, "
                 f"своих: {n_local}")

    # ---- ExplainerAgent
    summary = f"{weather or 'без погоды'} · {positive[:60] or 'без текста'} · {len(picks)} треков"
    trace.append("ExplainerAgent: к каждому треку добавлено объяснение «почему он здесь»")
    # ---- CoverAgent
    name = clean_text(req.get("wave_name"), 120) or positive[:60] or query[:60] or "Вечерняя волна"
    cover = _cover(name, weather, picks, req.get("cover_file"), trace)
    return {"wave_name": name,
            "wave_params": {"query": query, "weather": weather, "local_hint": local_hint, "media_hint": media_hint},
            "tracks": picks, "cover_file": cover, "summary": summary, "keywords": kws,
            "exclude_ids": sorted(exclude), "limit": limit, "refinements": negs, "agents_trace": trace,
            "catalog_version": CATALOG_VERSION}


# ---------------------------------------------------------------- «Найти похожее»
def _shift_from_text(low: str) -> int:
    big = 2 if any(k in low for k in ("намного", "гораздо", "значительно")) else 1
    up, down = any(k in low for k in UP), any(k in low for k in DOWN)
    return big if up and not down else -big if down and not up else 0


def _lang_pref(low: str) -> str:
    if "без слов" in low or "инструментал" in low:
        return "инструментал"
    if "по-русски" in low or "на русском" in low or "русск" in low:
        return "русский"
    if "по-английски" in low or "на английском" in low or "английск" in low:
        return "английский"
    return ""


def _similarity(seed: dict, t: dict, target_e: int, lang_pref: str, extra: str, words: list[str]):
    score, why = 0.0, []

    def common(key, w, cap, label):
        nonlocal score
        c = [x for x in t.get(key, []) if x in set(seed.get(key, []))][:cap]
        if c:
            score += w * len(c); why.append(f"{label}: {', '.join(c)}")

    if seed.get("genre") and t.get("genre") == seed["genre"]:
        score += 3; why.append(f"тот же жанр: {seed['genre']}")
    common("moods", 2, 3, "общее настроение")
    common("contexts", 1.5, 2, "та же ситуация")
    common("vibes", 1.5, 2, "похожий вайб")
    common("tags", 1, 2, "похожее звучание")
    common("weather", 1, 2, "подходит под погоду")
    e = t.get("energy")
    if e:
        d = abs(e - target_e)
        score += 2 - d if d <= 2 else -1
        if d <= 1:
            why.append(f"энергия {e} из 5 ({ENERGY_LABEL[e]})")
    if seed.get("tempo") and t.get("tempo") and abs(seed["tempo"] - t["tempo"]) <= 12:
        score += 1; why.append(f"близкий темп (≈{t['tempo']} уд/мин)")
    if lang_pref:
        if t.get("lang") == lang_pref:
            score += 2; why.append(f"как просили: {lang_pref}")
    elif seed.get("lang") and t.get("lang") == seed["lang"]:
        score += 1; why.append(f"тот же формат: {seed['lang']}")
    if extra:
        for term in _pool(t):
            if _hit(term, extra, words):
                score += 2; why.append(f"по вашему уточнению: {term}")
    return score, why


def similar_pipeline(req: dict) -> dict:
    trace = []
    # ---- SeedAgent
    seed = dict(find_track(req.get("seed_id")))
    if not seed.get("genre"):
        seed["genre"] = guess_genre(" ".join([seed.get("title", ""), *seed.get("tags", [])]))
    seed_e = seed.get("energy") or 3
    thin = not (seed.get("moods") or seed.get("genre") or seed.get("energy"))
    trace.append(f"SeedAgent: взял «{seed['title']}» — {seed.get('artist', '')}; жанр: {seed.get('genre') or 'не указан'}, "
                 f"энергия: {seed.get('energy') or 'не указана'}, настроение: {', '.join(seed.get('moods', [])) or '—'}"
                 + ("; данных мало — уточните жанр и настроение в «Моей музыке»" if thin else ""))
    # ---- ContextAgent (уточнение вроде «но спокойнее, без хип-хопа»)
    adjust = clean_text(req.get("query"))
    positive, negs = split_negation(adjust)
    negs = list(dict.fromkeys(negs + [clean_text(x, 40).lower() for x in (req.get("refinements") or [])
                                       if isinstance(x, str) and x.strip()]))
    low = positive.lower()
    shift = _int(req.get("shift"), 0, -3, 3) if "shift" in req and req["shift"] is not None else _shift_from_text(low)
    target_e = max(1, min(5, seed_e + shift))
    lang_pref = _lang_pref(low)
    extra = _expand(positive).lower()
    words = _words(extra)
    trace.append(f"ContextAgent: уточнение «{adjust or '—'}» → сдвиг энергии {shift:+d} (цель {target_e} из 5), "
                 f"язык/формат: {lang_pref or 'как у исходного'}, исключений: {len(negs)}")
    # ---- SimilarityAgent
    limit = _int(req.get("limit"), 6, 1, 20)
    exclude = {x for x in (req.get("exclude_ids") or []) if isinstance(x, str)} | {seed["id"]}
    scored = []
    for t in all_tracks():
        if t.get("id") in exclude:
            continue
        if any(_same(n, p) or p.lower() in n for n in negs for p in _pool(t) if len(n) >= 3):
            continue
        s, why = _similarity(seed, t, target_e, lang_pref, extra, words)
        if why or s > 0:
            scored.append((s, t, why))
    scored.sort(key=lambda x: (-x[0], str(x[1].get("id"))))
    top = scored[:limit]
    best = max([s for s, _, _ in top] + [1])
    picks = [_pick(t, s, w or ["слабое совпадение"], match=max(1, min(99, round(100 * s / max(best, 14)))))
             for s, t, w in top]
    trace.append(f"SimilarityAgent: сравнил «{seed['title']}» с {len(scored)} треками по жанру, настроению, ситуации, "
                 f"вайбу, звучанию, энергии и темпу; выбрал {len(picks)}")
    trace.append("ExplainerAgent: для каждого трека записано, чем он похож на исходный")
    name = clean_text(req.get("wave_name"), 120) or clean_text(f"Похоже на «{seed['title']}»", 120)
    cover = _cover(name, "", picks, req.get("cover_file"), trace)
    return {"wave_name": name,
            "wave_params": {"query": adjust, "weather": "", "local_hint": "", "media_hint": "",
                            "seed_id": seed["id"], "shift": shift},
            "seed": {"id": seed["id"], "title": seed["title"], "artist": seed.get("artist", "")},
            "tracks": picks, "cover_file": cover, "limit": limit, "keywords": [],
            "summary": f"Похоже на «{seed['title']}»" + (f" · {adjust}" if adjust else "") + f" · {len(picks)} треков",
            "exclude_ids": sorted(exclude - {seed["id"]}), "refinements": negs, "agents_trace": trace,
            "catalog_version": CATALOG_VERSION}


# ---------------------------------------------------------------- диалог
def dialog_agent(wave: dict, message: str):
    """Уточнение подборки репликой. Возвращает (ответ, новая волна). В волне может быть action='save'."""
    msg = clean_text(message)
    if not msg:
        raise EmptyInputError("Напишите, что изменить: например «спокойнее, убери 1, добавь ещё» или «почему 2?».")
    low = msg.lower()
    tracks = wave.get("tracks", [])
    note = (wave.get("agents_trace") or [])[-6:]
    m = EXPLAIN_RE.search(low)
    if m:  # «почему 2?»
        i = int(m.group(1))
        if 1 <= i <= len(tracks):
            t = tracks[i - 1]
            tail = f" Совпадение с исходным треком: {t['match']}%." if t.get("match") else ""
            new = {**wave, "agents_trace": note + [f"DialogAgent: объяснил выбор трека №{i}"]}
            return f"№{i} «{t['title']}» — {t['artist']}: {t['why']}.{tail}", new
        return f"Нет трека №{i}: в волне {len(tracks)} треков.", wave
    if re.search(r"\bсохрани", low):
        return "Сохраняю волну в «Сохранённое».", {**wave, "action": "save",
                                                  "agents_trace": note + ["DialogAgent: команда «сохрани»"]}
    clean, negs = split_negation(msg)
    add = " ".join(a for keys, a in DIALOG_MODS if any(k in low for k in keys))
    more = any(w in low for w in MORE_WORDS)
    reply_head, mode = "Реплику разобрал по правилам (без ключа ИИ)", "правила"
    data = services.llm_interpret(msg, wave.get("summary", "")) if services.llm_enabled() else None
    if data:
        add = clean_text(data.get("add_context")) or add
        negs += [clean_text(x, 40).lower() for x in (data.get("remove") or []) if isinstance(x, str)]
        more = more or bool(data.get("more"))
        reply_head, mode = "Реплику разобрала языковая модель: " + clean_text(data.get("reply"), 300), "модель"
    lp = _lang_pref(low)
    if lp:
        add = f"{add} {lp}".strip()
    exclude = list(wave.get("exclude_ids") or [])
    removed = []
    for mm in REMOVE_NUM_RE.finditer(low):
        i = int(mm.group(1))
        if 1 <= i <= len(tracks):
            exclude.append(tracks[i - 1]["id"]); removed.append(i)
    params = dict(wave.get("wave_params") or {})
    limit = _int(wave.get("limit"), len(tracks) or 5, 1, 20) + (3 if more else 0)
    if not (add or negs or more or removed):
        add = clean  # неизвестная команда: считаем уточнение дополнительным контекстом
    common = {"refinements": (wave.get("refinements") or []) + negs, "exclude_ids": exclude, "limit": limit,
              "wave_name": wave.get("wave_name"), "cover_file": wave.get("cover_file")}
    if params.get("seed_id"):
        shift = _int(params.get("shift"), 0, -3, 3) + _shift_from_text(low)
        new = run_pipeline({**params, **common, "shift": max(-3, min(3, shift)),
                            "query": clean_text(f"{params.get('query', '')} {add}")})
    else:
        new = run_pipeline({**params, **common, "media_keywords": wave.get("keywords"),
                            "query": clean_text(f"{params.get('query', '')} {add}")})
    new["agents_trace"] = note[-3:] + [f"DialogAgent ({mode}): +контекст «{add or '—'}», исключить: "
                                       f"{', '.join(negs) or '—'}, убрано: {removed or '—'}, лимит {limit}"] + new["agents_trace"]
    bits = [f"добавил контекст «{add}»" if add else "", f"исключил: {', '.join(negs)}" if negs else "",
            f"убрал трек №{', №'.join(map(str, removed))}" if removed else "", f"показываю {len(new['tracks'])} треков"]
    return f"{reply_head}. Что сделал: {'; '.join(b for b in bits if b)}.", new
