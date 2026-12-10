"""Contract handoff and recovery tests on the production coordinator."""
import base64
import json
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import agents
import recommend
from agents import (
    AudioAgent, AudioResult, ContextAgent, RecommendationAgent,
    RecommendationTask, VisualTask,
)
from coordinator import CoordinatorAgent
from recommend import catalog, prepare_text, rank
from server import make_server
from test_context import COLD, frame


class AgentTest(unittest.TestCase):
    def setUp(self):
        track = catalog()[0]
        self.audio = AudioResult(track["features"],track["preview_sha256"])

    @staticmethod
    def events(logs):
        return [json.loads(entry.getMessage()) for entry in logs.records]

    def test_coordinator_passes_real_outputs_into_next_task(self):
        audio = AudioAgent()
        context = ContextAgent()
        recommender = RecommendationAgent()
        coordinator = CoordinatorAgent(audio,context,recommender)
        with patch.object(audio,"reference",return_value=self.audio), \
             patch.object(context,"prepare",wraps=context.prepare) as interpret, \
             patch.object(recommender,"recommend",wraps=recommender.recommend) as select, \
             patch("recommend.text_context",wraps=recommend.text_context) as text_model, \
             self.assertLogs("musicmai.agents",level="INFO") as logs:
            result = coordinator.recommend({"id":"private-id","query":"мрачная ночь без слов",
                                            "context":{"weather":COLD}})
        task = select.call_args.args[0]
        self.assertIsInstance(task,RecommendationTask)
        self.assertIs(task.audio,self.audio)
        self.assertEqual(task.context.intent.voice,"instrumental")
        self.assertIn("cold",task.context.sources["weather"]["tags"])
        self.assertEqual(interpret.call_count,1)
        self.assertEqual(text_model.call_count,1, "The ranker must consume the prepared text")
        self.assertEqual({source["source"] for source in result["sources"]},{"audio","weather","text"})
        events = self.events(logs)
        self.assertEqual([(e["sender"],e["receiver"],e["contract"]) for e in events if e["event"]=="handoff"],[
            ("AudioAgent","RecommendationAgent","AudioResult"),
            ("ContextAgent","RecommendationAgent","ContextResult"),
        ])
        self.assertEqual([e["receiver"] for e in events if e["event"]=="dispatch"],
                         ["AudioAgent","ContextAgent","RecommendationAgent"])
        self.assertTrue(all(e["request_id"]==coordinator.request_id for e in events))
        self.assertNotIn("private-id"," ".join(logs.output))
        self.assertNotIn("мрачная ночь"," ".join(logs.output))

    def test_video_audio_is_forwarded_or_frames_continue(self):
        audio = AudioAgent()
        context = ContextAgent()
        coordinator = CoordinatorAgent(audio,context)
        body={"kind":"video","frames":[frame((5,10,40))],"pcm":base64.b64encode(b"sample").decode()}
        with patch.object(audio,"analyze",return_value=self.audio), \
             patch.object(context,"visual",wraps=context.visual) as visual, \
             self.assertLogs("musicmai.agents",level="INFO") as logs:
            result = coordinator.visual(body)
        self.assertIsInstance(visual.call_args.args[0],VisualTask)
        self.assertIs(visual.call_args.args[0].audio,self.audio)
        self.assertIs(result["audio"],self.audio.features)
        self.assertTrue(any(e["event"]=="handoff" and e["receiver"]=="ContextAgent"
                            for e in self.events(logs)))
        with patch.object(audio,"analyze",side_effect=RuntimeError("private bytes")), \
             self.assertLogs("musicmai.agents",level="INFO") as logs:
            result=coordinator.visual(body)
        self.assertIn("cold",result["tags"])
        self.assertNotIn("audio",result)
        self.assertTrue(result["warnings"])
        self.assertIn("analysis_failed"," ".join(logs.output))
        self.assertNotIn("private bytes"," ".join(logs.output))
        with patch("visual.detect",side_effect=Exception("model error")):
            photo=coordinator.visual({"kind":"photo","frames":body["frames"]})
        self.assertIn("cold",photo["tags"])
        self.assertTrue(photo["warnings"])

    def test_recoverable_sources_do_not_discard_successful_ones(self):
        coordinator=CoordinatorAgent()
        with patch.object(coordinator.audio,"reference",side_effect=OSError("private path")), \
             self.assertLogs("musicmai.agents",level="INFO") as logs:
            result=coordinator.recommend({"id":"broken-audio","query":"эмбиент",
                "context":{"weather":{"temperature":"bad"},"photo":{"tags":{"cold":1}}}})
        self.assertEqual({s["source"] for s in result["sources"]},{"text","photo"})
        self.assertEqual(len(result["warnings"]),2)
        self.assertTrue(result["tracks"])
        self.assertNotIn("private path"," ".join(logs.output))
        with patch("agents.prepare_text",side_effect=RuntimeError):
            result=coordinator.recommend({"query":"эмбиент","context":{"weather":COLD}})
        self.assertEqual([s["source"] for s in result["sources"]],["weather"])
        self.assertIn("Текст не удалось обработать",result["warnings"][0])

    def test_audio_only_dispatch_skips_context_agent(self):
        coordinator=CoordinatorAgent()
        with patch.object(coordinator.audio,"reference",return_value=self.audio), \
             patch.object(coordinator.context,"prepare") as context:
            result=coordinator.recommend({"id":"existing"})
        context.assert_not_called()
        self.assertEqual([s["source"] for s in result["sources"]],["audio"])

    def test_legacy_rank_input_equals_prepared_input(self):
        tracks=catalog()
        query="холодная ночь без вокала"
        sources={"weather":agents.weather_context(COLD)}
        legacy=rank(self.audio.features,query,tracks,sources=sources)
        prepared=rank(self.audio.features,"",tracks,sources=sources,prepared_text=prepare_text(query))
        self.assertEqual(legacy,prepared)

    def test_each_mode_and_full_handoff_over_http(self):
        keys={"tracks","terms","exclude","voice","sources","status","searched","warnings"}
        library_row={"id":"lib-"+"a"*64,"artist":"","title":"","features":self.audio.features}
        with make_server(0) as server, patch("library_store.get",return_value=library_row):
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            base=f"http://127.0.0.1:{server.server_port}"

            def post(path, body):
                request=Request(base+path,data=json.dumps(body).encode(),
                                headers={"Content-Type":"application/json"})
                with urlopen(request,timeout=15) as response:
                    return json.load(response),response.headers.get("X-MusicMAI-Trace-Id")

            try:
                photo,_=post("/api/context/visual",{"kind":"photo","frames":[frame((5,10,40))]})
                video,_=post("/api/context/visual",{"kind":"video","frames":[frame((5,10,40))]})
                weather,_=post("/api/context/manual-weather",COLD)
                self.assertIn("cold",weather["tags"])
                modes={"audio":{"id":"reference"},"text":{"query":"эмбиент"},
                       "photo":{"context":{"photo":photo}},"video":{"context":{"video":video}},
                       "weather":{"context":{"weather":COLD}}}
                traces=set()
                for kind,body in modes.items():
                    with self.subTest(kind=kind):
                        result,trace=post("/api/recommend",body)
                        self.assertEqual(set(result),keys)
                        self.assertEqual([s["source"] for s in result["sources"]],[kind])
                        self.assertTrue(result["tracks"])
                        self.assertRegex(trace,r"^[0-9a-f]{32}$")
                        traces.add(trace)
                self.assertEqual(len(traces),5)
                with patch("agents.live_weather",side_effect=OSError), self.assertRaises(HTTPError) as raised:
                    post("/api/context/weather",{"city":"Москва"})
                self.assertEqual(raised.exception.code,502)
                self.assertIn("вручную",json.load(raised.exception)["error"])
                with self.assertLogs("musicmai.agents",level="INFO") as logs:
                    all_modes,trace=post("/api/recommend",{"id":"reference","query":"эмбиент",
                        "context":{"photo":photo,"video":video,"weather":COLD}})
                self.assertEqual({s["source"] for s in all_modes["sources"]},set(modes))
                self.assertTrue(all(e["request_id"]==trace for e in self.events(logs)))
            finally:
                server.shutdown()
                thread.join()
