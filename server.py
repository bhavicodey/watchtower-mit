"""Watchtower local server. Standard library only.

    python server.py            # then open http://localhost:8000

API keys are read from .env (see .env.example) and never sent to the browser.
"""
from __future__ import annotations

import json
import os
import mimetypes
import re
import sys
import threading
import traceback
import webbrowser
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from watchtower import agents, ai, demo, firms as F, sources
from watchtower.config import ROOT, Settings

STATIC = ROOT / "static"
MAX_BODY = 12 * 1024 * 1024
SETTINGS = Settings()
DEMO = demo.load()


class BadRequest(Exception):
    pass


def _float(qs, name, lo, hi):
    try:
        v = float(qs[name][0])
    except (KeyError, ValueError, IndexError):
        raise BadRequest(f"'{name}' must be a number.")
    if not lo <= v <= hi:
        raise BadRequest(f"'{name}' must be between {lo} and {hi}.")
    return v


def api_firms(qs):
    if not SETTINGS.firms_key:
        raise BadRequest("No FIRMS_MAP_KEY in .env. Add one, or use Demo mode.")
    lat = _float(qs, "lat", -90, 90)
    lon = _float(qs, "lon", -180, 180)
    radius = _float(qs, "radius_km", 1, 150)
    source = (qs.get("source") or ["VIIRS_NOAA20_NRT"])[0]
    try:
        day = date.fromisoformat((qs.get("date") or [""])[0])
    except ValueError:
        raise BadRequest("'date' must look like YYYY-MM-DD.")
    days = int(_float(qs, "days", 1, 5)) if "days" in qs else 1
    today = datetime.now(timezone.utc).date()
    if day > today:
        raise BadRequest("The start date is in the future.")
    try:
        resolved, swapped = F.resolve_source(source, day, today)
    except ValueError as e:
        raise BadRequest(str(e))
    notices = []
    if swapped:
        notices.append(f"That date is older than about {F.NRT_WINDOW_DAYS} days, so Watchtower used the "
                       f"standard archive {resolved} instead of {source}. Archive data appears months after capture.")
    box = F.bbox_from_center(lat, lon, radius)
    text = sources.fetch_firms(SETTINGS.firms_key, resolved, box, days, day)
    try:
        dets = F.parse_csv(text)
    except F.FirmsError as e:
        raise sources.SourceError(str(e))
    dets = F.filter_radius(dets, (lat, lon), radius)
    summary = F.summarize(dets, (lat, lon))
    if not dets:
        notices.append("No detections in this area for these dates. That does not prove there is no fire: "
                       "cloud, smoke and satellite timing can hide one." +
                       (" Dates in the gap between the NRT window and archive availability can also come back empty." if swapped else ""))
    return {
        "detections": dets,
        "summary": summary,
        "clusters": F.cluster(dets, 2.0, (lat, lon)),
        "query": {"source": resolved, "requested_source": source, "date": day.isoformat(), "days": days,
                  "box": box, "fetched_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")},
        "age_hours": F.data_age_hours(summary.get("last_utc")),
        "notices": notices,
    }


def build_ctx(body: dict) -> dict:
    loc = body.get("location") or {}
    try:
        lat, lon = float(loc["lat"]), float(loc["lon"])
    except (KeyError, TypeError, ValueError):
        raise BadRequest("Pick a location first.")
    dets = body.get("detections") or []
    clean = []
    for d in dets[:5000]:
        try:
            conf = d.get("confidence") or {}
            clean.append({"lat": float(d["lat"]), "lon": float(d["lon"]),
                          "frp": None if d.get("frp") is None else float(d["frp"]),
                          "confidence": {"label": str(conf.get("label", "unknown")), "pct": conf.get("pct")},
                          "time_utc": d.get("time_utc")})
        except (KeyError, TypeError, ValueError):
            continue
    center = (lat, lon)
    radius = float(body.get("radius_km") or 30)
    image = body.get("image")
    if image:
        if not re.match(r"^data:image/(png|jpeg);base64,", image):
            raise BadRequest("Images must be PNG or JPEG.")
        if len(image) > 10 * 1024 * 1024:
            raise BadRequest("Image is too large. Use one under about 7 MB.")
    summary = F.summarize(clean, center)
    return {
        "demo": bool(body.get("demo")),
        "location": {"name": loc.get("name"), "lat": lat, "lon": lon},
        "radius_km": radius,
        "query": body.get("query") or {},
        "summary": summary,
        "clusters": F.cluster(clean, 2.0, center),
        "age_hours": None if body.get("demo") else F.data_age_hours(summary.get("last_utc")),
        "weather": body.get("weather"),
        "assets": body.get("assets"),
        "image": image,
        "has_image": bool(image),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "Watchtower/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quieter log, and never log query strings (no keys there anyway)
        sys.stderr.write("  %s %s\n" % (self.command, urlsplit(self.path).path))

    # -------------------------------------------------- helpers
    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, code, msg):
        self.send_json({"error": msg}, code)

    def serve_static(self, rel):
        rel = rel.lstrip("/") or "index.html"
        path = (STATIC / rel).resolve()
        if STATIC.resolve() not in path.parents and path != STATIC.resolve() or not path.is_file():
            return self.send_error_json(404, "Not found")
        data = path.read_bytes()
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    # -------------------------------------------------- routes
    def do_GET(self):
        url = urlsplit(self.path)
        qs = parse_qs(url.query)
        try:
            if url.path == "/api/status":
                return self.send_json({**SETTINGS.public(), "disclaimer": agents.DISCLAIMER,
                                       "sources": F.SOURCES, "steps": agents.STEPS})
            if url.path == "/api/demo":
                return self.send_json(demo.public(DEMO))
            if url.path == "/api/geocode":
                return self.send_json({"results": sources.geocode((qs.get("q") or [""])[0])})
            if url.path == "/api/firms":
                return self.send_json(api_firms(qs))
            if url.path == "/api/weather":
                return self.send_json(sources.weather(_float(qs, "lat", -90, 90), _float(qs, "lon", -180, 180)))
            if url.path == "/api/assets":
                lat, lon = _float(qs, "lat", -90, 90), _float(qs, "lon", -180, 180)
                r = _float(qs, "radius_km", 1, 150) if "radius_km" in qs else 30
                return self.send_json({"assets": sources.assets(lat, lon, r)})
            if url.path.startswith("/api/"):
                return self.send_error_json(404, "Unknown API route")
            return self.serve_static(url.path)
        except BadRequest as e:
            return self.send_error_json(400, str(e))
        except sources.SourceError as e:
            return self.send_error_json(502, str(e))
        except Exception as e:
            traceback.print_exc()
            return self.send_error_json(500, sources.redact(f"Unexpected error: {e}"))

    def do_POST(self):
        url = urlsplit(self.path)
        if url.path != "/api/analyze":
            return self.send_error_json(404, "Unknown API route")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            return self.send_error_json(413 if n > MAX_BODY else 400, "Request body missing or too large.")
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if body.get("demo"):
                ctx = build_ctx({**demo.public(DEMO), "demo": True, "image": body.get("image")})
                call = demo.make_caller(DEMO)
            else:
                if not SETTINGS.ai_ready:
                    raise BadRequest(f"No {SETTINGS.ai_key_name} in .env. Add one, or use Demo mode.")
                ctx = build_ctx(body)
                if not ctx["summary"]["count"] and not ctx["has_image"]:
                    raise BadRequest("Fetch FIRMS detections or upload an image first. With no data there is nothing to reason about.")
                def call(step, system, user_text, image, on_delta):
                    return ai.complete(SETTINGS, system, user_text, image,
                                       agents.MAX_TOKENS.get(step, 3000), on_delta)
        except BadRequest as e:
            return self.send_error_json(400, str(e))
        except (ValueError, json.JSONDecodeError):
            return self.send_error_json(400, "Body must be JSON.")

        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        wlock = threading.Lock()

        def emit(ev):
            with wlock:  # three stages stream in parallel
                self.wfile.write((json.dumps(ev) + "\n").encode())
                self.wfile.flush()

        try:
            # Tool step: fill in weather / infrastructure if the browser did not send them.
            if not ctx["demo"]:
                lat, lon = ctx["location"]["lat"], ctx["location"]["lon"]
                if ctx["weather"] is None:
                    emit({"type": "tool", "id": "weather", "status": "running"})
                    try:
                        ctx["weather"] = sources.weather(lat, lon)
                        emit({"type": "tool", "id": "weather", "status": "done", "data": ctx["weather"]})
                    except sources.SourceError as e:
                        emit({"type": "tool", "id": "weather", "status": "error", "error": str(e)})
                if ctx["assets"] is None:
                    emit({"type": "tool", "id": "assets", "status": "running"})
                    try:
                        ctx["assets"] = sources.assets(lat, lon, ctx["radius_km"])
                        emit({"type": "tool", "id": "assets", "status": "done", "data": ctx["assets"]})
                    except sources.SourceError as e:
                        emit({"type": "tool", "id": "assets", "status": "error", "error": str(e)})
            for ev in agents.stream_pipeline(ctx, call):
                emit(ev)
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    port = SETTINGS.port
    host = os.environ.get("HOST", "127.0.0.1")   # hosting (Render) sets HOST=0.0.0.0
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    url = f"http://localhost:{port}"
    print("\n  Watchtower is running at", url)
    print("  FIRMS key:   ", "found" if SETTINGS.firms_key else "missing (Demo mode still works)")
    print("  AI provider: ", SETTINGS.provider, "/", SETTINGS.active_model)
    print("  AI key:      ", SETTINGS.ai_key_name, "found" if SETTINGS.ai_ready else "missing (Demo mode still works)")
    if SETTINGS.provider == "claude":
        print("  Claude SDK:  ", "installed" if ai.anthropic is not None else "not installed (using plain HTTPS fallback)")
    print("  Press Ctrl+C to stop.\n")
    if "--no-browser" not in sys.argv and host == "127.0.0.1":
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  Stopped.")


if __name__ == "__main__":
    main()
