/* Pure helpers shared by the UI. No DOM access here, so Node can test them.
   Loaded in the browser as a classic script (window.WTLogic) and in Node via require(). */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.WTLogic = api;
})(typeof self !== "undefined" ? self : this, function () {
  const R = 6371.0088;
  const rad = (d) => (d * Math.PI) / 180;
  const deg = (r) => (r * 180) / Math.PI;

  /** Point at distance km and bearing degrees from lat/lon (great circle). */
  function destination(lat, lon, bearingDeg, km) {
    const d = km / R, b = rad(bearingDeg), p1 = rad(lat), l1 = rad(lon);
    const p2 = Math.asin(Math.sin(p1) * Math.cos(d) + Math.cos(p1) * Math.sin(d) * Math.cos(b));
    const l2 = l1 + Math.atan2(Math.sin(b) * Math.sin(d) * Math.cos(p1), Math.cos(d) - Math.sin(p1) * Math.sin(p2));
    return [deg(p2), ((deg(l2) + 540) % 360) - 180];
  }

  function bearing(lat1, lon1, lat2, lon2) {
    const p1 = rad(lat1), p2 = rad(lat2), dl = rad(lon2 - lon1);
    const x = Math.sin(dl) * Math.cos(p2);
    const y = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl);
    return (deg(Math.atan2(x, y)) + 360) % 360;
  }

  /** Fire radiative power to a colour band. Bands match the original app
      (>100, >50, >15 MW) so readings stay comparable. */
  const FRP_BANDS = [
    { min: 100, color: "#ff3b30", label: "Over 100 MW", r: 11 },
    { min: 50, color: "#ff6a1a", label: "50 to 100 MW", r: 9 },
    { min: 15, color: "#ff9b2f", label: "15 to 50 MW", r: 7 },
    { min: -Infinity, color: "#ffc46b", label: "Under 15 MW", r: 5 },
  ];
  function frpBand(frp) {
    const v = typeof frp === "number" && isFinite(frp) ? frp : 0;
    return FRP_BANDS.find((b) => v > b.min) || FRP_BANDS[FRP_BANDS.length - 1];
  }

  /** Tick marks for the fire-finder ring: every 10 degrees, labelled every 30. */
  function ringTicks(lat, lon, km) {
    const ticks = [];
    for (let a = 0; a < 360; a += 10) {
      const major = a % 30 === 0;
      const inner = destination(lat, lon, a, km * (major ? 0.94 : 0.97));
      const outer = destination(lat, lon, a, km);
      const labelAt = destination(lat, lon, a, km * 1.06);
      const name = { 0: "N", 90: "E", 180: "S", 270: "W" }[a];
      ticks.push({ a, major, inner, outer, labelAt, label: major ? name || String(a).padStart(3, "0") : null });
    }
    return ticks;
  }

  const COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
  function compass(d) {
    if (d == null || !isFinite(d)) return null;
    return COMPASS[Math.round((((d % 360) + 360) % 360) / 22.5) % 16];
  }
  /** Wind direction is where wind comes FROM; smoke goes the other way. */
  function downwind(fromDeg) {
    if (fromDeg == null || !isFinite(fromDeg)) return null;
    return (fromDeg + 180) % 360;
  }

  function fmt(v, unit = "", digits = 1) {
    if (v == null || v === "" || (typeof v === "number" && !isFinite(v))) return "n/a";
    const n = typeof v === "number" ? Number(v.toFixed(digits)) : v;
    return unit ? `${n}${unit}` : String(n);
  }

  function ageText(hours) {
    if (hours == null) return "age unknown";
    if (hours < 1) return "under an hour old";
    if (hours < 48) return `${Math.round(hours)} h old`;
    return `${Math.round(hours / 24)} days old`;
  }

  const LEVELS = ["UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL"];
  function levelIndex(level) {
    const i = LEVELS.indexOf(String(level || "").toUpperCase());
    return i < 0 ? 0 : i;
  }

  function escapeHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function asList(v) {
    if (v == null) return [];
    return Array.isArray(v) ? v : [v];
  }

  /** Markdown export of a finished run, for copy / download. */
  function briefMarkdown(run) {
    const L = [];
    const loc = run.location || {};
    const s = run.summary || {};
    const cmd = (run.results.command || {}).sections || {};
    const risk = run.results.risk || {};
    L.push(`# Watchtower brief${run.demo ? " (DEMO DATA)" : ""}`);
    L.push("");
    L.push(`- Area: ${loc.name || "unnamed"} (${fmt(loc.lat, "", 4)}, ${fmt(loc.lon, "", 4)}), radius ${run.radius_km} km`);
    if (run.query) L.push(`- Source: ${run.query.source || "n/a"}, date ${run.query.date || "n/a"}, days ${run.query.days || "n/a"}`);
    L.push(`- Detections: ${s.count || 0}; max FRP ${fmt(s.max_frp, " MW")}; latest ${s.last_utc || "n/a"} UTC`);
    L.push(`- Risk: ${risk.level || "UNKNOWN"}`);
    L.push(`- Generated: ${run.generated || ""}`);
    L.push("");
    const sec = (title, v) => {
      const items = asList(v);
      if (!items.length) return;
      L.push(`## ${title}`);
      items.forEach((x) => L.push(items.length > 1 ? `- ${x}` : x));
      L.push("");
    };
    sec("Priority", cmd.priority);
    sec("Objective", cmd.objective);
    sec("Actions", cmd.actions);
    sec("Verify first", cmd["verify first"]);
    sec("For the public", cmd.public);
    sec("Why", cmd.reasoning);
    const plan = (run.results.plan || {}).sections || {};
    sec("Response plan", plan.actions);
    sec("What the data does not tell us", plan.missing);
    L.push("---");
    L.push(run.disclaimer || "");
    return L.join("\n");
  }

  return { destination, bearing, frpBand, FRP_BANDS, ringTicks, compass, downwind, fmt, ageText,
           LEVELS, levelIndex, escapeHtml, asList, briefMarkdown };
});
