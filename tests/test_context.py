import base64
from collections import Counter
import io
import unittest
from unittest.mock import patch

from PIL import Image

from contextual import live_weather, semantic_topics, text_context, weather_context
from recommend import catalog, rank
from server import playable, recommend_track, visual_endpoint
from scripts.fma_import import LICENSE


def frame(color):
    data=io.BytesIO()
    Image.new("RGB",(160,120),color).save(data,"JPEG")
    return base64.b64encode(data.getvalue()).decode()


COLD = dict(temperature=-14,cloud=95,wind=16,night=True,precipitation="snow")
WARM = dict(temperature=28,cloud=9,wind=4,night=False,precipitation="none")


class ContextTest(unittest.TestCase):
    def test_photo_and_video_have_different_signal(self):
        blue,amber=frame((7,13,49)),frame((255,211,97))
        photo=visual_endpoint({"kind":"photo","frames":[blue]})
        other=visual_endpoint({"kind":"photo","frames":[amber]})
        video=visual_endpoint({"kind":"video","frames":[blue,blue,amber,amber,blue,amber],"step":.38})
        self.assertIn("cold",photo["tags"])
        self.assertIn("warm",other["tags"])
        self.assertGreater(video["motion"],.3)
        self.assertIn("energetic",video["tags"])
        self.assertNotEqual(rank(None,"",catalog(),sources={"photo":photo})["tracks"][0]["id"],
                            rank(None,"",catalog(),sources={"photo":other})["tracks"][0]["id"])
        with self.assertRaises(ValueError):
            visual_endpoint({"kind":"photo","frames":["!!!!"]})

    def test_weather_status_data_and_live_contract(self):
        raw={"current":dict(temperature_2m=-9,cloud_cover=90,wind_speed_10m=16,is_day=0,
                            weather_code=73,snowfall=.2,rain=0,showers=0,precipitation=.5,time="2026-12-08T22:00")}
        geocoding={"results":[dict(name="Москва",country="Россия",latitude=55.75,longitude=37.62)]}
        calls=[]
        def http(url,params):
            calls.append(params)
            return geocoding if "geocoding" in url else raw
        result=live_weather({"city":"Москва"},http)
        self.assertEqual(result["weather"]["precipitation"],"snow")
        self.assertEqual(result["time"],"2026-12-08T22:00")
        self.assertIn("cloud_cover",calls[1]["current"])
        self.assertNotEqual(rank(None,"",catalog(),sources={"weather":weather_context(COLD)})["tracks"][0]["id"],
                            rank(None,"",catalog(),sources={"weather":weather_context(WARM)})["tracks"][0]["id"])

    def test_text_semantics_and_contrast(self):
        emotions=semantic_topics("Ощущение одиночества в большом городе")
        self.assertIn("melancholy",emotions)
        query=text_context("что-нибудь энергичное, но не слишком агрессивное",{"energetic"},set())
        self.assertLessEqual(query["target"]["energy"],.64)
        self.assertTrue(rank(None,"атмосферная экспериментальная электроника",catalog())["tracks"])

    def test_fusion_uses_each_source_with_measurable_contribution(self):
        photo=visual_endpoint({"kind":"photo","frames":[frame((7,13,49))]})
        video=visual_endpoint({"kind":"video","frames":[frame((7,13,49)),frame((210,210,210))],"step":.38})
        audio=next(t for t in catalog() if t["id"]=="machina")
        video["audio"]=audio["features"]
        with patch("library_store.get",return_value={
            "id":"lib-"+"a"*64,"artist":"","title":"reference","features":audio["features"]}):
            result=recommend_track({"id":"test","query":"зимняя прогулка, меланхолия",
                                    "context":{"weather":COLD,"photo":photo,"video":video}})
            no_photo=recommend_track({"id":"test","query":"зимняя прогулка, меланхолия",
                                      "context":{"weather":COLD,"video":video}})
        expected={"audio","photo","video","weather","text"}
        self.assertEqual({s["source"] for s in result["sources"]},expected)
        top=result["tracks"][0]
        self.assertEqual({s["source"] for s in top["contributions"]},expected)
        self.assertAlmostEqual(sum(s["weight"] for s in result["sources"]),1,places=5)
        self.assertNotEqual([(x["id"],x["score"]) for x in result["tracks"]],
                            [(x["id"],x["score"]) for x in no_photo["tracks"]])
        self.assertTrue(recommend_track({"query":"эмбиент","context":{"weather":{"temperature":"bad"}}})["warnings"])

    def test_deduplication_artist_cap_and_missing_media(self):
        tracks=catalog()
        result=rank(tracks[0]["features"],"",tracks+tracks,limit=8)["tracks"]
        self.assertEqual(len(result),len({(x["artist"],x["title"]) for x in result}))
        self.assertLessEqual(max(Counter(x["artist"] for x in result).values()),2)
        missing=playable({**tracks[0],"preview":"/previews/file-not-indexed.mp3"})
        self.assertEqual((missing["audio_status"],missing["preview"],missing["audio"]),("source","",""))

    def test_fma_licenses_allow_excerpts(self):
        self.assertIsNotNone(LICENSE.fullmatch("https://creativecommons.org/licenses/by-nc-sa/3.0/us/"))
        self.assertIsNone(LICENSE.fullmatch("https://creativecommons.org/licenses/by-nc-nd/4.0/"))
