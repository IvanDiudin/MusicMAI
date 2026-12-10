"""MusicMAI, a local multimodal music recommender."""
import argparse
import binascii
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from analysis_audio import VERSION
from agents import WeatherUnavailable, playable
from coordinator import CoordinatorAgent
import library_store
from recommend import catalog

ROOT = Path(__file__).parent
MAX_BODY = 2_500_000


def import_record(body):
    return CoordinatorAgent().import_record(body)


def visual_endpoint(body):
    return CoordinatorAgent().visual(body)


def recommend_track(body):
    return CoordinatorAgent().recommend(body)


def load_env():
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key,sep,value=line.strip().partition("=")
            if sep and key in {"JAMENDO_CLIENT_ID","MUSICMAI_SEMANTIC"}:
                os.environ.setdefault(key,value.strip().strip('"\''))


STATIC = {"/":("index.html","text/html; charset=utf-8"),
          "/index.html":("index.html","text/html; charset=utf-8"),
          "/listening.js":("listening.js","text/javascript; charset=utf-8"),
          "/context.js":("context.js","text/javascript; charset=utf-8"),
          "/style.css":("style.css","text/css; charset=utf-8")}


class Handler(BaseHTTPRequestHandler):
    def send(self, code, payload, kind, extra=None):
        self.send_response(code)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; img-src 'self' blob: data: https://*.jamendo.com; media-src 'self' blob: https://*.jamendo.com; object-src 'none'; frame-ancestors 'none'")
        for key,value in (extra or {}).items():
            self.send_header(key,value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def json(self, code, value):
        headers = {"Cache-Control":"no-store"}
        if trace_id := getattr(self,"agent_trace_id",None):
            headers["X-MusicMAI-Trace-Id"] = trace_id
        self.send(code,json.dumps(value,ensure_ascii=False).encode(),"application/json; charset=utf-8",headers)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in STATIC:
            file, kind = STATIC[path]
            return self.send(200,(ROOT/"static"/file).read_bytes(),kind)
        if path == "/api/state":
            try:
                return self.json(200,dict(library=library_store.read(),catalog_size=len(catalog()),
                                           live=bool(os.getenv("JAMENDO_CLIENT_ID")),analysis_version=VERSION))
            except (OSError, ValueError):
                return self.json(500,{"error":"Не удалось открыть данные MusicMAI."})
        if re.fullmatch(r"/previews/[a-z0-9-]+\.mp3",path):
            file = ROOT/"static"/path.lstrip("/")
            if file.is_file():
                return self.audio(file)
        return self.json(404,{"error":"Страница не найдена."})

    do_HEAD = do_GET

    def audio(self, file):
        source = file.read_bytes()
        size = len(source)
        header = self.headers.get("Range")
        extra = {"Accept-Ranges":"bytes"}
        if not header:
            return self.send(200, source, "audio/mpeg",extra)
        match = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})",header)
        if not match or not any(match.groups()):
            return self.send(416,b"","audio/mpeg",{"Content-Range":f"bytes */{size}"})
        first,last = match.groups()
        if first:
            start,end=int(first), min(int(last),size-1) if last else size-1
        else:
            start,end=max(0,size-int(last)),size-1
        if start > end:
            return self.send(416,b"","audio/mpeg",{"Content-Range":f"bytes */{size}"})
        extra["Content-Range"]=f"bytes {start}-{end}/{size}"
        return self.send(206,source[start:end+1],"audio/mpeg",extra)

    def do_POST(self):
        try:
            if self.headers.get_content_type() != "application/json":
                return self.json(415,{"error":"Ожидается JSON."})
            size = int(self.headers.get("Content-Length","0"))
            if not 0 < size <= MAX_BODY:
                return self.json(413,{"error":"Размер запроса выходит за допустимые пределы."})
            body = json.loads(self.rfile.read(size))
            if not isinstance(body,dict):
                raise ValueError("Ожидается объект JSON.")
            if self.path == "/api/library/remove":
                library_store.remove(body.get("id"))
                return self.json(200,{"ok":True})
            routes = {"/api/library":"import_record","/api/recommend":"recommend",
                      "/api/context/visual":"visual","/api/context/weather":"live_weather",
                      "/api/context/manual-weather":"manual_weather"}
            operation = routes.get(self.path)
            if operation is None:
                return self.json(404,{"error":"Действие не найдено."})
            coordinator = CoordinatorAgent()
            self.agent_trace_id = coordinator.request_id
            if operation in ("live_weather","manual_weather"):
                result = coordinator.weather(body,live=operation=="live_weather")
            else:
                result = getattr(coordinator,operation)(body)
            return self.json(200,result)
        except WeatherUnavailable as error:
            return self.json(502,{"error":str(error)})
        except (ValueError,binascii.Error) as error:
            return self.json(400,{"error":str(error)})
        except (OSError, RuntimeError, ImportError) as error:
            self.log_error("%s",error)
            return self.json(500,{"error":"Не удалось обработать звук или открыть данные. Проверьте запуск и зависимости."})


def make_server(port=8000):
    return ThreadingHTTPServer(("127.0.0.1",port),Handler)


if __name__ == "__main__":
    load_env()
    logging.basicConfig(level=logging.INFO,format="%(name)s %(message)s")
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--port",type=int,default=8000)
    with make_server(arg.parse_args().port) as server:
        print(f"MusicMAI · http://127.0.0.1:{server.server_port}",flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
