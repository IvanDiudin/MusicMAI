"""Generate licensed previews and an acoustic index from verified source records."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from analysis_audio import analyze


def ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *map(str,args)],
                          check=True, stdout=subprocess.PIPE).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    parser.add_argument("audio", type=Path)
    args = parser.parse_args()
    rows = json.loads(args.sources.read_text(encoding="utf-8"))
    for entry in rows:
        audio = args.audio / (entry["id"] + ".mp3")
        start = entry.get("sample_at", 45)
        pcm = ffmpeg("-ss", start, "-i", audio, "-t", 45, "-ac", 1, "-ar", 16000, "-f", "s16le", "-")
        entry["features"] = analyze(pcm)
        preview = entry["id"] + ".mp3"
        ffmpeg("-y", "-ss", start, "-i", audio, "-t", 25, "-map_metadata", "-1",
               "-af", "afade=t=in:d=0.25,afade=t=out:st=24.6:d=0.4",
               "-c:a", "libmp3lame", "-b:a", "96k", ROOT/"static"/"previews"/preview)
        entry["preview"] = "/previews/" + preview
        entry["preview_sha256"] = hashlib.sha256((ROOT/"static"/"previews"/preview).read_bytes()).hexdigest()
        print(entry["title"], entry["features"]["bpm"], entry["features"]["vocal_status"], flush=True)
    (ROOT/"data"/"recordings.json").write_text(json.dumps({"tracks":rows},ensure_ascii=False,indent=2)+"\n",
                                              encoding="utf-8")


if __name__ == "__main__":
    main()
