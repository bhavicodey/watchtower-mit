"""NASA FIRMS helpers: bounding boxes, source selection, CSV parsing,
summaries and hotspot clustering. Pure functions, no network here except
`fetch_area_csv`.
"""
from __future__ import annotations

import csv
import io
import math
from datetime import date, datetime, timedelta, timezone

FIRMS_AREA_URL = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{source}/{area}/{days}/{day}"

# Same three sources as the original app, plus NOAA-21.
SOURCES = {
    "VIIRS_SNPP_NRT": "VIIRS S-NPP (375 m)",
    "VIIRS_NOAA20_NRT": "VIIRS NOAA-20 (375 m)",
    "VIIRS_NOAA21_NRT": "VIIRS NOAA-21 (375 m)",
    "MODIS_NRT": "MODIS Terra/Aqua (1 km)",
}

NRT_WINDOW_DAYS = 60          # NRT archives hold roughly the last two months
HIGH_INTENSITY_FRP = 10.0     # MW, same threshold as the original app
EARTH_RADIUS_KM = 6371.0088


# ---------------------------------------------------------------- geometry

def bbox_from_center(lat: float, lon: float, radius_km: float) -> tuple:
    """(west, south, east, north) box that contains a circle of radius_km."""
    lat_d = radius_km / 111.0
    cos_lat = max(math.cos(math.radians(lat)), 0.01)
    lon_d = radius_km / (111.0 * cos_lat)
    west = max(-180.0, lon - lon_d)
    east = min(180.0, lon + lon_d)
    south = max(-90.0, lat - lat_d)
    north = min(90.0, lat + lat_d)
    return (west, south, east, north)


def area_string(box: tuple) -> str:
    return ",".join(f"{v:.4f}" for v in box)


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def compass(deg: float | None) -> str | None:
    if deg is None:
        return None
    return COMPASS[int((deg % 360) / 22.5 + 0.5) % 16]


# ---------------------------------------------------------------- sources

def resolve_source(source: str, day: date, today: date | None = None) -> tuple:
    """NRT sources keep about two months. For older dates use the standard
    processing (SP) archive instead. Returns (source, swapped)."""
    if source not in SOURCES:
        raise ValueError(f"Unknown FIRMS source: {source}")
    today = today or datetime.now(timezone.utc).date()
    if day >= today - timedelta(days=NRT_WINDOW_DAYS):
        return source, False
    return source.replace("_NRT", "_SP"), True


def build_area_url(key: str, source: str, box: tuple, days: int, day: date) -> str:
    days = int(min(max(days, 1), 5))
    return FIRMS_AREA_URL.format(key=key, source=source, area=area_string(box),
                                 days=days, day=day.isoformat())


# ---------------------------------------------------------------- parsing

class FirmsError(Exception):
    pass


def _num(v):
    if v is None:
        return None
    v = str(v).strip()
    if v == "":
        return None
    try:
        return float(v)
    except ValueError:
        return None


def normalize_confidence(raw) -> dict:
    """VIIRS reports l/n/h; MODIS reports 0-100. Return a label and a 0-100
    value where one exists (VIIRS gets no invented percentage)."""
    if raw is None or str(raw).strip() == "":
        return {"label": "unknown", "pct": None}
    s = str(raw).strip().lower()
    names = {"l": "low", "n": "nominal", "h": "high",
             "low": "low", "nominal": "nominal", "high": "high"}
    if s in names:
        return {"label": names[s], "pct": None}
    n = _num(s)
    if n is None:
        return {"label": "unknown", "pct": None}
    label = "low" if n < 30 else ("nominal" if n < 80 else "high")
    return {"label": label, "pct": round(n)}


def format_acq(acq_date: str, acq_time) -> str | None:
    """FIRMS acq_time is HHMM in UTC, sometimes without leading zeros."""
    if not acq_date:
        return None
    t = str(acq_time or "0").strip().split(".")[0]
    t = t.zfill(4)[-4:]
    try:
        dt = datetime.strptime(f"{acq_date} {t}", "%Y-%m-%d %H%M")
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def parse_csv(text: str) -> list:
    """Parse a FIRMS area CSV into a list of clean detection dicts.

    Raises FirmsError when FIRMS sent an error message instead of CSV.
    """
    if text is None:
        raise FirmsError("FIRMS returned an empty response.")
    body = text.strip().lstrip("﻿")
    if not body:
        return []
    first = body.splitlines()[0].lower()
    if "latitude" not in first or "longitude" not in first:
        low = body.lower()
        if "invalid" in low and "key" in low:
            raise FirmsError("FIRMS rejected the MAP_KEY. Check FIRMS_MAP_KEY in your .env.")
        if "exceed" in low or "limit" in low:
            raise FirmsError("FIRMS transaction limit reached for this MAP_KEY. Wait about 10 minutes and try again.")
        raise FirmsError("FIRMS did not return CSV data: " + body[:160])

    out = []
    for row in csv.DictReader(io.StringIO(body)):
        lat, lon = _num(row.get("latitude")), _num(row.get("longitude"))
        if lat is None or lon is None:
            continue
        bright = _num(row.get("bright_ti4")) or _num(row.get("brightness"))
        out.append({
            "lat": lat,
            "lon": lon,
            "frp": _num(row.get("frp")),
            "brightness_k": bright,
            "confidence": normalize_confidence(row.get("confidence")),
            "acq_date": (row.get("acq_date") or "").strip(),
            "acq_time": (row.get("acq_time") or "").strip(),
            "time_utc": format_acq((row.get("acq_date") or "").strip(), row.get("acq_time")),
            "satellite": (row.get("satellite") or "").strip() or None,
            "instrument": (row.get("instrument") or "").strip() or None,
            "daynight": (row.get("daynight") or "").strip() or None,
        })
    return out


# ---------------------------------------------------------------- analysis

def summarize(dets: list, center: tuple | None = None) -> dict:
    frps = [d["frp"] for d in dets if d.get("frp") is not None]
    times = sorted(d["time_utc"] for d in dets if d.get("time_utc"))
    conf = {"low": 0, "nominal": 0, "high": 0, "unknown": 0}
    for d in dets:
        conf[d["confidence"]["label"]] = conf.get(d["confidence"]["label"], 0) + 1
    s = {
        "count": len(dets),
        "avg_frp": round(sum(frps) / len(frps), 1) if frps else None,
        "max_frp": round(max(frps), 1) if frps else None,
        "total_frp": round(sum(frps), 1) if frps else None,
        "high_intensity": sum(1 for f in frps if f > HIGH_INTENSITY_FRP),
        "confidence": conf,
        "first_utc": times[0] if times else None,
        "last_utc": times[-1] if times else None,
        "nearest_km": None,
    }
    if center and dets:
        s["nearest_km"] = round(min(haversine_km(center[0], center[1], d["lat"], d["lon"]) for d in dets), 1)
    return s


def cluster(dets: list, link_km: float = 2.0, center: tuple | None = None) -> list:
    """Group detections whose chains of neighbours are within link_km.

    Grid-hashed single-linkage with union-find; good for thousands of points.
    Clusters are sorted by total FRP (strongest first).
    """
    n = len(dets)
    if n == 0:
        return []
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    cell_deg = link_km / 111.0
    grid = {}
    for i, d in enumerate(dets):
        key = (int(math.floor(d["lat"] / cell_deg)), int(math.floor(d["lon"] / cell_deg)))
        grid.setdefault(key, []).append(i)

    # longitude cells shrink toward the poles; widen the search to match
    for (cy, cx), idxs in grid.items():
        lat = (cy + 0.5) * cell_deg
        span = int(math.ceil(1 / max(math.cos(math.radians(lat)), 0.05)))
        for dy in (-1, 0, 1):
            for dx in range(-span, span + 1):
                other = grid.get((cy + dy, cx + dx))
                if not other:
                    continue
                for i in idxs:
                    for j in other:
                        if j <= i:
                            continue
                        if haversine_km(dets[i]["lat"], dets[i]["lon"], dets[j]["lat"], dets[j]["lon"]) <= link_km:
                            union(i, j)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    clusters = []
    for members in groups.values():
        pts = [dets[i] for i in members]
        frps = [p["frp"] for p in pts if p.get("frp") is not None]
        lat = sum(p["lat"] for p in pts) / len(pts)
        lon = sum(p["lon"] for p in pts) / len(pts)
        times = sorted(p["time_utc"] for p in pts if p.get("time_utc"))
        span_km = 0.0
        if len(pts) > 1:
            span_km = max(haversine_km(lat, lon, p["lat"], p["lon"]) for p in pts) * 2
        c = {
            "count": len(pts),
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "max_frp": round(max(frps), 1) if frps else None,
            "total_frp": round(sum(frps), 1) if frps else None,
            "span_km": round(span_km, 2),
            "first_utc": times[0] if times else None,
            "last_utc": times[-1] if times else None,
            "high_conf": sum(1 for p in pts if p["confidence"]["label"] == "high"),
            "members": sorted(members),
        }
        if center:
            c["dist_km"] = round(haversine_km(center[0], center[1], lat, lon), 1)
            c["bearing"] = compass(bearing_deg(center[0], center[1], lat, lon))
        clusters.append(c)
    clusters.sort(key=lambda c: (-(c["total_frp"] or 0), -c["count"]))
    for k, c in enumerate(clusters, 1):
        c["id"] = f"C{k}"
    return clusters


def filter_radius(dets: list, center: tuple, radius_km: float) -> list:
    """FIRMS returns a box; keep only points inside the circle the user drew."""
    return [d for d in dets if haversine_km(center[0], center[1], d["lat"], d["lon"]) <= radius_km]


def data_age_hours(last_utc: str | None, now: datetime | None = None) -> float | None:
    if not last_utc:
        return None
    try:
        t = datetime.strptime(last_utc, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    now = now or datetime.now(timezone.utc)
    return round((now - t).total_seconds() / 3600, 1)
