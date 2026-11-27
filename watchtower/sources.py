"""Network calls to public data sources, standard library only.

- NASA FIRMS (fires)          needs FIRMS_MAP_KEY
- OpenStreetMap Nominatim     geocoding, no key
- Open-Meteo                  weather, no key
- OpenStreetMap Overpass      nearby emergency infrastructure, no key
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import firms

USER_AGENT = "Watchtower-wildfire-research-app/1.0"
_CACHE: dict = {}


class SourceError(Exception):
    pass


def redact(text: str) -> str:
    """Remove anything that looks like a key in a FIRMS URL path."""
    return re.sub(r"(/api/area/csv/)[^/]+", r"\1<MAP_KEY>", str(text))


def _cached(key, ttl):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    return None


def http(url: str, data: bytes | None = None, headers: dict | None = None,
         timeout: float = 25, ttl: float = 0) -> str:
    ck = (url, data)
    if ttl:
        hit = _cached(ck, ttl)
        if hit is not None:
            return hit
    h = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        raise SourceError(redact(f"HTTP {e.code} from {urllib.parse.urlsplit(url).netloc}. {detail}".strip()))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise SourceError(f"Could not reach {urllib.parse.urlsplit(url).netloc}: {reason}")
    if ttl:
        _CACHE[ck] = (time.time(), body)
    return body


# ------------------------------------------------------------- geocoding

def geocode(query: str, limit: int = 5) -> list:
    q = (query or "").strip()
    if not q:
        return []
    # Accept raw "lat, lon"
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", q)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return [{"lat": lat, "lon": lon, "name": f"{lat:.4f}, {lon:.4f}"}]
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": q, "format": "json", "limit": limit})
    rows = json.loads(http(url, ttl=3600, timeout=12))
    return [{"lat": float(r["lat"]), "lon": float(r["lon"]), "name": r.get("display_name", q)} for r in rows]


# ------------------------------------------------------------- weather

def weather(lat: float, lon: float) -> dict:
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
        "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,wind_gusts_10m,precipitation",
        "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m",
        "forecast_hours": 12, "timezone": "UTC", "wind_speed_unit": "kmh",
    })
    data = json.loads(http(url, ttl=900))
    cur = data.get("current") or {}
    hourly = data.get("hourly") or {}
    hours = []
    for i, t in enumerate(hourly.get("time") or []):
        def g(k):
            arr = hourly.get(k) or []
            return arr[i] if i < len(arr) else None
        hours.append({"time": t, "temp_c": g("temperature_2m"), "rh": g("relative_humidity_2m"),
                      "wind_kmh": g("wind_speed_10m"), "wind_dir": g("wind_direction_10m")})
    return {
        "observed_utc": cur.get("time"),
        "temp_c": cur.get("temperature_2m"),
        "rh": cur.get("relative_humidity_2m"),
        "wind_kmh": cur.get("wind_speed_10m"),
        "gust_kmh": cur.get("wind_gusts_10m"),
        "wind_dir": cur.get("wind_direction_10m"),
        "wind_from": firms.compass(cur.get("wind_direction_10m")),
        "precip_mm": cur.get("precipitation"),
        "next_hours": hours,
        "source": "Open-Meteo forecast model (not a station reading)",
    }


# ------------------------------------------------------------- infrastructure

ASSET_TAGS = [
    ('amenity', 'fire_station'),
    ('amenity', 'hospital'),
    ('aeroway', 'helipad'),
    ('aeroway', 'aerodrome'),
    ('amenity', 'shelter'),
]


def overpass_query(lat: float, lon: float, radius_m: int) -> str:
    parts = []
    for k, v in ASSET_TAGS:
        parts.append(f'nwr(around:{radius_m},{lat:.5f},{lon:.5f})["{k}"="{v}"];')
    return "[out:json][timeout:40];(" + "".join(parts) + ");out center 300;"


def parse_overpass(data: dict, center: tuple | None = None) -> list:
    out = []
    for e in data.get("elements", []):
        tags = e.get("tags", {}) or {}
        lat = e.get("lat", (e.get("center") or {}).get("lat"))
        lon = e.get("lon", (e.get("center") or {}).get("lon"))
        if lat is None or lon is None:
            continue
        kind = tags.get("amenity") if tags.get("amenity") in ("fire_station", "hospital", "shelter") else tags.get("aeroway")
        kind = kind or "other"
        a = {"name": tags.get("name") or None, "type": kind, "lat": lat, "lon": lon,
             "operator": tags.get("operator") or None}
        if center:
            a["dist_km"] = round(firms.haversine_km(center[0], center[1], lat, lon), 1)
        out.append(a)
    out.sort(key=lambda a: a.get("dist_km", 0))
    return out


def assets(lat: float, lon: float, radius_km: float) -> list:
    radius_m = int(min(max(radius_km, 1), 50) * 1000)
    q = overpass_query(lat, lon, radius_m)
    body = http("https://overpass-api.de/api/interpreter",
                data=urllib.parse.urlencode({"data": q}).encode(), timeout=50, ttl=3600,
                headers={"Content-Type": "application/x-www-form-urlencoded"})
    return parse_overpass(json.loads(body), (lat, lon))


# ------------------------------------------------------------- FIRMS

def fetch_firms(key: str, source: str, box: tuple, days: int, day) -> str:
    url = firms.build_area_url(key, source, box, days, day)
    try:
        return http(url, timeout=40, ttl=300)
    except SourceError as e:
        raise SourceError(redact(str(e)))
