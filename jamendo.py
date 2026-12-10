"""Optional live discovery and acoustic analysis of download-permitted CC tracks."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import json
import re
import shutil
import subprocess
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener, Request

from analysis_audio import analyze

LIMIT_BYTES = 5_000_000
CC = re.compile(r"https?://creativecommons\.org/(?:licenses/by(?:-sa)?/[34]\.0|publicdomain/zero/1\.0)/?")
USER_AGENT = "MusicMAI/3.0 (academic music discovery)"
PROVIDER_TAGS = {"dark":"dark","cold":"winter","melancholy":"melancholic","night":"night",
                 "calm":"relaxing","energetic":"energetic","ambient":"ambient","electronic":"electronic",
                 "piano":"piano","orchestral":"orchestral","hiphop":"hiphop","rock":"rock"}


def provider_url(value):
    if not isinstance(value, str):
        return ""
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if parsed.scheme == "https" and (host == "jamendo.com" or host.endswith(".jamendo.com")) and not parsed.username:
        return value
    return ""


class ProviderRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not provider_url(newurl):
            raise ValueError("Jamendo перенаправил на неподтверждённый адрес.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = build_opener(ProviderRedirect())


def get(url, length):
    if not provider_url(url):
        raise ValueError("Неподтверждённый адрес Jamendo.")
    with OPENER.open(Request(url, headers={"User-Agent": USER_AGENT}), timeout=12) as result:
        return result.read(length)


@lru_cache(maxsize=64)
def features(url):
    audio = get(url, LIMIT_BYTES+1)
    if len(audio) > LIMIT_BYTES:
        audio = audio[:LIMIT_BYTES]
    decoded = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "mp3", "-i", "pipe:0",
                              "-t", "45", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
                             input=audio, capture_output=True, timeout=16, check=True).stdout
    return analyze(decoded)


def parse_track(row):
    license_url = row.get("license_ccurl", "")
    if not isinstance(license_url, str) or not CC.fullmatch(license_url) or row.get("audiodownload_allowed") is not True:
        return None
    original = provider_url(row.get("audiodownload"))
    stream = provider_url(row.get("audio"))
    page = provider_url(row.get("shareurl"))
    if not (original and page and row.get("name") and row.get("artist_name")):
        return None
    meta = row.get("musicinfo", {}).get("tags", {})
    keywords = {str(t).lower() for f in ("genres","instruments","vartags") for t in meta.get(f, [])}
    tags = sorted(k for k, v in PROVIDER_TAGS.items() if v in keywords)
    try:
        measured = features(original)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return dict(id="jamendo-"+str(row["id"]), title=row["name"], artist=row["artist_name"],
                album=row.get("album_name",""), art=provider_url(row.get("image")), page=page,
                license=license_url.replace("http://","https://"), source="Jamendo",
                audio=stream, features=measured, tags=tags)


def search(client_id, wanted, instrumental):
    if not shutil.which("ffmpeg"):
        raise ValueError("Для живого поиска установите FFmpeg.")
    query = dict(client_id=client_id, format="json", limit=18, include="musicinfo",
                 audioformat="mp31", audiodlformat="mp31")
    if wanted:
        query["fuzzytags"] = " ".join(PROVIDER_TAGS[k] for k in sorted(wanted)[:4])
    if instrumental:
        query["vocalinstrumental"] = instrumental
    response = json.loads(get("https://api.jamendo.com/v3.0/tracks/?"+urlencode(query), 1_000_000))
    if response["headers"]["status"] != "success":
        raise ValueError("Jamendo отклонил запрос. Проверьте client_id.")
    eligible = [r for r in response["results"] if r.get("audiodownload_allowed") is True
                and isinstance(r.get("license_ccurl"),str) and CC.fullmatch(r["license_ccurl"])]
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [r for r in pool.map(parse_track, eligible[:8]) if r]
