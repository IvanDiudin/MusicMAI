"""Translate independent observations into weighted, musical context."""
from functools import lru_cache
import math
import os
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import json

import numpy as np

ASSETS = Path(__file__).parent / "assets"
LABELS = {
 "dark":"мрачная атмосфера","cold":"холодно","melancholy":"меланхолия","night":"ночной контекст",
 "calm":"спокойствие","energetic":"энергия","ambient":"атмосферность","electronic":"электроника",
 "piano":"фортепиано","orchestral":"струнные / оркестр","rock":"рок","hiphop":"хип-хоп",
 "classical":"классика","metal":"тяжёлое звучание","folk":"акустика / фолк","jazz":"джаз","pop":"поп",
 "experimental":"экспериментальное звучание","soul":"соул","funk":"фанк","blues":"блюз","dance":"танцевальность",
 "lofi":"лоу-фай","drone":"дроун","punk":"панк / пост-панк","shoegaze":"шугейз","triphop":"трип-хоп",
 "downtempo":"даунтемпо","idm":"IDM","soundtrack":"саундтрек","spoken":"речь",
 "bright":"светлая атмосфера","warm":"тёплое настроение",
}
PROFILES = {
 "dark":"тревожное напряжение, тёмный силуэт, мрачный индустриальный город, heavy ominous shadow",
 "cold":"мороз, зимняя ночь, снег, ледяная отстранённость, winter and cold",
 "melancholy":"грусть, тоска, печаль, одиночество, bittersweet nostalgia and solitude",
 "night":"ночная прогулка, фонари, пустые улицы после заката, late night in a city",
 "calm":"нежный расслабленный тихий фон для чтения, медитация, отдых, peaceful mellow soft music",
 "energetic":"бодро, хочется двигаться, тренировка, динамичный драйв, upbeat workout",
 "ambient":"пространство, раствориться в звуке, атмосферные слои, immersive ambient soundscape",
 "electronic":"синтезаторы, цифровые текстуры, электронная музыка, synthesizer music",
 "piano":"мягкое фортепиано, piano solo","orchestral":"струнные, оркестр, violin and orchestra",
 "rock":"гитары и ударные, гитарный рок, rock band", "hiphop":"рэп, хип-хоп, речитатив над битом, rap beats",
 "classical":"классическая камерная музыка, барокко и фортепиано, classical music",
 "metal":"хэви-метал, тяжёлые риффы, distortion and metal guitars",
 "folk":"деревенский пейзаж, акустическая гитара и фолк, folk acoustic",
 "jazz":"джаз, импровизация, саксофон, бас и свинг, jazz improvisation",
 "pop":"поп, запоминающийся мелодичный припев, pop song",
 "experimental":"непривычные фактуры, странные тембры, эксперимент, glitch and avant-garde",
 "soul":"душевный соул и ритм-н-блюз, soul rhythm and blues",
 "funk":"фанк, синкопированный бас, groove and funk",
 "blues":"блюзовая гитара, блюз, blues guitar", "dance":"танец, вечеринка, клуб, dance rhythm",
 "lofi":"лоу-фай, кассетная текстура, помехи и мягкий бит, lo-fi beat",
 "drone":"дроун, монотонная протяжённая текстура, sustained drone",
 "punk":"панк, пост-панк, сухие гитары, punk and postpunk",
 "shoegaze":"шугейз, гитарная стена и реверб, shoegaze",
 "triphop":"трип-хоп, медленный хип-хоп и атмосферный бит, trip hop",
 "downtempo":"даунтемпо, приглушенный спокойный бит, downtempo",
 "idm":"IDM, сложный ломаный ритм, intelligent dance music",
 "soundtrack":"кинематографичный саундтрек, музыка сцены из фильма, film soundtrack",
 "bright":"светлая радостная прогулка, солнечный день, cheerful and bright",
 "warm":"тёплый уют, лето, солнце, warm summer day",
}
INTENTIONS = {
 "для учебы":("calm","ambient"),"для сна":("calm","ambient"),
 "фон для":("calm","ambient"),"перед сном":("calm","night"),
 "после заката":("night","ambient"),"пустые улицы":("night","melancholy"),
 "в большом городе":("night","electronic"),"в большом город":("night","electronic"),
 "не слишком агрессив":("calm",),"для танц":("dance","energetic"),
 "трениров":("energetic","dance"),"в дороге":("ambient",),
}
TARGETS = {
 "dark":{"brightness":720}, "cold":{"brightness":900,"energy":.34}, "melancholy":{"energy":.28},
 "night":{"brightness":850,"energy":.32}, "calm":{"energy":.22,"activity":.14},
 "energetic":{"energy":.78,"activity":.42}, "ambient":{"activity":.12}, "electronic":{"activity":.34},
 "drone":{"activity":.06},"dance":{"energy":.74,"activity":.43},"bright":{"brightness":2450,"energy":.58},
 "warm":{"brightness":1800,"energy":.53},"metal":{"energy":.84}, "lofi":{"energy":.34},
}
SOURCE_LABELS = {"audio":"Звучание","photo":"Фото","video":"Видео","weather":"Погода","text":"Текст"}


def model_session(name):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return ort.InferenceSession(str(ASSETS/name),sess_options=options,providers=["CPUExecutionProvider"])


@lru_cache(maxsize=1)
def semantic_model():
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(ASSETS/"tokenizer.json"))
    tok.enable_truncation(max_length=128)
    tok.enable_padding(pad_id=1,pad_token="<pad>")
    return tok,model_session("e5.onnx")


def embed(texts):
    tok,session = semantic_model()
    batch = tok.encode_batch(texts)
    ids = np.asarray([x.ids for x in batch],dtype=np.int64)
    mask = np.asarray([x.attention_mask for x in batch],dtype=np.int64)
    values = {"input_ids":ids, "attention_mask":mask, "token_type_ids":np.zeros_like(ids)}
    out = session.run(None,{x.name:values[x.name] for x in session.get_inputs()})[0]
    if out.ndim == 3:
        out = (out*mask[:,:,None]).sum(axis=1)/mask.sum(axis=1,keepdims=True)
    return out/np.maximum(np.linalg.norm(out,axis=-1,keepdims=True),1e-8)


@lru_cache(maxsize=1)
def concept_vectors():
    return embed(["passage: "+desc for desc in PROFILES.values()])


@lru_cache(maxsize=96)
def semantic_topics(query):
    if os.getenv("MUSICMAI_SEMANTIC","1") == "0":
        return {}
    if not (ASSETS/"e5.onnx").is_file() or not (ASSETS/"tokenizer.json").is_file():
        return {}
    vector = embed(["query: "+query])[0]
    scores = concept_vectors() @ vector
    baseline = float(np.median(scores))
    ranked = sorted(zip(PROFILES,scores),key=lambda p:-p[1])
    return {k:round(min(.68,(float(score)-baseline)*6),3) for k,score in ranked[:4]
            if score-baseline >= .027 and score >= .72}


def targets(tags):
    totals = {}
    weights = {}
    for key,score in tags.items():
        for feature,value in TARGETS.get(key,{}).items():
            totals[feature] = totals.get(feature,0)+value*score
            weights[feature] = weights.get(feature,0)+score
    return {k:totals[k]/weights[k] for k in totals if weights[k]>0}


def make(tags, summary, **extras):
    return {"tags":tags,"target":targets(tags),"summary":summary,**extras}


def text_context(prompt, direct, excluded):
    plain = prompt.lower().replace("ё","е")
    # Remove explicitly negative clauses from the semantic query. Hard exclusions
    # are handled independently by the ranker.
    cleaned = re.sub(r"\b(?:без|without|не надо)\s+[^,;.!?]+"," ",plain)
    associative = {}
    for phrase,related in INTENTIONS.items():
        if phrase in plain:
            for tag in related:
                associative[tag]=.7
    try:
        topics = semantic_topics(cleaned) if cleaned.strip() else {}
    except (OSError,ValueError,RuntimeError,ImportError):
        topics = {}
    tags = {**topics,**associative,**{tag:1.0 for tag in direct}}
    if "не слишком агрессив" in plain or "not too aggressive" in plain:
        tags["calm"] = .48
    tags = {k:v for k,v in tags.items() if k not in excluded}
    context = make(tags, "Распознаны музыкальные признаки" if tags else "Музыкальный контекст не распознан")
    if "не слишком агрессив" in plain or "not too aggressive" in plain:
        context["target"]["energy"] = min(.64,context["target"].get("energy",.64))
    return context


def number(value, lower, upper):
    if type(value) not in (int,float) or not math.isfinite(value) or not lower <= value <= upper:
        raise ValueError("Проверьте числовые параметры погоды.")
    return float(value)


def weather_context(body):
    temp = number(body.get("temperature"),-90,65)
    cloud = number(body.get("cloud"),0,100)
    wind = number(body.get("wind"),0,330)
    precipitation = body.get("precipitation","none")
    if precipitation not in ("none","rain","snow","storm") or type(body.get("night")) is not bool:
        raise ValueError("Укажите известные погодные условия.")
    mood = {}
    if body["night"]:
        mood.update(night=1.0,ambient=.65)
    elif cloud < 35:
        mood.update(bright=1.0,energetic=.65)
    if temp < 4:
        mood["cold"]=min(1,.6 + (4-temp)*.045)
    elif temp >= 22:
        mood["warm"]=min(1,.6+(temp-22)*.04)
    if cloud > 70:
        mood.update(dark=.62,melancholy=.63)
    if precipitation == "rain":
        mood.update(melancholy=1.0,calm=.65,ambient=.7)
    if precipitation == "snow":
        mood.update(cold=1.0,ambient=.85,calm=.62)
    if precipitation == "storm":
        mood.update(dark=.9,energetic=.92)
    if wind >= 25:
        mood["energetic"] = max(mood.get("energetic",0),min(.9,wind/65+.31))
    mood.setdefault("calm",.31)
    names = {"none":"без осадков","rain":"дождь","snow":"снег","storm":"гроза"}
    info = f"{temp:g} °C, {names[precipitation]}, облачность {cloud:g}%, ветер {wind:g} км/ч, {'ночь' if body['night'] else 'день'}"
    return make(mood,info)


def read_json(host,params):
    req=Request(host+"?"+urlencode(params),headers={"User-Agent":"MusicMAI academic weather client"})
    with urlopen(req,timeout=8) as response:
        return json.loads(response.read(400_000))


def live_weather(body, get=None):
    get = get or read_json
    city = body.get("city")
    if isinstance(city,str) and city.strip():
        result = get("https://geocoding-api.open-meteo.com/v1/search", {"name":city.strip()[:80],"language":"ru","count":1})
        if not result.get("results"):
            raise ValueError("Город не найден. Уточните название или задайте условия вручную.")
        place = result["results"][0]
        lat,lon=number(place["latitude"],-90,90),number(place["longitude"],-180,180)
        label = ", ".join(filter(None,(place["name"],place.get("country"))))
    else:
        lat,lon=round(number(body.get("lat"),-90,90),2),round(number(body.get("lon"),-180,180),2)
        label="Геолокация браузера"
    result = get("https://api.open-meteo.com/v1/forecast", {
      "latitude":lat,"longitude":lon,"timezone":"auto",
      "current":"temperature_2m,precipitation,rain,showers,snowfall,cloud_cover,wind_speed_10m,is_day,weather_code"})
    now=result["current"]
    code=now["weather_code"]
    kind=("storm" if code>=95 else "snow" if now["snowfall"]>0 or code in (71,73,75,77,85,86) else
          "rain" if now["rain"]+now["showers"]>0 or now["precipitation"]>0 or code in (51,53,55,56,57,61,63,65,66,67,80,81,82) else "none")
    data={"temperature":now["temperature_2m"],"cloud":now["cloud_cover"],"wind":now["wind_speed_10m"],
          "night":now["is_day"]==0,"precipitation":kind}
    return {**weather_context(data),"weather":data,"source":"Open-Meteo","place":label,"time":now["time"],
            "timezone":result.get("timezone","")}
