"""Preserve original library IDs so existing browser audio can be reanalyzed."""
import json
import os
from pathlib import Path
import shutil
import threading

ROOT = Path(__file__).parent
LOCK = threading.RLock()


def library_path():
    return Path(os.getenv("MUSICMAI_LIBRARY", str(ROOT / "data" / "my_library.json")))


def read():
    path = library_path()
    if not path.exists():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not all(isinstance(t, dict) and isinstance(t.get("id"),str) for t in rows):
        raise ValueError("Формат файла медиатеки повреждён.")
    return rows


def write(rows):
    path = library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_suffix(".json.bak")
    if path.exists() and not backup.exists():
        shutil.copy2(path, backup)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(path)


def get(track_id):
    return next((t for t in read() if t["id"] == track_id), None)


def put(track):
    with LOCK:
        records = {t["id"]: t for t in read()}
        records[track["id"]] = {**records.get(track["id"],{}), **track}
        write(list(records.values()))
        return records[track["id"]]


def remove(track_id):
    with LOCK:
        write([t for t in read() if t["id"] != track_id])
