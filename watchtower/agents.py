"""The Watchtower reasoning pipeline.

Seven agents, same roles as the original watchtowerV2 app (the model call
itself lives behind watchtower/ai.py, so Claude or Cerebras can be used):

  1 fusion        Detection fusion   (FIRMS + optional uploaded image)
  2 orchestrator  Event orchestrator (what needs analysing, key unknowns)
  3 context       Environment        (weather + what the data cannot tell us)
  4 risk          Risk evaluator     (LOW / MEDIUM / HIGH / CRITICAL / UNKNOWN)
  5 jurisdiction  Jurisdiction       (who is likely responsible; verify)
  6 plan          Response planner
  7 command       Dispatch brief     (short, for a human decision-maker)

Steps 3-5 depend only on 1-2, so they run in parallel.

Every agent gets the same deterministic FACT SHEET built from the data, and a
shared ground-rules prompt that forbids inventing facts.
"""
from __future__ import annotations

import queue
import re
import threading
import time

from . import firms as F

STEPS = [
    ("fusion", "Detection fusion"),
    ("orchestrator", "Orchestrator"),
    ("context", "Environment"),
    ("risk", "Risk"),
    ("jurisdiction", "Jurisdiction"),
    ("plan", "Response plan"),
    ("command", "Dispatch brief"),
]

RISK_LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")

DISCLAIMER = ("Satellite detections arrive with a delay (often about 3 hours or more after the "
              "satellite pass) and can miss fires under cloud or smoke, or flag hot non-fire "
              "sources. Watchtower is a decision-support prototype, not an emergency warning "
              "system. Follow local officials. In an emergency call 911 (or your local "
              "emergency number).")

GROUND_RULES = """You are one stage of Watchtower, a wildfire decision-support tool.
Ground rules, which override everything else:
1. Use ONLY the FACT SHEET and the earlier stage outputs you are given. Do not invent fire names, incident names, unit IDs, road names, evacuation zones, place names, agencies' local station names, numbers, acreage, containment or casualties.
2. If something is not in the data, say "not in the data" and list it under MISSING. Never guess a number.
3. Satellite hotspots are delayed and are not confirmation of a fire. Say "hotspots" or "thermal detections", not "the fire" as fact.
4. You may give general wildfire knowledge (for example "low humidity dries fuels") but label it as general knowledge, not as an observation.
5. You support human responders; you do not issue orders to the public. Anything for the public should point to local officials and 911.
6. Write in plain language a 15-year-old can follow. Be brief.
Answer using EXACTLY the labelled sections requested, each label on its own line followed by a colon."""

FORMAT_COMMON = """SUMMARY: one or two sentences.
FINDINGS:
- bullet points of what the data shows (cite the numbers from the fact sheet)
REASONING:
- bullet points explaining, step by step in plain language, how you got from the data to your summary
MISSING:
- bullet points of what is unknown or not in the data"""

PROMPTS = {
    "fusion": ("You are the Detection Fusion agent. Combine the FIRMS thermal detections"
               " (and the uploaded image, if one is attached) into ONE description of what"
               " the sensors show. If an image is attached, describe only what is visible"
               " (smoke, burn scars, cloud) and say whether it is consistent with the hotspots."
               " If there are zero detections, say so plainly.\n"
               "Use these sections:\n" + FORMAT_COMMON + "\nSIGNAL: one of NONE, WEAK, MODERATE, STRONG"),
    "orchestrator": ("You are the Orchestrator. Break this event into the analyses a responder"
                     " would need next, and list the key unknowns.\n"
                     "Use these sections:\n" + FORMAT_COMMON + "\nTASKS:\n- numbered list of analyses needed"),
    "context": ("You are the Environment agent. Explain how the weather in the fact sheet"
                " could affect these hotspots (wind direction means where wind comes FROM;"
                " smoke and fire tend to move the opposite way). Terrain and fuel are NOT in"
                " the data; say so.\n"
                "Use these sections:\n" + FORMAT_COMMON + "\nDOWNWIND: compass direction the wind is blowing toward, or not in the data"),
    "risk": ("You are the Risk evaluator. Judge severity and how fast this could escalate,"
             " based only on the data. Use UNKNOWN if there is too little data.\n"
             "Use these sections:\nLEVEL: one word from LOW, MEDIUM, HIGH, CRITICAL, UNKNOWN\n"
             "CONFIDENCE: low, medium or high (how sure you are, given the data gaps)\n" + FORMAT_COMMON),
    "jurisdiction": ("You are the Jurisdiction agent. From the location name and coordinates in"
                     " the fact sheet, say which TYPES of authority are usually responsible"
                     " (for example a state forestry or fire agency, county sheriff for"
                     " evacuations, a federal land agency if on federal land). Name an agency"
                     " only if the location makes it clear (for example the state is named);"
                     " say it must be verified. Do not invent station names.\n"
                     "Use these sections:\n" + FORMAT_COMMON + "\nAUTHORITIES:\n- bullet list, each marked (verify)"),
    "plan": ("You are the Response planner. Using all earlier stages, draft a response plan for"
             " a human incident lead to review. Use the nearby infrastructure from the fact"
             " sheet by type and distance (names only if given). Do not invent resources,"
             " unit counts or evacuation zones.\n"
             "Use these sections:\n" + FORMAT_COMMON + "\nACTIONS:\n- numbered list, most urgent first, each with why"),
    "command": ("You are the Dispatch brief agent. Turn the plan into a short brief a duty"
                " officer could read in 20 seconds. It is a draft for a human, not an order.\n"
                "Use these sections:\nPRIORITY: LOW, MEDIUM, HIGH or CRITICAL plus 3-6 words\n"
                "OBJECTIVE: one sentence\nACTIONS:\n- 3 to 5 bullets\nVERIFY FIRST:\n- 2 to 4 bullets of what a human must confirm\n"
                "PUBLIC: one sentence pointing the public to local officials and 911\n"
                "REASONING:\n- 2 to 4 bullets"),
}

DEPENDS = {
    "fusion": [],
    "orchestrator": ["fusion"],
    "context": ["fusion", "orchestrator"],
    "risk": ["fusion", "orchestrator"],
    "jurisdiction": ["fusion"],
    "plan": ["fusion", "orchestrator", "context", "risk", "jurisdiction"],
    "command": ["plan", "risk"],
}

# Thinking counts toward max_tokens on Claude, so leave generous room.
MAX_TOKENS = {"fusion": 4000, "orchestrator": 3000, "context": 3000, "risk": 3000,
              "jurisdiction": 3000, "plan": 5000, "command": 3000}


# ------------------------------------------------------------------ facts

def _fmt(v, unit="", nd=1):
    if v is None:
        return "not in the data"
    if isinstance(v, float):
        v = round(v, nd)
    return f"{v}{unit}"


def build_fact_sheet(ctx: dict) -> str:
    """Deterministic text describing exactly what Watchtower knows."""
    loc = ctx.get("location") or {}
    s = ctx.get("summary") or {}
    clusters = ctx.get("clusters") or []
    w = ctx.get("weather")
    assets = ctx.get("assets")
    lines = ["FACT SHEET"]
    if ctx.get("demo"):
        lines.append("DATA MODE: DEMO. These are synthetic sample detections shaped like FIRMS data, not a real observation.")
    lines.append(f"Area searched: {loc.get('name') or 'unnamed point'}; centre {loc.get('lat', 0):.4f}, {loc.get('lon', 0):.4f}; radius {ctx.get('radius_km')} km")
    q = ctx.get("query") or {}
    if q:
        lines.append(f"Satellite source: {q.get('source')}; date {q.get('date')}; days covered {q.get('days')}")
    lines.append(f"Thermal detections (hotspots): {s.get('count', 0)}")
    if s.get("count"):
        lines.append(f"Fire radiative power (FRP): average {_fmt(s.get('avg_frp'), ' MW')}, max {_fmt(s.get('max_frp'), ' MW')}, total {_fmt(s.get('total_frp'), ' MW')}")
        lines.append(f"Detections above {F.HIGH_INTENSITY_FRP:g} MW: {s.get('high_intensity')}")
        c = s.get("confidence") or {}
        lines.append(f"Detection confidence labels: high {c.get('high', 0)}, nominal {c.get('nominal', 0)}, low {c.get('low', 0)}, unknown {c.get('unknown', 0)}")
        lines.append(f"First detection {s.get('first_utc') or 'not in the data'}; latest {s.get('last_utc') or 'not in the data'} (UTC)")
        if ctx.get("age_hours") is not None:
            lines.append(f"Latest detection is about {ctx['age_hours']} hours old at analysis time")
        lines.append(f"Nearest detection to centre: {_fmt(s.get('nearest_km'), ' km')}")
        lines.append(f"Hotspot clusters (detections within 2 km chained together): {len(clusters)}")
        for c in clusters[:8]:
            lines.append(f"  {c['id']}: {c['count']} detections, max FRP {_fmt(c.get('max_frp'), ' MW')}, total FRP {_fmt(c.get('total_frp'), ' MW')}, "
                         f"span about {c.get('span_km')} km, {c.get('dist_km')} km {c.get('bearing')} of centre, "
                         f"latest {c.get('last_utc') or 'n/a'}")
        if len(clusters) > 8:
            lines.append(f"  ...and {len(clusters) - 8} smaller clusters")
    if w:
        lines.append(f"Weather now ({w.get('source', 'forecast model')}, {w.get('observed_utc') or 'time n/a'} UTC): "
                     f"temperature {_fmt(w.get('temp_c'), ' C')}, relative humidity {_fmt(w.get('rh'), '%')}, "
                     f"wind {_fmt(w.get('wind_kmh'), ' km/h')} from {w.get('wind_from') or 'n/a'} ({_fmt(w.get('wind_dir'), ' deg')}), "
                     f"gusts {_fmt(w.get('gust_kmh'), ' km/h')}, precipitation {_fmt(w.get('precip_mm'), ' mm')}")
    else:
        lines.append("Weather: not in the data (lookup failed or skipped)")
    if assets is None:
        lines.append("Nearby infrastructure: not in the data (lookup failed or skipped)")
    else:
        by = {}
        for a in assets:
            by.setdefault(a.get("type", "other"), []).append(a)
        lines.append(f"Nearby infrastructure from OpenStreetMap (may be incomplete): {len(assets)} sites")
        for t, items in sorted(by.items()):
            near = items[0]
            nm = near.get("name") or "unnamed"
            lines.append(f"  {t}: {len(items)}; nearest '{nm}' at {_fmt(near.get('dist_km'), ' km')} from centre")
    lines.append("Not in the data: terrain/slope, fuel type and moisture, fire perimeter, acreage, containment, evacuation orders, road status, people or structures affected, official incident name.")
    if ctx.get("has_image"):
        lines.append("An image was uploaded by the user (source and time unknown).")
    return "\n".join(lines)


# ------------------------------------------------------------------ parsing

_LABEL = re.compile(r"^\s*(?:[#*>\s]*)?([A-Z][A-Z /]{1,24}[A-Z])\s*\**\s*:\s*\**\s*(.*)$")


def parse_sections(text: str) -> dict:
    """Split 'LABEL: value' blocks into {label_lower: str | [bullets]}.

    Bullet lines (-, *, 1.) under a label become a list. Unlabelled text
    before the first label goes into 'preamble'.
    """
    out: dict = {}
    current = "preamble"
    buf: dict = {current: []}
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        m = _LABEL.match(line)
        if m and m.group(1).strip() in KNOWN_LABELS:
            current = m.group(1).strip().lower()
            buf.setdefault(current, [])
            if m.group(2).strip():
                buf[current].append(m.group(2).strip())
            continue
        if line.strip():
            buf.setdefault(current, []).append(line.strip())
    for k, lines in buf.items():
        if not lines:
            continue
        bullets = [re.sub(r"^(?:[-*•]|\d+[.)])\s*", "", l).strip() for l in lines]
        is_list = any(re.match(r"^(?:[-*•]|\d+[.)])\s+", l) for l in lines)
        out[k] = [b for b in bullets if b] if (is_list or len(lines) > 1) else bullets[0]
    return out


KNOWN_LABELS = {"SUMMARY", "FINDINGS", "REASONING", "MISSING", "SIGNAL", "TASKS", "DOWNWIND",
                "LEVEL", "CONFIDENCE", "AUTHORITIES", "ACTIONS", "PRIORITY", "OBJECTIVE",
                "VERIFY FIRST", "PUBLIC"}


def extract_level(sections: dict, text: str = "") -> str:
    for src in (sections.get("level"), sections.get("priority"), text):
        if not src:
            continue
        s = " ".join(src) if isinstance(src, list) else str(src)
        s = s.upper()
        for lvl in RISK_LEVELS:
            if re.search(rf"\b{lvl}\b", s):
                return lvl
    return "UNKNOWN"


_NUM = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w])")


def unverified_numbers(output: str, sources: str) -> list:
    """Numbers in the model output that do not appear in the facts or earlier
    stages. A cheap honesty check shown in the UI; not proof of error."""
    known = set()
    for n in _NUM.findall(sources or ""):
        known.add(n)
        try:
            f = float(n)
            known.add(f"{f:g}")
            known.add(str(round(f)))
            known.add(f"{f:.1f}")
        except ValueError:
            pass
    ignore = {"911", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "15", "20", "24", "112", "999"}
    bad = []
    for n in _NUM.findall(output or ""):
        if n in known or n in ignore:
            continue
        try:
            if f"{float(n):g}" in known:
                continue
        except ValueError:
            pass
        if n not in bad:
            bad.append(n)
    return bad


# ------------------------------------------------------------------ prompts

def build_prompt(step: str, fact_sheet: str, upstream: dict) -> tuple:
    """Provider-neutral prompt: (system, user_text). The image, if any, is
    attached by the provider to the fusion step only."""
    parts = [fact_sheet]
    for dep in DEPENDS[step]:
        if dep in upstream and upstream[dep].get("text"):
            parts.append(f"--- OUTPUT OF {dict(STEPS)[dep].upper()} STAGE ---\n{upstream[dep]['text']}")
    return GROUND_RULES + "\n\n" + PROMPTS[step], "\n\n".join(parts)


# ------------------------------------------------------------------ pipeline

def finish_step(step: str, raw: dict, sources_text: str) -> dict:
    sections = parse_sections(raw["text"])
    out = dict(raw)
    out["sections"] = sections
    if step in ("risk", "command"):
        out["level"] = extract_level(sections, raw["text"] if step == "risk" else "")
    if not raw["text"]:
        out["warning"] = "The model returned an empty answer."
    out["unverified_numbers"] = unverified_numbers(raw["text"], sources_text)
    return out


def run_pipeline(ctx: dict, call, emit) -> dict:
    """Run all steps.

    `call(step, system, user_text, image, on_delta)` returns the raw model
    dict ({text, thinking, ms, ...}); on_delta(kind, text) streams tokens.
    `emit(event)` receives progress events. Returns all step results."""
    facts = build_fact_sheet(ctx)
    emit({"type": "facts", "text": facts})
    results: dict = {}
    lock = threading.Lock()
    t_start = time.perf_counter()

    def run(step):
        emit({"type": "step", "id": step, "status": "running"})
        upstream_text = facts + "\n" + "\n".join(results[d]["text"] for d in DEPENDS[step] if d in results)
        try:
            system, user_text = build_prompt(step, facts, results)
            image = ctx.get("image") if step == "fusion" else None
            on_delta = lambda kind, text: emit({"type": "delta", "id": step, "kind": kind, "text": text})
            raw = call(step, system, user_text, image, on_delta)
            res = finish_step(step, raw, upstream_text)
            with lock:
                results[step] = res
            emit({"type": "step", "id": step, "status": "done", "result": res})
        except Exception as e:  # keep going so the user sees partial results
            res = {"text": "", "sections": {}, "error": str(e), "ms": 0}
            with lock:
                results[step] = res
            emit({"type": "step", "id": step, "status": "error", "error": str(e)})

    run("fusion")
    run("orchestrator")
    threads = [threading.Thread(target=run, args=(s,)) for s in ("context", "risk", "jurisdiction")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    run("plan")
    run("command")
    elapsed = round((time.perf_counter() - t_start) * 1000)
    model_ms = sum(r.get("ms", 0) for r in results.values())
    emit({"type": "done", "elapsed_ms": elapsed, "model_ms": model_ms})
    return results


def stream_pipeline(ctx: dict, call):
    """Generator of events, running the pipeline in a background thread."""
    q: queue.Queue = queue.Queue()
    sentinel = object()

    def worker():
        try:
            run_pipeline(ctx, call, q.put)
        except Exception as e:
            q.put({"type": "fatal", "error": str(e)})
        finally:
            q.put(sentinel)

    threading.Thread(target=worker, daemon=True).start()
    while True:
        ev = q.get()
        if ev is sentinel:
            break
        yield ev
