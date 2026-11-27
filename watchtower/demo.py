"""Bundled demo scenario: synthetic FIRMS-shaped data plus pre-written AI
answers, so Watchtower can be shown with no API keys."""
from __future__ import annotations

import json
import re
import time

from . import firms as F
from .config import ROOT

DATA = ROOT / "data"


def load() -> dict:
    scen = json.loads((DATA / "demo_scenario.json").read_text(encoding="utf-8"))
    loc = scen["location"]
    center = (loc["lat"], loc["lon"])
    dets = F.filter_radius(F.parse_csv((DATA / "demo_firms.csv").read_text(encoding="utf-8")),
                           center, scen["radius_km"])
    assets = []
    for a in scen["assets"]:
        a = dict(a)
        a["dist_km"] = round(F.haversine_km(center[0], center[1], a["lat"], a["lon"]), 1)
        assets.append(a)
    assets.sort(key=lambda a: a["dist_km"])
    return {
        "demo": True,
        "label": scen["label"],
        "note": scen["note"],
        "location": loc,
        "radius_km": scen["radius_km"],
        "query": scen["query"],
        "detections": dets,
        "summary": F.summarize(dets, center),
        "clusters": F.cluster(dets, 2.0, center),
        "weather": scen["weather"],
        "assets": assets,
        "_outputs": scen["outputs"],
        "_thinking": scen["thinking"],
        "_ms": scen["ms"],
    }


def public(scen: dict) -> dict:
    return {k: v for k, v in scen.items() if not k.startswith("_")}


def make_caller(scen: dict, speed: float = 1.0):
    """A stand-in for the Cerebras call that returns the canned answers."""
    def call(step, system, user_text, image=None, on_delta=None):
        ms = scen["_ms"].get(step, 300)
        text = scen["_outputs"][step]
        # Replay the canned text in small pieces so Demo feels like streaming.
        words = re.split(r"(\s+)", text)
        chunk = max(1, len(words) // 12)
        for i in range(0, len(words), chunk):
            if on_delta:
                on_delta("text", "".join(words[i:i + chunk]))
            time.sleep(ms / 1000.0 * speed / 12)
        return {"text": scen["_outputs"][step], "thinking": scen["_thinking"].get(step, ""),
                "ms": ms, "tokens": None, "model": "demo (pre-written)"}
    return call
