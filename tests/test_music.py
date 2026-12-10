import base64
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

import numpy as np

from analysis_audio import analyze, RATE, similarity
from recommend import catalog, rank, preferences
import jamendo
import server


def tone(freq):
    t = np.arange(RATE*4)/RATE
    return (14000*np.sin(2*np.pi*freq*t)).astype("<i2").tobytes()


class MusicTest(unittest.TestCase):
    def test_features_use_waveform(self):
        low, high = (analyze(tone(f),voice=False) for f in (190,2600))
        self.assertLess(low["brightness"], high["brightness"])
        self.assertGreater(low["bass"], high["bass"])
        self.assertGreater(similarity(low,low)[0], similarity(low,high)[0])
        self.assertIsNone(low["bpm"])
        with self.assertRaises(ValueError):
            analyze(bytes(4*RATE*2),voice=False)

    def test_pulse_tempo_has_confidence(self):
        t = np.arange(RATE*8) / RATE
        pcm = (16000 * np.exp(-50*(t%.5))*np.sin(2*np.pi*190*t)).astype("<i2").tobytes()
        self.assertAlmostEqual(analyze(pcm,voice=False)["bpm"],120,delta=4)

    def test_text_reorders_audio_candidates(self):
        tracks = catalog()
        seed = next(t for t in tracks if t["id"] == "sneaky-snitch")
        self.assertEqual(rank(seed["features"],"",tracks)["tracks"][0]["id"],seed["id"])
        result = rank(seed["features"],"холодная зимняя ночь, немного меланхолии",tracks)
        self.assertNotEqual(result["tracks"][0]["id"], seed["id"])
        self.assertIn("холодно",result["terms"])
        self.assertEqual(preferences("мрачно, без рэпа, без вокала"),
                         ({"dark"},{"hiphop"},"instrumental"))

    def test_catalog_sources_and_media(self):
        tracks = catalog()
        self.assertGreaterEqual(len(tracks),14)
        self.assertEqual(len({t["id"] for t in tracks}),len(tracks))
        for t in tracks:
            self.assertTrue(t["page"].startswith("https://"))
            self.assertTrue(t["license"].startswith("https://creativecommons.org/"))
            self.assertEqual(len(t["features"]["timbre"]),12)
            path = server.ROOT/"static"/t["preview"].lstrip("/")
            self.assertGreater(path.stat().st_size,50_000,t["title"])

    def test_vocal_index_contains_real_examples_of_both_classes(self):
        tracks = {t["id"]: t["features"] for t in catalog()}
        self.assertEqual(tracks["discipline"]["vocal_status"],"vocal")
        self.assertEqual(tracks["echoplex"]["vocal_status"],"vocal")
        self.assertEqual(tracks["the-long-dark"]["vocal_status"],"instrumental")
        ranked = rank(tracks["discipline"],"с вокалом",catalog())
        self.assertTrue(ranked["tracks"])
        self.assertTrue(all(t["features"]["vocal_status"] == "vocal" for t in ranked["tracks"]))

    def test_jamendo_checks_license_before_processing(self):
        with patch.object(jamendo,"features",return_value={"mock":True}) as analysis:
            row = dict(id=1,name="Provider fixture",artist_name="Fixture",audiodownload_allowed=True,
                       license_ccurl="https://creativecommons.org/licenses/by/4.0/",
                       shareurl="https://www.jamendo.com/track/1",
                       audio="https://mp3.jamendo.com/test",
                       audiodownload="https://mp3.jamendo.com/download")
            self.assertIsNone(jamendo.parse_track({**row,"audiodownload_allowed":False}))
            self.assertIsNone(jamendo.parse_track({**row,"license_ccurl":"https://creativecommons.org/licenses/by-nd/4.0/"}))
            self.assertIsNone(jamendo.parse_track({**row,"audiodownload":"https://example.com/song"}))
            analysis.assert_not_called()
            self.assertEqual(jamendo.parse_track(row)["features"],{"mock":True})
            analysis.assert_called_once()

    def test_http_analysis_and_playable_ranges(self):
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ,{"MUSICMAI_LIBRARY":str(Path(work)/"lib.json")}), server.make_server(0) as srv:
            thread = threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{srv.server_port}"
            def post(path,value):
                req = Request(base+path,data=json.dumps(value).encode(),headers={"Content-Type":"application/json"})
                with urlopen(req,timeout=12) as res: return json.load(res)
            try:
                tid = "lib-"+64*"a"
                data = {"id":tid,"name":"Хаски - Пример.wav","pcm":base64.b64encode(tone(320)).decode()}
                first = post("/api/library",data)["track"]["features"]
                data.update(id="lib-"+64*"b", name="Противоположное название.wav")
                second = post("/api/library",data)["track"]["features"]
                self.assertEqual(first,second)
                self.assertIsInstance(first["voice"],float)
                results = post("/api/recommend",{"id":tid,"query":"мрачная зимняя ночь"})
                song = results["tracks"][0]
                with urlopen(Request(base+song["preview"],headers={"Range":"bytes=0-2047"})) as response:
                    self.assertEqual(response.status,206)
                    self.assertEqual(len(response.read()),2048)
                    self.assertEqual(response.headers.get_content_type(),"audio/mpeg")
            finally:
                srv.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
