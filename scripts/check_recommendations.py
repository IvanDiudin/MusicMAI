"""Re-analyze six real licensed previews and compare their top-five results."""
import itertools
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from analysis_audio import analyze
from recommend import catalog,rank

SEEDS=(
    ("хип-хоп","fma-058207"),("эмбиент","snowfall"),("пост-панк","fma-091223"),
    ("IDM","fma-054563"),("акустическая / фолк","fma-029476"),("индастриал-рок","discipline"),
)


def run():
    tracks=catalog()
    lookup={t["id"]:t for t in tracks}
    sets={}
    for genre,key in SEEDS:
        track=lookup[key]
        clip=ROOT/"static"/track["preview"].lstrip("/")
        pcm=subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(clip),"-t","45","-ac","1","-ar","16000","-f","s16le","-"],
                           capture_output=True,check=True,timeout=20).stdout
        reference=analyze(pcm)
        items=rank(reference,"",[t for t in tracks if t["id"]!=key],limit=5)["tracks"]
        sets[genre]={item["id"] for item in items}
        assert len(sets[genre])==5,genre
        print(f'{genre} | {track["artist"]} — {track["title"]} | '+", ".join(t["title"] for t in items))
    overlaps=[(len(a&b),i,j) for (i,a),(j,b) in itertools.combinations(sets.items(),2)]
    largest=max(overlaps)
    print(f"Max intersection top 5: {largest[0]}/5 ({largest[1]} vs {largest[2]}).")
    print(f"Mean intersection top 5: {sum(c for c,_,_ in overlaps)/len(overlaps):.2f}/5, {len(overlaps)} pairs.")
    assert largest[0] <= 3,"Contrasting recordings received excessive overlap"


if __name__=="__main__":
    run()
