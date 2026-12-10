"""Combine independently measured sound and explicitly recognized preferences."""
from dataclasses import dataclass
import json
from pathlib import Path
from functools import lru_cache
import math
import re
import numpy as np

from contextual import LABELS, SOURCE_LABELS, text_context

from analysis_audio import similarity

INDEX = Path(__file__).parent / "data" / "recordings.json"
TERMS = {
    "dark": ("мрач", "тёмн", "темн", "dark", "ominous"),
    "cold": ("холод", "зим", "снег", "winter", "cold"),
    "melancholy": ("меланхол", "груст", "одиноч", "печал", "тоск", "melanchol", "sad"),
    "night": ("ноч", "night"),
    "calm": ("спокой", "тих", "медлен", "calm", "soft", "peaceful"),
    "energetic": ("бодр", "драйв", "быстр", "энергич", "energetic", "upbeat"),
    "ambient": ("атмосфер", "эмбиент", "ambient", "atmospheric"),
    "electronic": ("электрон", "синт", "electronic", "synth"),
    "piano": ("пианино", "фортепиано", "piano"),
    "orchestral": ("оркестр", "струн", "orchestr", "strings"),
    "rock": ("рок", "rock", "industrial"),
    "hiphop": ("хип-хоп", "рэп", "hip hop", "hiphop", "rap"),
}
TERMS.update({
 "jazz":("джаз","jazz"),"funk":("фанк","funk"),"soul":("соул","soul","r&b"),"metal":("метал","metal"),
 "classical":("классич","неокласс","classical"),"folk":("фолк","акустич","folk","acoustic"),
 "pop":("поп","pop"),"experimental":("эксперимент","experimental","glitch"),"idm":("idm",),
 "lofi":("лоу-фай","lo-fi","lofi"),
 "triphop":("трип-хоп","trip-hop","trip hop"),"downtempo":("даунтемпо","downtempo"),
 "drone":("дроун","drone"),"dance":("танц","dance"),"punk":("панк","punk","пост-панк"),
 "shoegaze":("шугейз","shoegaze"),"soundtrack":("саундтрек","soundtrack"),
 "bright":("солнеч","светл","радост","bright"),"warm":("уют","тепл","летн","warm"),
 "blues":("блюз","blues"),
})



def preferences(text):
    positive, excluded = set(), set()
    chunks = re.split(r"[,.;!?]|\bно\b", text.lower().replace("ё", "е"))
    voice = None
    for clause in chunks:
        match = re.search(r"\b(?:без|не надо|no|without)\s+(\S+)", clause)
        for tag, stems in TERMS.items():
            for stem in stems:
                stem = stem.replace("ё", "е")
                if match and match[1].startswith(stem):
                    excluded.add(tag)
                elif re.search(r"\b" + re.escape(stem), clause):
                    positive.add(tag)
        if re.search(r"\b(?:без\s+(?:слов|вокал)|инструменталь|instrumental|no vocals)", clause):
            voice = "instrumental"
        elif re.search(r"\b(?:с\s+вокал|с\s+пением|with vocals|вокал)", clause):
            voice = "vocal"
    return positive - excluded, excluded, voice


@lru_cache(maxsize=3)
def read_index(path, change):
    return json.loads(path.read_text(encoding="utf-8"))["tracks"]


def catalog():
    rows=[]
    for path in (INDEX,INDEX.with_name("recordings-fma.json")):
        if path.is_file():
            rows.extend(read_index(path,path.stat().st_mtime_ns))
    return rows


def unique_tracks(tracks):
    seen_ids, seen_names, seen_audio = set(), set(), set()
    for track in tracks:
        display = lambda key: re.sub(r"[^\w]+"," ",track[key].casefold()).strip()
        name=(display("artist"),display("title"))
        fingerprint=track.get("audio_sha256") or track.get("preview_sha256")
        if track["id"] in seen_ids or name in seen_names or (fingerprint and fingerprint in seen_audio):
            continue
        seen_ids.add(track["id"])
        seen_names.add(name)
        if fingerprint:
            seen_audio.add(fingerprint)
        yield track


def embed_center(tracks):
    vectors=[t["features"]["embedding"] for t in tracks if t["features"].get("embedding")]
    return np.mean(vectors,axis=0) if vectors else None


def unit(features,center):
    if center is None or not features.get("embedding"):
        return None
    diff=np.asarray(features["embedding"])-center
    return diff/max(float(np.linalg.norm(diff)),1e-8)


def acoustic_fit(ref, candidate, left, right):
    previous, reasons = similarity(ref,candidate)
    rhythmic = 1-min(1,abs(ref["activity"]-candidate["activity"])/.44)
    if rhythmic >= .75 and max(ref["activity"],candidate["activity"])>.12:
        reasons.append("динамика атак")
    score=.83*previous+.17*rhythmic
    if left is not None and right is not None:
        centered=max(0,min(1,(float(left @ right)+.4)/1.4))
        score=.55*score+.45*centered
    return score,reasons


def fitted(context,track):
    flags=set(track["tags"])
    features=track["features"]
    hits={k:v for k,v in context["tags"].items() if k in flags}
    tag_score=sum(hits.values())/max(sum(context["tags"].values()),.001)
    metrics={}
    for key,value in context["target"].items():
        if key == "brightness":
            distance=abs(math.log((features[key]+100)/(value+100)))
        else:
            distance=abs(features[key]-value)/(0.52 if key=="energy" else .42)
        metrics[key]=math.exp(-2.2*distance)
    fit=sum(metrics.values())/len(metrics) if metrics else None
    if not context["tags"]:
        value=fit or 0
    elif fit is None:
        value=tag_score
    else:
        value=.58*tag_score+.42*fit
    reasons=[LABELS[k] for k in sorted(hits,key=lambda k:-hits[k])[:3]]
    paths={"brightness":"спектральная яркость","energy":"энергичность","activity":"динамика атак"}
    reasons += [paths[k] for k,v in metrics.items() if v>=.76][:2]
    return value,reasons


def diversity(rows, limit, center):
    # The first choice is the strongest match. Later choices penalize near repeats.
    remaining=rows[:max(60,limit*6)]
    for row in remaining:
        row["_unit"]=unit(row["features"],center)
    selected=[]
    artists={}
    while remaining and len(selected)<limit:
        def priority(row):
            artist=row["artist"].casefold()
            pair=max((max(0,float(row["_unit"] @ old["_unit"]))
                      for old in selected if row["_unit"] is not None and old["_unit"] is not None),default=0)
            return row["score"]-.10*pair-.09*artists.get(artist,0)
        pool=[t for t in remaining if artists.get(t["artist"].casefold(),0)<2] or remaining
        item=max(pool,key=priority)
        remaining.remove(item)
        artists[item["artist"].casefold()]=artists.get(item["artist"].casefold(),0)+1
        selected.append(item)
    return [{k:v for k,v in row.items() if k!="_unit"} for row in selected]


@dataclass(frozen=True)
class TextIntent:
    wanted: frozenset[str]
    excluded: frozenset[str]
    voice: str | None
    context: dict | None


def prepare_text(text):
    wanted, excluded, voice = preferences(text)
    context = text_context(text, wanted, excluded) if text else None
    if context and not (context["tags"] or context["target"]):
        context = None
    return TextIntent(frozenset(wanted), frozenset(excluded), voice, context)


def rank(reference, text, candidates, limit=8, sources=None, *, prepared_text=None):
    intent = prepared_text if prepared_text is not None else prepare_text(text)
    wanted, excluded, voice = intent.wanted, intent.excluded, intent.voice
    contexts=dict(sources or {})
    if intent.context:
        contexts["text"]=intent.context
    source_weights={"audio":.62,"text":.38,"photo":.41,"video":.49,"weather":.33}
    if reference and len(wanted)>=2:
        # Multiple explicit preferences describe how the desired result should
        # depart from the reference, which is not itself a recommendation.
        source_weights.update(audio=.48,text=.52)
    basis=([("audio",source_weights["audio"])] if reference else [])+[(k,source_weights[k]) for k in contexts]
    total=sum(weight for _,weight in basis)
    if not total and not (excluded or voice):
        return {"tracks":[],"terms":[],"exclude":[],"voice":None,"sources":[]}
    weights={k:round(weight/total,6) for k,weight in basis}
    candidates=list(unique_tracks(candidates))
    center=embed_center(candidates)
    left=unit(reference,center) if reference else None
    results=[]
    for track in candidates:
        tags=set(track["tags"])
        analysis=track["features"]
        if excluded & tags or (voice and analysis["vocal_status"] != voice):
            continue
        sound, signals = [], {}
        if reference:
            audio,sound=acoustic_fit(reference,analysis,left,unit(analysis,center))
            signals["audio"]=(audio,sound[:4])
        for kind,context in contexts.items():
            value,reasons=fitted(context,track)
            if kind=="video" and context.get("audio"):
                clip=context["audio"]
                audio,extras=acoustic_fit(clip,analysis,unit(clip,center),unit(analysis,center))
                value=.56*value+.44*audio
                reasons += ["звук видео: "+tag for tag in extras[:2]]
            signals[kind]=(value,reasons)
        score=sum(weights[k]*v for k,(v,_) in signals.items())
        contributions=[{"source":k,"label":SOURCE_LABELS[k],"score":round(v,3),
                         "weight":weights[k],"reasons":why} for k,(v,why) in signals.items()]
        hits=[LABELS[k] for k in sorted(wanted & tags)]
        results.append({**track,"score":round(score,6),"contributions":contributions,
                        "audio_score":round(signals["audio"][0],3) if reference else None,
                        "text_score":signals.get("text",(None,))[0],"matches":hits,"sound":sound})
    results.sort(key=lambda t:(-t["score"],t["artist"],t["title"]))
    return {"tracks":diversity(results,limit,center),"terms":[LABELS.get(t,t) for t in sorted(wanted)],
            "exclude":[LABELS[t] for t in sorted(excluded)],"voice":voice,
            "sources":[{"source":k,"label":SOURCE_LABELS[k],"weight":w,
                        "summary":contexts.get(k,{}).get("summary","Сравнение аудиопризнаков и эмбеддингов")} for k,w in weights.items()]}
