"""Specialist roles and their in-process task/result contracts."""
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re

from analysis_audio import VERSION, analyze
from contextual import LABELS, live_weather, make, weather_context
from id3 import parse_id3
import jamendo
import library_store
from recommend import TextIntent, catalog, prepare_text, rank
from visual import analyze_visual

ROOT = Path(__file__).parent


def text(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


@dataclass(frozen=True)
class AudioTask:
    pcm: bytes


@dataclass(frozen=True)
class AudioImportTask:
    track_id: str
    filename: str
    sound: AudioTask
    id3_head: bytes
    id3_tail: bytes


@dataclass(frozen=True)
class ReferenceTask:
    track_id: str | None


@dataclass(frozen=True)
class AudioSnapshotTask:
    features: object


@dataclass(frozen=True)
class AudioResult:
    features: dict
    fingerprint: str = ""
    identity: tuple[str, str] = ("", "")


@dataclass(frozen=True)
class VisualTask:
    kind: str
    frames: tuple[bytes, ...]
    audio: AudioResult | None
    step: float | None


@dataclass(frozen=True)
class WeatherTask:
    values: dict
    live: bool = False


@dataclass(frozen=True)
class ContextTask:
    prompt: str
    sources: dict
    video_audio: AudioResult | None = None


@dataclass(frozen=True)
class ContextResult:
    sources: dict[str, dict] = field(default_factory=dict)
    intent: TextIntent = TextIntent(frozenset(), frozenset(), None, None)
    warnings: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecommendationTask:
    audio: AudioResult | None
    context: ContextResult
    live: bool


@dataclass(frozen=True)
class RecommendationResult:
    ranked: dict
    searched: int
    provider_status: str


class AudioAgent:
    name = "AudioAgent"

    def analyze(self, task: AudioTask) -> AudioResult:
        return AudioResult(analyze(task.pcm))

    def import_record(self, task: AudioImportTask) -> dict:
        previous = library_store.get(task.track_id)
        if len(task.track_id) == 12 and previous is None:
            raise ValueError("Трек отсутствует в медиатеке.")
        result = self.analyze(task.sound)
        tags = parse_id3(task.id3_head, task.id3_tail)
        artist, sep, title = Path(task.filename).stem.partition(" - ")
        record = dict(id=task.track_id, file=task.filename, local=True, features=result.features,
                      title=tags.get("title") or (title if sep else artist),
                      artist=tags.get("artist") or (artist if sep else ""),
                      album=tags.get("album", ""))
        if previous:
            for field in ("title", "artist", "album"):
                if previous.get(field):
                    record[field] = previous[field]
        return library_store.put(record)

    def reference(self, task: ReferenceTask) -> AudioResult | None:
        row = library_store.get(task.track_id) if task.track_id else None
        if not row:
            return None
        result = self.snapshot(AudioSnapshotTask(row.get("features")), allow_unembedded=True)
        if result is None:
            return None
        identity = (text(row.get("artist"),150).casefold(), text(row.get("title"),150).casefold())
        return AudioResult(result.features, row["id"].removeprefix("lib-"), identity)

    def snapshot(self, task: AudioSnapshotTask, *, allow_unembedded=False) -> AudioResult | None:
        value = task.features
        if not isinstance(value,dict) or value.get("version") != VERSION:
            return None

        def bounded(x,lo,hi):
            return type(x) in (float,int) and lo<=x<=hi and math.isfinite(x)

        ranges={"energy":(0,1),"activity":(0,1),"bass":(0,1),"brightness":(0,8001)}
        if not all(bounded(value.get(k),*bounds) for k,bounds in ranges.items()):
            return None
        for key,count in (("timbre",12),("embedding",200)):
            vector=value.get(key)
            if key == "embedding" and vector is None and allow_unembedded:
                continue
            if not isinstance(vector,list) or len(vector)!=count or not all(bounded(x,-100,100) for x in vector):
                return None
        if value.get("bpm") is not None and not bounded(value["bpm"],40,250):
            return None
        if value.get("voice") is not None and not bounded(value["voice"],0,1):
            return None
        return AudioResult({"bpm":None,"voice":None,**value})


class WeatherUnavailable(RuntimeError):
    """A provider error that the HTTP adapter maps to 502."""


class ContextAgent:
    name = "ContextAgent"

    def visual(self, task: VisualTask) -> dict:
        return analyze_visual(task.frames, task.kind, task.audio.features if task.audio else None, task.step)

    def weather(self, task: WeatherTask) -> dict:
        if not task.live:
            return weather_context(task.values)
        try:
            return live_weather(task.values)
        except (OSError, KeyError, TypeError) as error:
            raise WeatherUnavailable("Сервис погоды недоступен. Укажите условия вручную.") from error

    def prepare(self, task: ContextTask) -> ContextResult:
        sources = {}
        warnings = []
        skipped = []
        for kind in ("photo", "video"):
            visual = task.sources.get(kind)
            if visual is None:
                continue
            tags = self.visual_tags(visual)
            if not tags:
                warnings.append(f"Источник «{kind}» пропущен: признаки недоступны.")
                skipped.append(kind)
                continue
            sources[kind] = make(tags,text(visual.get("summary"),160))
            if kind == "video" and task.video_audio:
                sources[kind]["audio"] = task.video_audio.features
        if (values := task.sources.get("weather")) is not None:
            try:
                if not isinstance(values,dict):
                    raise ValueError()
                sources["weather"] = self.weather(WeatherTask(values))
            except (ValueError, OverflowError):
                warnings.append("Погода пропущена: проверьте введённые условия.")
                skipped.append("weather")
        if not task.prompt:
            return ContextResult(sources, warnings=tuple(warnings), skipped=tuple(skipped))
        try:
            intent = prepare_text(task.prompt)
        except Exception:
            # Text inference can fail independently of the already validated sources.
            warnings.append("Текст не удалось обработать. Учитываются остальные источники.")
            skipped.append("text")
            return ContextResult(sources, warnings=tuple(warnings), skipped=tuple(skipped))
        return ContextResult(sources,intent,tuple(warnings),tuple(skipped))

    @staticmethod
    def visual_tags(value):
        if not isinstance(value,dict) or not isinstance(value.get("tags"),dict):
            return {}
        return {key:score for key,score in value["tags"].items() if key in LABELS and
                type(score) in (int,float) and 0<score<=1 and math.isfinite(score)}


def playable(track):
    preview=track.get("preview","")
    if re.fullmatch(r"/previews/[a-z0-9-]+\.mp3",preview) and (ROOT/"static"/preview.lstrip("/")).is_file():
        return {**track,"audio_status":"preview"}
    if track.get("source")=="Jamendo" and jamendo.provider_url(track.get("audio")):
        return {**track,"preview":"","audio_status":"stream"}
    return {**track,"preview":"","audio":"","audio_status":"source"}


class RecommendationAgent:
    name = "RecommendationAgent"

    def recommend(self, task: RecommendationTask) -> RecommendationResult:
        candidates = catalog()
        status = ""
        if task.live:
            additional,status = self.live_candidates(task.context)
            candidates += additional
        if task.audio:
            candidates = [track for track in candidates if
                          task.audio.fingerprint not in (track.get("audio_sha256"),track.get("preview_sha256"))
                          and (track["artist"].casefold(),track["title"].casefold()) != task.audio.identity]
        ranked = rank(task.audio.features if task.audio else None, "", candidates,
                      sources=task.context.sources, prepared_text=task.context.intent)
        return RecommendationResult({**ranked,"tracks":[playable(track) for track in ranked["tracks"]]},
                                    len(candidates),status)

    @staticmethod
    def live_candidates(context: ContextResult) -> tuple[list, str]:
        key = os.getenv("JAMENDO_CLIENT_ID","").strip()
        if not key:
            return [],"Для запроса к Jamendo укажите JAMENDO_CLIENT_ID. Показаны записи из индекса."
        tags = context.intent.wanted | {tag for source in context.sources.values() for tag in source["tags"]}
        try:
            matches = jamendo.search(key, tags & jamendo.PROVIDER_TAGS.keys(), context.intent.voice)
        except (OSError, ValueError, KeyError, TypeError):
            return [],"Jamendo временно недоступен. Показаны записи из индекса."
        return matches,f"Jamendo: проанализировано записей — {len(matches)}."
