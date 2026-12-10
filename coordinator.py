"""Dispatch typed tasks, route optional failures and record handoffs."""
import base64
import json
import logging
from pathlib import Path
import re
from uuid import uuid4

from agents import (
    AudioAgent, AudioImportTask, AudioSnapshotTask, AudioTask,
    ContextAgent, ContextResult, ContextTask, RecommendationAgent, RecommendationTask,
    ReferenceTask, VisualTask, WeatherTask, text,
)

LOGGER = logging.getLogger("musicmai.agents")
AUDIO_EXT = {".mp3",".wav",".flac",".m4a",".ogg",".aac",".opus",".aiff",".aif"}
TRACK_ID = re.compile(r"lib-(?:[0-9a-f]{8}|[0-9a-f]{64})")
OPTIONAL_ERRORS = (ValueError, RuntimeError, ImportError, OSError)


def blob(value, limit):
    if not isinstance(value,str) or len(value) > 4*((limit+2)//3):
        raise ValueError("Некорректные данные аудио.")
    return base64.b64decode(value,validate=True)


class CoordinatorAgent:
    name = "CoordinatorAgent"

    def __init__(self, audio=None, context=None, recommendation=None):
        self.audio = AudioAgent() if audio is None else audio
        self.context = ContextAgent() if context is None else context
        self.recommendation = RecommendationAgent() if recommendation is None else recommendation
        self.request_id = uuid4().hex

    def log(self, event, **fields):
        # Log only explicit routing metadata, never task payloads or exception text.
        LOGGER.info(json.dumps({"request_id":self.request_id,"event":event,**fields},ensure_ascii=False))

    def dispatch(self, agent, operation, task, **details):
        self.log("dispatch",sender=self.name,receiver=agent.name,operation=operation,
                 contract=type(task).__name__,**details)
        try:
            result = getattr(agent,operation)(task)
        except Exception as error:
            self.log("failed",agent=agent.name,operation=operation,error_type=type(error).__name__)
            raise
        self.log("completed",agent=agent.name,operation=operation,contract=type(result).__name__)
        return result

    def handoff(self, producer, consumer, result, **details):
        self.log("handoff",sender=producer.name,receiver=consumer.name,
                 contract=type(result).__name__,**details)

    def import_record(self, body):
        track_id = body.get("id","")
        filename = text(body.get("name"),240)
        if not isinstance(track_id,str) or not TRACK_ID.fullmatch(track_id) or Path(filename).suffix.lower() not in AUDIO_EXT:
            raise ValueError("Выберите поддерживаемый аудиофайл.")
        task = AudioImportTask(track_id,filename,AudioTask(blob(body.get("pcm"),1_440_000)),
                              blob(body.get("head",""),65536),blob(body.get("tail",""),128))
        return {"track":self.dispatch(self.audio,"import_record",task)}

    def visual(self, body):
        kind=body.get("kind")
        raw=body.get("frames")
        if kind not in ("photo","video") or not isinstance(raw,list):
            raise ValueError("Ожидается изображение или кадры видео.")
        if not 1<=len(raw)<=(1 if kind=="photo" else 7):
            raise ValueError("Некорректное число кадров.")
        frames=tuple(blob(item,155_000) for item in raw)
        audio=None
        warnings=[]
        if kind=="video":
            if body.get("pcm"):
                try:
                    audio=self.dispatch(self.audio,"analyze",AudioTask(blob(body["pcm"],1_440_000)),
                                        source="video_audio")
                except Exception:
                    self.log("skipped",agent=self.name,source="video_audio",reason="analysis_failed")
                    warnings.append("Звук видео не удалось проанализировать. Использованы кадры.")
            else:
                warnings.append("Звуковые данные видео браузеру недоступны. Использованы кадры.")
        if audio:
            self.handoff(self.audio,self.context,audio,source="video_audio")
        step=body.get("step")
        result=self.dispatch(self.context,"visual",VisualTask(kind,frames,audio,
                             step if type(step) in (int,float) else None), source=kind,frame_count=len(frames))
        result["warnings"] += warnings
        if result["warnings"]:
            self.log("degraded",agent=self.context.name,source=kind,warning_count=len(result["warnings"]))
        return result

    def weather(self, body, *, live):
        return self.dispatch(self.context,"weather",WeatherTask(body,live),source="weather",live=live)

    def recommend(self, body):
        raw=body.get("context",{})
        if not isinstance(raw,dict):
            raise ValueError("Некорректные данные контекста.")
        prompt=text(body.get("query"),300)
        requested=[kind for kind in ("photo","video","weather") if raw.get(kind) is not None]
        if prompt:
            requested.append("text")
        if body.get("id"):
            requested.insert(0,"audio")
        self.log("received",agent=self.name,sources=requested)
        audio=None
        warnings=[]
        if body.get("id"):
            track_id=body["id"] if isinstance(body["id"],str) else None
            try:
                audio=self.dispatch(self.audio,"reference",ReferenceTask(track_id),source="audio")
            except OPTIONAL_ERRORS:
                self.log("skipped",agent=self.name,source="audio",reason="library_unavailable")
            if audio is None:
                self.log("skipped",agent=self.name,source="audio",reason="reference_unavailable")
                warnings.append("Исходное аудио недоступно. Учитываются остальные источники.")
        video_audio=None
        video=raw.get("video")
        if isinstance(video,dict) and video.get("audio") is not None:
            try:
                video_audio=self.dispatch(self.audio,"snapshot",AudioSnapshotTask(video["audio"]),source="video_audio")
            except OPTIONAL_ERRORS:
                video_audio=None
            if video_audio is None:
                self.log("skipped",agent=self.name,source="video_audio",reason="snapshot_invalid")
                warnings.append("Признаки звука видео недоступны. Используется визуальный контекст.")
            else:
                self.handoff(self.audio,self.context,video_audio,source="video_audio")
        context_inputs=[kind for kind in requested if kind!="audio"]
        prepared=ContextResult()
        if context_inputs:
            prepared=self.dispatch(self.context,"prepare",ContextTask(prompt,raw,video_audio),
                                   sources=context_inputs)
            if prepared.skipped:
                self.log("skipped",agent=self.context.name,sources=list(prepared.skipped),reason="source_unavailable")
        if not (audio or prepared.sources or prompt):
            if body.get("id"):
                raise ValueError("Сначала проанализируйте аудиофайл.")
            raise ValueError("Добавьте хотя бы один источник.")
        if audio:
            self.handoff(self.audio,self.recommendation,audio,source="audio")
        sources=list(prepared.sources)
        if prepared.intent.context or prepared.intent.excluded or prepared.intent.voice:
            sources.append("text")
        if context_inputs:
            self.handoff(self.context,self.recommendation,prepared,sources=sources)
        result=self.dispatch(self.recommendation,"recommend",
                             RecommendationTask(audio,prepared,body.get("live") is True))
        self.log("returned",agent=self.name,searched=result.searched,result_count=len(result.ranked["tracks"]))
        return {**result.ranked,"status":result.provider_status,"searched":result.searched,
                "warnings":[*prepared.warnings,*warnings]}
