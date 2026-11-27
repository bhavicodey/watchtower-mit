"""Unit tests, standard library only:  python -m unittest discover -s tests"""
import io
import json
import os
import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watchtower import agents, ai, config, demo, firms as F, sources  # noqa: E402

VIIRS_CSV = """latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,bright_ti5,frp,daynight
39.79,-121.56,350.1,0.39,0.36,2026-11-25,948,N,VIIRS,h,2.0NRT,290.1,120.5,N
39.791,-121.561,340.0,0.39,0.36,2026-11-25,0950,N,VIIRS,n,2.0NRT,289.0,40.0,N
39.70,-121.80,310.0,0.39,0.36,2026-11-25,2054,N,VIIRS,l,2.0NRT,285.0,,D
"""
MODIS_CSV = """latitude,longitude,brightness,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,bright_t31,frp,daynight
10.0,20.0,320.5,1.0,1.0,2026-11-20,0130,T,MODIS,85,6.1NRT,300.0,15.2,N
"""


class FirmsTests(unittest.TestCase):
    def test_parse_viirs(self):
        d = F.parse_csv(VIIRS_CSV)
        self.assertEqual(len(d), 3)
        self.assertEqual(d[0]["confidence"], {"label": "high", "pct": None})
        self.assertEqual(d[0]["time_utc"], "2026-11-25T09:48Z")  # zero-padded acq_time
        self.assertIsNone(d[2]["frp"])                          # blank FRP stays missing, not 0
        self.assertEqual(d[0]["brightness_k"], 350.1)

    def test_parse_modis_confidence_pct(self):
        d = F.parse_csv(MODIS_CSV)
        self.assertEqual(d[0]["confidence"], {"label": "high", "pct": 85})
        self.assertEqual(d[0]["time_utc"], "2026-11-20T01:30Z")

    def test_parse_errors(self):
        with self.assertRaises(F.FirmsError) as e:
            F.parse_csv("Invalid MAP_KEY.")
        self.assertIn("MAP_KEY", str(e.exception))
        self.assertEqual(F.parse_csv("latitude,longitude,frp\n"), [])
        self.assertEqual(F.parse_csv(""), [])

    def test_resolve_source(self):
        today = date(2026, 11, 27)
        self.assertEqual(F.resolve_source("VIIRS_SNPP_NRT", date(2026, 11, 20), today), ("VIIRS_SNPP_NRT", False))
        self.assertEqual(F.resolve_source("MODIS_NRT", date(2026, 1, 1), today), ("MODIS_SP", True))
        with self.assertRaises(ValueError):
            F.resolve_source("BOGUS", today, today)

    def test_bbox_and_url(self):
        w, s, e, n = F.bbox_from_center(39.76, -121.62, 30)
        self.assertAlmostEqual(n - 39.76, 30 / 111.0, places=4)
        self.assertLess(w, -121.62)
        self.assertGreater(e, -121.62)
        url = F.build_area_url("KEY", "VIIRS_SNPP_NRT", (w, s, e, n), 9, date(2026, 11, 25))
        self.assertTrue(url.endswith("/5/2026-11-25"))  # days clamped to 5

    def test_redact_key(self):
        msg = sources.redact("failed https://firms.modaps.eosdis.nasa.gov/api/area/csv/SECRET123/VIIRS/x/1/2026")
        self.assertNotIn("SECRET123", msg)

    def test_summary_and_cluster(self):
        d = F.parse_csv(VIIRS_CSV)
        s = F.summarize(d, (39.76, -121.62))
        self.assertEqual(s["count"], 3)
        self.assertEqual(s["max_frp"], 120.5)
        self.assertEqual(s["high_intensity"], 2)
        self.assertEqual(s["avg_frp"], 80.2)  # mean of the two known FRPs only
        cl = F.cluster(d, 2.0, (39.76, -121.62))
        self.assertEqual([c["count"] for c in cl], [2, 1])
        self.assertEqual(cl[0]["id"], "C1")
        self.assertEqual(cl[0]["bearing"], "ENE")
        self.assertEqual(F.cluster([], 2.0), [])

    def test_cluster_chain(self):
        # A-B 1.5 km, B-C 1.5 km, A-C 3 km: single linkage joins all three
        pts = [{"lat": 0, "lon": 0}, {"lat": 0, "lon": 0.0135}, {"lat": 0, "lon": 0.027}]
        for p in pts:
            p.update(frp=1.0, confidence={"label": "n"}, time_utc=None)
        self.assertEqual(len(F.cluster(pts, 2.0)), 1)
        self.assertEqual(len(F.cluster(pts, 1.0)), 3)

    def test_filter_radius_and_age(self):
        d = F.parse_csv(VIIRS_CSV)
        self.assertEqual(len(F.filter_radius(d, (39.79, -121.56), 1)), 2)
        now = datetime(2026, 11, 25, 12, 48, tzinfo=timezone.utc)
        self.assertEqual(F.data_age_hours("2026-11-25T09:48Z", now), 3.0)
        self.assertIsNone(F.data_age_hours(None))

    def test_compass(self):
        self.assertEqual(F.compass(0), "N")
        self.assertEqual(F.compass(45), "NE")
        self.assertEqual(F.compass(359), "N")
        self.assertIsNone(F.compass(None))


class SourcesTests(unittest.TestCase):
    def test_overpass_parse(self):
        data = {"elements": [
            {"type": "node", "lat": 1.0, "lon": 1.0, "tags": {"amenity": "hospital", "name": "H"}},
            {"type": "way", "center": {"lat": 1.01, "lon": 1.0}, "tags": {"aeroway": "helipad"}},
            {"type": "node", "tags": {"amenity": "fire_station"}},  # no coords: skipped
        ]}
        out = sources.parse_overpass(data, (1.0, 1.0))
        self.assertEqual([a["type"] for a in out], ["hospital", "helipad"])
        self.assertIsNone(out[1]["name"])  # no invented name
        self.assertIn('around:30000', sources.overpass_query(1, 1, 30000))

    def test_geocode_coordinates_no_network(self):
        self.assertEqual(sources.geocode("39.76, -121.62")[0]["lat"], 39.76)


class AgentTests(unittest.TestCase):
    def ctx(self, **kw):
        d = F.parse_csv(VIIRS_CSV)
        c = {"location": {"name": "Test, CA", "lat": 39.76, "lon": -121.62}, "radius_km": 30,
             "summary": F.summarize(d, (39.76, -121.62)), "clusters": F.cluster(d, 2.0, (39.76, -121.62)),
             "weather": None, "assets": None, "query": {"source": "VIIRS_SNPP_NRT", "date": "2026-11-25", "days": 1}}
        c.update(kw)
        return c

    def test_fact_sheet_says_what_is_missing(self):
        fs = agents.build_fact_sheet(self.ctx())
        self.assertIn("Thermal detections (hotspots): 3", fs)
        self.assertIn("Weather: not in the data", fs)
        self.assertIn("Nearby infrastructure: not in the data", fs)
        self.assertIn("Not in the data: terrain", fs)
        self.assertNotIn("DEMO", fs)
        self.assertIn("DEMO", agents.build_fact_sheet(self.ctx(demo=True)))

    def test_ground_rules(self):
        for phrase in ("Do not invent", "not in the data", "911"):
            self.assertIn(phrase, agents.GROUND_RULES)
        self.assertIn("not an emergency warning", agents.DISCLAIMER)

    def test_build_prompt_includes_dependencies_only(self):
        up = {"fusion": {"text": "FUSION OUT"}, "risk": {"text": "RISK OUT"}}
        system, user = agents.build_prompt("orchestrator", "FACTS", up)
        self.assertIn("FUSION OUT", user)
        self.assertNotIn("RISK OUT", user)
        self.assertIn("Orchestrator", system)

    def test_parse_sections(self):
        text = """**LEVEL:** HIGH
CONFIDENCE: medium
SUMMARY: Hot and windy.
FINDINGS:
- 3 hotspots
- max 120.5 MW
REASONING:
1. Wind toward town
MISSING:
- terrain"""
        s = agents.parse_sections(text)
        self.assertEqual(s["level"], "HIGH")
        self.assertEqual(s["summary"], "Hot and windy.")
        self.assertEqual(s["findings"], ["3 hotspots", "max 120.5 MW"])
        self.assertEqual(s["reasoning"], ["Wind toward town"])
        self.assertEqual(agents.extract_level(s), "HIGH")
        self.assertEqual(agents.extract_level({}, "nothing here"), "UNKNOWN")
        # "Note: x" is not a known label and stays as text
        self.assertIn("preamble", agents.parse_sections("Note: hello"))

    def test_unverified_numbers(self):
        facts = "max 120.5 MW, 3 hotspots, 6.4 km"
        self.assertEqual(agents.unverified_numbers("120.5 MW and 6.4 km, call 911", facts), [])
        self.assertEqual(agents.unverified_numbers("about 4000 acres burned", facts), ["4000"])

    def test_pipeline_order_and_events(self):
        seen = []

        def call(step, system, user, image, on_delta):
            seen.append(step)
            on_delta("text", "x")
            if step == "fusion":
                self.assertEqual(image, "data:image/png;base64,AA==")
            else:
                self.assertIsNone(image)
            return {"text": "LEVEL: LOW\nSUMMARY: ok", "thinking": "", "ms": 5}

        events = []
        res = agents.run_pipeline(self.ctx(image="data:image/png;base64,AA=="), call, events.append)
        self.assertEqual(seen[:2], ["fusion", "orchestrator"])
        self.assertEqual(seen[-2:], ["plan", "command"])
        self.assertEqual(set(seen[2:5]), {"context", "risk", "jurisdiction"})
        self.assertEqual(res["risk"]["level"], "LOW")
        self.assertEqual(events[0]["type"], "facts")
        self.assertEqual(events[-1]["type"], "done")
        self.assertTrue(any(e["type"] == "delta" for e in events))

    def test_pipeline_keeps_going_after_error(self):
        def call(step, *a):
            if step == "context":
                raise ai.AIError("boom")
            return {"text": "SUMMARY: ok", "ms": 1}
        events = []
        res = agents.run_pipeline(self.ctx(), call, events.append)
        self.assertEqual(res["context"]["error"], "boom")
        self.assertIn("summary", res["command"]["sections"])


class DemoTests(unittest.TestCase):
    def test_demo_loads_and_is_labelled(self):
        d = demo.load()
        self.assertTrue(d["demo"])
        self.assertIn("Demo", d["label"])
        self.assertEqual(d["summary"]["count"], 24)
        self.assertEqual(set(d["_outputs"]), {s for s, _ in agents.STEPS})
        self.assertNotIn("_outputs", demo.public(d))

    def test_demo_answers_only_use_fact_sheet_numbers(self):
        d = demo.load()
        facts = agents.build_fact_sheet({**demo.public(d), "demo": True})
        for step, text in d["_outputs"].items():
            self.assertEqual(agents.unverified_numbers(text, facts), [], step)

    def test_demo_pipeline_runs_fast(self):
        d = demo.load()
        events = list(agents.stream_pipeline({**demo.public(d), "demo": True}, demo.make_caller(d, speed=0)))
        done = [e for e in events if e["type"] == "step" and e["status"] == "done"]
        self.assertEqual(len(done), 7)


class AITests(unittest.TestCase):
    def settings(self, **kw):
        s = config.Settings.__new__(config.Settings)
        s.provider, s.anthropic_key, s.model = "claude", "sk-test", "claude-opus-5-5"
        s.effort, s.show_thinking = "low", True
        s.cerebras_key, s.cerebras_model, s.cerebras_reasoning_effort = None, "qwen-3.8-27b", "low"
        s.cerebras_base_url = "https://api.cerebras.ai/v1"
        s.__dict__.update(kw)
        return s

    def test_claude_request_shape(self):
        body = ai.claude_request(self.settings(), "SYS", "USER", "data:image/jpeg;base64,QUJD", 1000)
        self.assertEqual(body["model"], "claude-opus-5-5")
        self.assertEqual(body["system"], "SYS")
        self.assertNotIn("temperature", body)
        self.assertEqual(body["thinking"], {"type": "adaptive", "display": "summarized"})
        self.assertEqual(body["output_config"], {"effort": "low"})
        img, txt = body["messages"][0]["content"]
        self.assertEqual(img["source"], {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"})
        self.assertEqual(txt, {"type": "text", "text": "USER"})
        body2 = ai.claude_request(self.settings(show_thinking=False, effort=""), "S", "U", None, 10)
        self.assertNotIn("thinking", body2)
        self.assertNotIn("output_config", body2)

    def test_missing_key(self):
        with self.assertRaises(ai.AIError) as e:
            ai.complete(self.settings(anthropic_key=None), "s", "u")
        self.assertIn("ANTHROPIC_API_KEY", str(e.exception))
        with self.assertRaises(ai.AIError):
            ai.complete(self.settings(provider="cerebras"), "s", "u")

    def test_claude_http_streaming(self):
        sse = [
            'event: message_start', 'data: {"type":"message_start","message":{"model":"claude-opus-5-5"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"hmm"}}',
            'data: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"SUMMARY: "}}',
            'data: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"ok"}}',
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":7}}',
        ]

        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["headers"] = dict(req.header_items())
            captured["body"] = json.loads(req.data)
            return Resp(("\n".join(sse) + "\n").encode())

        deltas = []
        with mock.patch.object(ai.urllib.request, "urlopen", fake_urlopen):
            out = ai._claude_http(self.settings(), "S", "U", None, 100, lambda k, t: deltas.append((k, t)))
        self.assertEqual(out["text"], "SUMMARY: ok")
        self.assertEqual(out["thinking"], "hmm")
        self.assertEqual(out["tokens"], 7)
        self.assertTrue(captured["body"]["stream"])
        self.assertEqual(captured["headers"].get("X-api-key"), "sk-test")
        self.assertIn(("text", "ok"), deltas)

    def test_cerebras_request(self):
        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_urlopen(req, timeout=None):
            body = json.loads(req.data)
            assert body["model"] == "qwen-3.8-27b"
            assert req.full_url.endswith("/chat/completions")
            return Resp(json.dumps({"choices": [{"message": {"content": "SUMMARY: hi", "reasoning": "r"}}],
                                    "usage": {"completion_tokens": 3}}).encode())
        with mock.patch.object(ai.urllib.request, "urlopen", fake_urlopen):
            out = ai.complete(self.settings(provider="cerebras", cerebras_key="c"), "S", "U")
        self.assertEqual(out["text"], "SUMMARY: hi")
        self.assertEqual(out["provider"], "cerebras")


class ConfigTests(unittest.TestCase):
    def test_parse_env(self):
        env = config.parse_env('# c\nexport A=1\nB="two words"\nC=x # note\n\nbad line\n')
        self.assertEqual(env, {"A": "1", "B": "two words", "C": "x"})

    def test_placeholders_ignored_and_aliases(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "replace-with-key", "CERBRAS_API_KEY": "real"}, clear=True):
            self.assertIsNone(config.get_key("ANTHROPIC_API_KEY"))
            self.assertEqual(config.get_key("CEREBRAS_API_KEY"), "real")

    def test_public_has_no_keys(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-secret", "FIRMS_MAP_KEY": "firmsecret"}, clear=True), \
             mock.patch.object(config, "load_env_file", lambda *a: None):
            s = config.Settings()
            pub = json.dumps(s.public())
        self.assertNotIn("secret", pub)
        self.assertIn('"ai_ready": true', pub)
        self.assertIn("claude-opus-5-5", pub)


if __name__ == "__main__":
    unittest.main()
