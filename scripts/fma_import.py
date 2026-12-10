"""Import analyzed, license-filtered FMA excerpts from the official dataset ZIPs."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from time import sleep
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from analysis_audio import analyze

MIRROR = "https://os.unil.cloud.switch.ch/fma/"
LICENSE = re.compile(r"https?://creativecommons\.org/licenses/(?:by|by-sa|by-nc|by-nc-sa)/[234](?:\.0)?(?:/[a-z]{2})?/?$")
TAGS = {
 "Hip-Hop":"hiphop","Electronic":"electronic","Rock":"rock","Pop":"pop","Jazz":"jazz","Soul-RnB":"soul",
 "Classical":"classical","Metal":"metal","Experimental":"experimental","Instrumental":"instrumental",
 "Ambient":"ambient","Ambient Electronic":"ambient","Drone":"drone","Noise":"experimental","Chiptune":"electronic","Punk":"punk",
 "Post-Punk":"punk","Indie-Rock":"rock","Shoegaze":"shoegaze","Trip-Hop":"triphop","Downtempo":"downtempo",
 "Folk":"folk","Country":"folk","Soundtrack":"soundtrack","Blues":"blues","Spoken":"spoken","Funk":"funk",
 "Rap":"hiphop","IDM":"idm","Lo-Fi":"lofi","House":"dance","Techno":"electronic","Easy Listening":"calm",
 "Piano":"piano","Post-Rock":"rock","Noise-Rock":"experimental","Experimental Pop":"experimental"
}
INDEX = ROOT / "data" / "recordings-fma.json"


class RemoteZip(io.RawIOBase):
    def __init__(self, url):
        self.url = url
        self.position = 0
        self.size = None
        self.fetch(0, 0)
    def fetch(self, first, last):
        # Distinguish cached ranges on HTTP intermediaries.
        url = f"{self.url}?range={first}-{last}"
        request = Request(url, headers={"Range":f"bytes={first}-{last}", "User-Agent":"MusicMAI academic FMA importer"})
        for attempt in range(3):
            try:
                with urlopen(request, timeout=25) as response:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range",""))
                    if response.status != 206 or not match or (int(match[1]),int(match[2])) != (first,last):
                        raise OSError("FMA mirror did not honor the byte range")
                    self.size = int(match[3])
                    block = response.read(last-first+2)
                    if len(block) != last-first+1:
                        raise OSError("Incomplete FMA response")
                    return block
            except HTTPError as error:
                if error.code not in {429,500,502,503,504} or attempt == 2:
                    raise
                delay=error.headers.get("Retry-After","")
                sleep(min(60,int(delay)) if delay.isdigit() else 2**attempt)
            except OSError:
                if attempt == 2:
                    raise
                sleep(2**attempt)
    def tell(self):
        return self.position
    def seekable(self):
        return True
    def readable(self):
        return True
    def seek(self, offset, whence=0):
        self.position = offset + (0,self.position,self.size)[whence]
        if self.position < 0:
            raise OSError("Negative seek")
        return self.position
    def read(self, length=-1):
        rest = self.size-self.position
        count = rest if length < 0 else min(rest,length)
        if count <= 0:
            return b""
        data = self.fetch(self.position,self.position+count-1)
        self.position += len(data)
        return data


def open_zip(source):
    return zipfile.ZipFile(RemoteZip(source) if str(source).startswith("https://") else source)


def valid_page(value):
    parsed = urlsplit(value)
    return parsed.scheme in {"http","https"} and parsed.hostname in {"freemusicarchive.org","www.freemusicarchive.org"}


def parse_rows(file, pages):
    rows = csv.reader(file)
    group = next(rows)
    field = next(rows)
    columns = {key:i for i,key in enumerate(zip(group,field))}
    next(rows)
    for row in rows:
        get = lambda g,f: row[columns[g,f]].strip()
        page, license = pages.get(row[0],("",""))
        title, artist = get("track","title"), get("artist","name")
        if not (LICENSE.fullmatch(license) and valid_page(page) and title and artist):
            continue
        genre = get("track","genre_top")
        yield dict(id="fma-"+row[0].zfill(6), title=title, artist=artist, album=get("album","title"),
                   page=page.replace("http://","https://",1), license=license.replace("http://","https://",1),
                   year=(get("track","date_recorded") or get("album","date_released"))[:4],
                   top=genre or "Other", raw_genres=get("track","genres_all"), source="Free Music Archive")


def read_genres(file):
    return {int(row["genre_id"]):row["title"] for row in csv.DictReader(file)}


def describe(row, genres):
    names = [genres[int(key)] for key in re.findall(r"\d+",row.pop("raw_genres")) if int(key) in genres]
    names = list(dict.fromkeys([row.pop("top"), *names]))
    row["genres"] = names
    row["tags"] = sorted({TAGS[name] for name in names if name in TAGS})
    if not row["year"].isdigit():
        row["year"] = ""
    return row


def decode(mp3, ident):
    preview = ROOT/"static"/"previews"/f"{ident}.mp3"
    preview.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        source = Path(work)/"clip.mp3"
        source.write_bytes(mp3)
        pcm = subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(source),"-t","30","-ar","16000","-ac","1","-f","s16le","-"],
                             capture_output=True,check=True,timeout=18).stdout
        features = analyze(pcm)
        encoded = subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(source),"-t","25","-vn",
                                  "-map_metadata","-1","-c:a","libmp3lame","-b:a","48k","-f","mp3","-"],
                                 capture_output=True,check=True,timeout=18).stdout
    preview.write_bytes(encoded)
    return dict(preview=f"/previews/{ident}.mp3",preview_sha256=hashlib.sha256(encoded).hexdigest(),
                audio_sha256=hashlib.sha256(mp3).hexdigest(),features=features)


def spread(rows):
    buckets = {}
    for row in rows:
        buckets.setdefault(row["top"],[]).append(row)
    for bucket in buckets.values():
        bucket.sort(key=lambda row: hashlib.sha256(row["id"].encode()).digest())
    while buckets:
        for key in list(buckets):
            yield buckets[key].pop()
            if not buckets[key]:
                del buckets[key]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metadata",default=MIRROR+"fma_metadata.zip")
    parser.add_argument("--metadata-cache",type=Path)
    parser.add_argument("--audio",default=MIRROR+"fma_medium.zip")
    parser.add_argument("--limit",type=int,default=200,help="target number of indexed FMA entries")
    parser.add_argument("--focus",nargs="*",help="Restrict additional rows to specific official FMA genre names")
    parser.add_argument("--workers",type=int,default=4,choices=range(1,7))
    args = parser.parse_args()
    csv.field_size_limit(8_000_000)
    parser_path=args.metadata_cache
    if parser_path:
        parser_path.mkdir(parents=True,exist_ok=True)
    metadata_files = ["tracks.csv","raw_tracks.csv","genres.csv"]
    if not parser_path or not all((parser_path/file).is_file() for file in metadata_files):
        with open_zip(args.metadata) as archive:
            files={name:archive.read("fma_metadata/"+name) for name in metadata_files
                   if not parser_path or not (parser_path/name).is_file()}
        if parser_path:
            for name,data in files.items():
                (parser_path/name).write_bytes(data)
    def metadata(name):
        return ((parser_path/name).open(encoding="utf-8",newline="") if parser_path else
                io.TextIOWrapper(io.BytesIO(files[name]),encoding="utf-8",newline=""))
    with metadata("raw_tracks.csv") as handle:
        pages={row["track_id"]:(row["track_url"],row["license_url"]) for row in csv.DictReader(handle)}
    with metadata("tracks.csv") as handle:
        rows=list(parse_rows(handle,pages))
    with metadata("genres.csv") as handle:
        genres=read_genres(handle)
    by_id = {}
    if INDEX.exists():
        by_id = {r["id"]:r for r in json.loads(INDEX.read_text(encoding="utf-8"))["tracks"]
                 if (ROOT/"static"/r["preview"].lstrip("/")).exists()}
    baseline=ROOT/"data"/"recordings.json"
    baseline_rows=json.loads(baseline.read_text(encoding="utf-8"))["tracks"] if baseline.is_file() else []
    baseline_names={(t["artist"].casefold(),t["title"].casefold()) for t in baseline_rows}
    with open_zip(args.audio) as archive:
        assets = {Path(r.filename).stem:r for r in archive.infolist() if r.filename.endswith(".mp3")}
        focused={key for key,name in genres.items() if args.focus and name.casefold() in
                 {value.casefold() for value in args.focus}}
        if args.focus and not focused:
            parser.error("No such FMA genres")
        eligible=[r for r in rows if r["id"][4:] in assets and
                  (not focused or any(int(v) in focused for v in re.findall(r"\d+",r["raw_genres"])))]
        queue=(r for r in spread(eligible) if r["id"] not in by_id)
        unique = baseline_names | {(t["artist"].casefold(),t["title"].casefold()) for t in by_id.values()}
        hashes = {t["audio_sha256"] for t in by_id.values()}
        print(f"Eligible source records: {len(assets)} audio members, {len(rows)} licensed metadata rows",flush=True)
        from itertools import islice
        def process(row):
            try:
                info = assets[row["id"][4:]]
                if info.file_size > 5_000_000:
                    raise ValueError("unexpected excerpt size")
                if isinstance(archive.fp,RemoteZip):
                    # ZIP headers and compressed payload use one range request per member.
                    import bz2, struct, zlib
                    start = info.header_offset
                    remote = archive.fp
                    block = remote.fetch(start,min(remote.size-1,start+info.compress_size+1024))
                    name_len, extra_len = struct.unpack_from("<HH",block,26)
                    offset = 30+name_len+extra_len
                    compressed = block[offset:offset+info.compress_size]
                    if len(compressed) != info.compress_size:
                        compressed = remote.fetch(start+offset,start+offset+info.compress_size-1)
                    if info.compress_type == zipfile.ZIP_BZIP2:
                        audio = bz2.decompress(compressed)
                    elif info.compress_type == zipfile.ZIP_DEFLATED:
                        audio = zlib.decompress(compressed,-15)
                    elif info.compress_type == zipfile.ZIP_STORED:
                        audio = compressed
                    else:
                        raise ValueError("unsupported ZIP compression")
                    if zlib.crc32(audio) != info.CRC:
                        raise ValueError("FMA excerpt checksum mismatch")
                else:
                    audio = archive.read(info)
                return {**describe(row,genres), **decode(audio,row["id"])}
            except (OSError,ValueError,RuntimeError,zipfile.BadZipFile,subprocess.SubprocessError) as error:
                print(row["id"],str(error)[:150],flush=True)
                return None
        with ThreadPoolExecutor(args.workers) as pool:
            failures=0
            while len(by_id) < args.limit:
                before=len(by_id)
                batch = list(islice(queue,min(args.workers,args.limit-len(by_id))))
                if not batch:
                    break
                for row in pool.map(process,batch):
                    if not row:
                        continue
                    identity = (row["artist"].casefold(),row["title"].casefold())
                    if identity in unique or row["audio_sha256"] in hashes:
                        (ROOT/"static"/row["preview"].lstrip("/")).unlink(missing_ok=True)
                        continue
                    unique.add(identity)
                    hashes.add(row["audio_sha256"])
                    by_id[row["id"]] = row
                temp = INDEX.with_suffix(".tmp")
                temp.write_text(json.dumps({"tracks":list(by_id.values())},ensure_ascii=False,separators=(",",":")),encoding="utf-8")
                temp.replace(INDEX)
                print(f"Indexed FMA: {len(by_id)}/{args.limit}",flush=True)
                failures = failures+1 if len(by_id)==before else 0
                if failures>=4:
                    raise SystemExit("Stopped after four failed batches. Successful recordings are retained.")


if __name__ == "__main__":
    main()
