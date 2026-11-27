/* Watchtower UI. Plain JS + Leaflet, no build step. */
(() => {
  "use strict";
  const L_ = window.WTLogic;
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = L_.escapeHtml;
  const fmt = L_.fmt;

  const STEP_HELP = {
    fusion: "Combines satellite hotspots and any uploaded image into one picture",
    orchestrator: "Breaks the event into the analyses a responder needs",
    context: "Weather and what it means for spread",
    risk: "Severity and escalation speed",
    jurisdiction: "Who is likely responsible (verify)",
    plan: "Draft response plan for human review",
    command: "20-second brief for a duty officer",
  };
  const SHORT = { fusion: "Fusion", orchestrator: "Orchestrate", context: "Weather", risk: "Risk",
    jurisdiction: "Jurisdiction", plan: "Plan", command: "Brief" };
  const ASSET = {
    fire_station: { label: "Fire station", glyph: "F" },
    hospital: { label: "Hospital", glyph: "H" },
    helipad: { label: "Helipad", glyph: "P" },
    aerodrome: { label: "Airfield", glyph: "A" },
    shelter: { label: "Shelter", glyph: "S" },
    other: { label: "Other", glyph: "?" },
  };

  const state = {
    mode: "demo",
    status: null,
    demo: null,
    location: null,       // {name, lat, lon}
    radius: 30,
    query: null,
    detections: [],
    summary: null,
    clusters: [],
    notices: [],
    age_hours: null,
    weather: null,
    weatherError: null,
    assets: null,
    assetsError: null,
    image: null,
    run: null,            // {results, facts, stream, statuses, elapsed_ms, running}
    assetFilter: new Set(Object.keys(ASSET)),
    tab: "overview",
  };

  // ------------------------------------------------------------------ API
  async function api(path, opts) {
    let r;
    try { r = await fetch(path, opts); }
    catch (e) { throw new Error("Can't reach the Watchtower server. Is it still running?"); }
    let data = null;
    try { data = await r.json(); } catch (_) { /* non-JSON */ }
    if (!r.ok) throw new Error((data && data.error) || `Request failed (${r.status}).`);
    return data;
  }

  function setStatus(msg, kind = "") {
    const el = $("#status");
    el.textContent = msg || "";
    el.className = "status" + (kind ? " " + kind : "");
  }

  // ------------------------------------------------------------------ map
  let map, layers = {}, base = {}, ringPath = null, markerByCluster = {};

  function initMap() {
    map = L.map("map", { zoomControl: true, worldCopyJump: true, attributionControl: true }).setView([39.76, -121.62], 10);
    map.zoomControl.setPosition("bottomright");
    base.satellite = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", {
      maxZoom: 18, attribution: "Imagery &copy; Esri, Maxar, Earthstar Geographics",
    });
    base.terrain = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}", {
      maxZoom: 18, attribution: "Tiles &copy; Esri",
    });
    base.streets = L.tileLayer("https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png", {
      maxZoom: 19, subdomains: "abcd",
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions">CARTO</a>',
    });
    base.satellite.addTo(map);
    ["ring", "sight", "halo", "hot", "assets", "wind", "tower"].forEach((k) => (layers[k] = L.layerGroup().addTo(map)));

    $$(".layer-switch button").forEach((b) => b.addEventListener("click", () => {
      Object.values(base).forEach((t) => map.removeLayer(t));
      base[b.dataset.layer].addTo(map);
      $$(".layer-switch button").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
    }));

    map.on("click", (e) => {
      if (state.mode !== "live") return;
      setLocation({ name: `Dropped pin ${e.latlng.lat.toFixed(4)}, ${e.latlng.lng.toFixed(4)}`, lat: e.latlng.lat, lon: L.Util.wrapNum(e.latlng.lng, [-180, 180], true) }, false);
    });
  }

  const towerIcon = () => L.divIcon({
    className: "tower-icon", iconSize: [30, 38], iconAnchor: [15, 36],
    html: '<svg width="30" height="38" viewBox="0 0 30 38" aria-hidden="true"><path d="M15 2l9 9h-4l2.6 25h-3.8L17.6 25h-5.2L11.2 36H7.4L10 11H6z" fill="#d9b25f" stroke="#13221b" stroke-width="1.5"/><circle cx="15" cy="8" r="2.4" fill="#ff6a1a"/></svg>',
  });

  function drawRing(scanning = false) {
    layers.ring.clearLayers(); layers.tower.clearLayers();
    if (!state.location) return;
    const { lat, lon } = state.location;
    const km = state.radius;
    ringPath = L.circle([lat, lon], { radius: km * 1000, className: "ring" + (scanning ? " scanning" : ""), weight: 2, fill: true, fillOpacity: 0.04, fillColor: "#d9b25f", interactive: false }).addTo(layers.ring);
    L_.ringTicks(lat, lon, km).forEach((t) => {
      L.polyline([t.inner, t.outer], { color: "#d9b25f", weight: t.major ? 2 : 1, opacity: t.major ? 0.95 : 0.6, interactive: false }).addTo(layers.ring);
      if (t.label) {
        L.marker(t.labelAt, { interactive: false, keyboard: false, icon: L.divIcon({ className: "tick-label", html: t.label, iconSize: [30, 16], iconAnchor: [15, 8] }) }).addTo(layers.ring);
      }
    });
    L.marker([lat, lon], { icon: towerIcon(), keyboard: false, title: state.location.name })
      .bindTooltip(esc(state.location.name), { direction: "top", offset: [0, -34] })
      .addTo(layers.tower);
  }

  function setScanning(on) {
    if (ringPath && ringPath._path) ringPath._path.classList.toggle("scanning", on);
  }

  function hotPopup(d) {
    const c = d.confidence || {};
    return `<div class="pop"><h4>Thermal detection</h4><dl>
      <dt>Fire power</dt><dd>${fmt(d.frp, " MW")}</dd>
      <dt>Confidence</dt><dd>${esc(c.label || "unknown")}${c.pct != null ? ` (${c.pct}%)` : ""}</dd>
      <dt>Seen</dt><dd>${esc(d.time_utc ? d.time_utc.replace("T", " ").replace("Z", " UTC") : "n/a")}</dd>
      <dt>Satellite</dt><dd>${esc([d.instrument, d.satellite].filter(Boolean).join(" ") || "n/a")}${d.daynight ? (d.daynight === "D" ? ", day pass" : ", night pass") : ""}</dd>
      <dt>Position</dt><dd>${d.lat.toFixed(4)}, ${d.lon.toFixed(4)}</dd></dl></div>`;
  }

  function drawData(fit = true) {
    ["sight", "halo", "hot", "assets", "wind"].forEach((k) => layers[k].clearLayers());
    markerByCluster = {};
    if (!state.location) return;
    const { lat, lon } = state.location;

    // Sight lines from the tower to each cluster, like a lookout's fire finder
    state.clusters.slice(0, 8).forEach((c) => {
      const brg = L_.bearing(lat, lon, c.lat, c.lon);
      L.polyline([[lat, lon], [c.lat, c.lon]], { color: "#d9b25f", weight: 1.5, dashArray: "4 6", opacity: 0.9, interactive: false }).addTo(layers.sight);
      const mid = [lat + (c.lat - lat) * 0.55, lon + (c.lon - lon) * 0.55];
      L.marker(mid, { interactive: false, keyboard: false, icon: L.divIcon({ className: "", iconSize: null,
        html: `<span class="sight-label"><b>${esc(c.id)}</b>${String(Math.round(brg)).padStart(3, "0")}&deg; ${fmt(c.dist_km, " km")}</span>` }) }).addTo(layers.sight);
      const band = L_.frpBand(c.max_frp);
      const halo = L.circle([c.lat, c.lon], { radius: Math.max(600, (c.span_km || 0) * 500 + 500), color: band.color, weight: 1, opacity: 0.6, fillOpacity: 0.06, interactive: false });
      halo.addTo(layers.halo);
    });

    // Hotspots, strongest drawn last so they sit on top
    const sorted = state.detections.map((d, i) => [d, i]).sort((a, b) => (a[0].frp || 0) - (b[0].frp || 0));
    const memberOf = {};
    state.clusters.forEach((c) => (c.members || []).forEach((m) => (memberOf[m] = c.id)));
    sorted.forEach(([d, i]) => {
      const b = L_.frpBand(d.frp);
      const m = L.circleMarker([d.lat, d.lon], { radius: b.r, color: "#2a0d05", weight: 1, fillColor: b.color, fillOpacity: 0.92 })
        .bindPopup(hotPopup(d));
      m.addTo(layers.hot);
      const cid = memberOf[i];
      if (cid && (!markerByCluster[cid] || (d.frp || 0) >= (markerByCluster[cid].frp || 0))) markerByCluster[cid] = { marker: m, frp: d.frp };
    });

    // Infrastructure
    (state.assets || []).forEach((a) => {
      const t = ASSET[a.type] ? a.type : "other";
      if (!state.assetFilter.has(t)) return;
      L.marker([a.lat, a.lon], { title: `${ASSET[t].label}: ${a.name || "unnamed"}`,
        icon: L.divIcon({ className: "", iconSize: [22, 22], iconAnchor: [11, 11], html: `<span class="asset-icon" aria-hidden="true">${ASSET[t].glyph}</span>` }) })
        .bindPopup(`<div class="pop"><h4>${esc(a.name || "Unnamed " + ASSET[t].label.toLowerCase())}</h4><dl><dt>Type</dt><dd>${ASSET[t].label}</dd><dt>From tower</dt><dd>${fmt(a.dist_km, " km")}</dd>${a.operator ? `<dt>Operator</dt><dd>${esc(a.operator)}</dd>` : ""}</dl></div>`)
        .addTo(layers.assets);
    });

    // Wind: an arrow on the ring where the wind comes from, pointing downwind
    const w = state.weather;
    if (w && w.wind_dir != null) {
      const at = L_.destination(lat, lon, w.wind_dir, state.radius * 1.17);
      const rot = L_.downwind(w.wind_dir);
      L.marker(at, { keyboard: false, title: `Wind from ${w.wind_from || ""} at ${fmt(w.wind_kmh, " km/h")}`,
        icon: L.divIcon({ className: "wind-icon", iconSize: [44, 44], iconAnchor: [22, 22],
          html: `<svg width="44" height="44" viewBox="0 0 44 44" aria-hidden="true" style="transform:rotate(${rot}deg)"><path d="M22 6l8 14h-5v18h-6V20h-5z" fill="#8cc6e6" stroke="#13221b" stroke-width="1.5"/></svg>` }) })
        .bindTooltip(`Wind from ${esc(w.wind_from || "?")} ${fmt(w.wind_kmh, " km/h")}`, { direction: "top" })
        .addTo(layers.wind);
    }

    if (fit && ringPath) map.fitBounds(ringPath.getBounds(), { padding: [40, 40] });
  }

  function renderLegend() {
    const el = $("#legend");
    const bands = L_.FRP_BANDS.map((b) => `<li><span class="swatch" style="background:${b.color};color:${b.color}"></span>${b.label}</li>`).join("");
    el.innerHTML = `<details ${innerWidth > 980 ? "open" : ""}><summary class="legend-toggle">Legend</summary><h4>Fire radiative power</h4><ul>${bands}</ul>
      <h4>Infrastructure</h4><ul>${["fire_station", "hospital", "helipad", "aerodrome", "shelter"].map((t) => `<li><span class="asset-icon" style="width:16px;height:16px;font-size:9px">${ASSET[t].glyph}</span>${ASSET[t].label}</li>`).join("")}</ul>
      <h4>Lines</h4><ul><li><span class="swatch" style="background:#d9b25f;color:transparent;border-radius:2px;height:2px"></span>Sight line: bearing and distance</li><li><span class="swatch" style="background:#8cc6e6;color:transparent"></span>Wind arrow points downwind</li></ul></details>`;
  }

  function renderDataChip() {
    const el = $("#dataChip");
    if (state.mode === "demo") {
      el.hidden = false; el.className = "data-chip demo";
      el.textContent = "Demo data: synthetic sample, not a real observation";
      return;
    }
    if (!state.query) { el.hidden = true; return; }
    el.hidden = false; el.className = "data-chip";
    const age = state.summary && state.summary.count ? `latest ${L_.ageText(state.age_hours)}` : "no detections";
    el.textContent = `${state.query.source}, ${state.query.date} + ${state.query.days} day(s), ${age}`;
  }

  // ------------------------------------------------------------------ relay
  function renderRelay() {
    const steps = (state.status && state.status.steps) || [];
    const st = (state.run && state.run.statuses) || {};
    const res = (state.run && state.run.results) || {};
    const node = ([id, name]) => {
      const s = st[id] || "idle";
      const ms = res[id] && res[id].ms ? `<span class="ms">${(res[id].ms / 1000).toFixed(1)}s</span>` : "";
      return `<button type="button" class="node ${s}" data-step="${id}" aria-label="${esc(name)}: ${s}"><span class="dot"></span><span class="label">${esc(SHORT[id] || name)}</span>${ms}</button>`;
    };
    const by = Object.fromEntries(steps.map((s) => [s[0], s]));
    if (!steps.length) { $("#relay").innerHTML = ""; return; }
    const link = '<span class="link" aria-hidden="true"></span>';
    let total = "";
    if (state.run && state.run.elapsed_ms != null) total = `<li class="relay-total"><b>${(state.run.elapsed_ms / 1000).toFixed(1)}s</b> total</li>`;
    else if (state.run && state.run.running) total = `<li class="relay-total">reasoning</li>`;
    $("#relay").innerHTML =
      `<li>${node(by.fusion)}${link}</li><li>${node(by.orchestrator)}${link}</li>` +
      `<li><span class="fork">${node(by.context)}${node(by.risk)}${node(by.jurisdiction)}</span>${link}</li>` +
      `<li>${node(by.plan)}${link}</li><li>${node(by.command)}</li>${total}`;
  }

  // ------------------------------------------------------------------ tabs
  function selectTab(name, focus = false) {
    state.tab = name;
    $$('[role="tab"]').forEach((t) => {
      const on = t.id === "tab-" + name;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      if (on && focus) t.focus();
    });
    $$(".pane").forEach((p) => (p.hidden = p.id !== "pane-" + name));
  }
  function initTabs() {
    const tabs = $$('[role="tab"]');
    tabs.forEach((t, i) => {
      t.addEventListener("click", () => selectTab(t.id.slice(4)));
      t.addEventListener("keydown", (e) => {
        const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
        if (d) { e.preventDefault(); selectTab(tabs[(i + d + tabs.length) % tabs.length].id.slice(4), true); }
        if (e.key === "Home") { e.preventDefault(); selectTab(tabs[0].id.slice(4), true); }
        if (e.key === "End") { e.preventDefault(); selectTab(tabs[tabs.length - 1].id.slice(4), true); }
      });
    });
  }

  // ------------------------------------------------------------------ report panes
  const res = (id) => (state.run && state.run.results[id]) || null;
  const sec = (id) => (res(id) && res(id).sections) || {};
  const list = (v) => L_.asList(v).map((x) => `<li>${esc(x)}</li>`).join("");

  function verdictHtml() {
    const r = res("risk");
    const running = state.run && state.run.running && !r;
    const level = r ? r.level || "UNKNOWN" : null;
    const idx = level ? L_.levelIndex(level) : 0;
    const why = r ? (sec("risk").summary || "") : running ? "The risk stage is working..." : "Run the analysis to get a risk level.";
    const conf = r && sec("risk").confidence ? ` Model confidence: ${esc(L_.asList(sec("risk").confidence)[0])}.` : "";
    return `<div class="verdict">
      <div class="level ${level ? "" : "pending"}" data-level="${level || ""}">${level ? esc(level) : "—"}</div>
      <div class="what">Risk${state.run && state.run.demo ? " (demo answer)" : ""}</div>
      <div class="why">${esc(why)}${conf}</div>
      <div class="meter" aria-hidden="true">${[1, 2, 3, 4].map((i) => `<i class="${idx >= i ? "on" : ""}"></i>`).join("")}</div>
    </div>`;
  }

  function renderOverview() {
    const el = $("#pane-overview");
    const s = state.summary;
    if (!state.location || (!s && state.mode === "live")) {
      const ai = state.status && state.status.ai_ready, fk = state.status && state.status.firms_ready;
      el.innerHTML = `<div class="empty"><h3>Set up a sighting</h3>
        <p>Watchtower checks one area for satellite fire detections and explains what they could mean.</p>
        <ol><li>Search a place or click the map to place the tower.</li><li>Choose a radius, satellite and dates.</li><li>Press <b>Fetch detections</b>, then <b>Run analysis</b>.</li></ol>
        ${!fk ? `<p class="notice">No FIRMS key yet, so live detections are off. Add <b>FIRMS_MAP_KEY</b> to <code>.env</code>, or switch to Demo.</p>` : ""}
        ${!ai ? `<p class="notice">No AI key yet, so live reasoning is off. Add <b>${esc((state.status && state.status.ai_key_name) || "ANTHROPIC_API_KEY")}</b> to <code>.env</code>, or switch to Demo.</p>` : ""}
      </div>`;
      return;
    }
    const notices = state.notices.map((n) => `<p class="notice">${esc(n)}</p>`).join("");
    const age = state.mode === "demo" ? "demo sample" : L_.ageText(state.age_hours);
    const stats = s ? `<div class="stats">
        <div class="stat"><div class="v">${s.count}</div><div class="k">Detections in ${state.radius} km</div></div>
        <div class="stat"><div class="v">${fmt(s.max_frp)}<small>MW</small></div><div class="k">Strongest fire power</div></div>
        <div class="stat"><div class="v">${state.clusters.length}</div><div class="k">Clusters (2 km links)</div></div>
        <div class="stat"><div class="v">${s.last_utc ? esc(s.last_utc.slice(11, 16)) : "n/a"}<small>UTC</small></div><div class="k">Latest pass, ${esc(age)}</div></div>
      </div>` : "";
    const clusters = state.clusters.length ? `<div class="section"><h3>Clusters <small>sorted by total fire power</small></h3><ul class="clusters">${
      state.clusters.slice(0, 12).map((c) => {
        const b = L_.frpBand(c.max_frp);
        const brg = String(Math.round(L_.bearing(state.location.lat, state.location.lon, c.lat, c.lon))).padStart(3, "0");
        return `<li><button type="button" class="cluster" data-cluster="${esc(c.id)}">
          <span class="cid">${esc(c.id)}</span>
          <span><span class="heat" style="background:${b.color};color:${b.color}"></span>${c.count} detection${c.count === 1 ? "" : "s"}, max ${fmt(c.max_frp, " MW")}
            <span class="meta"><br>${c.high_conf} high confidence, latest ${esc((c.last_utc || "n/a").replace("T", " ").replace("Z", ""))}</span></span>
          <span class="bearing">${brg}&deg;<small>${fmt(c.dist_km, " km")} ${esc(c.bearing || "")}</small></span>
        </button></li>`;
      }).join("")}</ul></div>` : (s ? `<p class="notice">No detections in this area for these dates. That is not proof there is no fire.</p>` : "");
    const f = sec("fusion");
    const fusion = res("fusion") ? `<div class="section"><h3>What the sensors show</h3><p>${esc(f.summary || "")}</p></div>` : "";
    const img = state.image ? `<div class="section"><h3>Uploaded image</h3><img class="img-preview" src="${state.image}" alt="Image uploaded for comparison with the hotspots"></div>` : "";
    el.innerHTML = verdictHtml() + notices + stats + fusion + clusters + img;
    $$(".cluster", el).forEach((b) => b.addEventListener("click", () => {
      const c = state.clusters.find((x) => x.id === b.dataset.cluster);
      if (!c) return;
      map.flyTo([c.lat, c.lon], Math.max(map.getZoom(), 13), { duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 0.8 });
      const m = markerByCluster[c.id];
      if (m) setTimeout(() => m.marker.openPopup(), 850);
      if (innerWidth <= 980) $("#map").scrollIntoView({ behavior: "smooth" });
    }));
  }

  function windRose(w) {
    if (!w || w.wind_dir == null) return "";
    const rot = L_.downwind(w.wind_dir);
    const ticks = [0, 90, 180, 270].map((a) => {
      const lbl = { 0: "N", 90: "E", 180: "S", 270: "W" }[a];
      const x = 48 + 40 * Math.sin((a * Math.PI) / 180), y = 48 - 40 * Math.cos((a * Math.PI) / 180);
      return `<text x="${x}" y="${y + 4}" text-anchor="middle" font-size="11" fill="#a9bfa8" font-family="Big Shoulders Display, sans-serif" font-weight="800">${lbl}</text>`;
    }).join("");
    return `<svg viewBox="0 0 96 96" role="img" aria-label="Wind from ${esc(w.wind_from || "")}, blowing toward ${esc(L_.compass(rot) || "")}">
      <circle cx="48" cy="48" r="31" fill="none" stroke="#34503f"/>${ticks}
      <g transform="rotate(${rot} 48 48)"><path d="M48 22l9 16h-6v26h-6V38h-6z" fill="#8cc6e6"/></g></svg>`;
  }

  function renderConditions() {
    const el = $("#pane-conditions");
    if (!state.location) { el.innerHTML = `<div class="empty"><h3>No area yet</h3><p>Pick a place to load weather and nearby infrastructure.</p></div>`; return; }
    const w = state.weather;
    let weather;
    if (w) {
      const hrs = w.next_hours || [];
      const maxW = Math.max(1, ...hrs.map((h) => h.wind_kmh || 0));
      weather = `<div class="section"><h3>Weather <small>${esc(w.source || "")}</small></h3>
        <div class="wind-rose">${windRose(w)}<div><div style="font-family:var(--display);font-weight:800;font-size:30px;line-height:1">${fmt(w.wind_kmh)} km/h</div>
          <div>from ${esc(w.wind_from || "n/a")} (${fmt(w.wind_dir, "&deg;", 0)}), gusts ${fmt(w.gust_kmh, " km/h")}</div>
          <div style="color:var(--lichen);font-size:13px">Smoke and fire tend to move toward ${esc(L_.compass(L_.downwind(w.wind_dir)) || "n/a")}.</div></div></div>
        <div class="stats four">
          <div class="stat"><div class="v">${fmt(w.temp_c)}<small>&deg;C</small></div><div class="k">Temperature</div></div>
          <div class="stat"><div class="v">${fmt(w.rh, "", 0)}<small>%</small></div><div class="k">Humidity</div></div>
          <div class="stat"><div class="v">${fmt(w.gust_kmh, "", 0)}<small>km/h</small></div><div class="k">Gusts</div></div>
          <div class="stat"><div class="v">${fmt(w.precip_mm)}<small>mm</small></div><div class="k">Precipitation</div></div>
        </div>
        ${hrs.length ? `<h4>Wind speed, next ${hrs.length} hours</h4><div class="hours" role="img" aria-label="Wind speed forecast bars">${hrs.map((h) => `<i style="height:${Math.round(((h.wind_kmh || 0) / maxW) * 100)}%" title="${esc(h.time)}: ${fmt(h.wind_kmh, " km/h")}"></i>`).join("")}</div>
          <div class="hours-axis"><span>${esc((hrs[0].time || "").slice(11, 16))} UTC</span><span>max ${fmt(maxW, " km/h")}</span><span>${esc((hrs[hrs.length - 1].time || "").slice(11, 16))} UTC</span></div>` : ""}
      </div>`;
    } else {
      weather = `<div class="section"><h3>Weather</h3>${state.weatherError ? `<p class="notice error">${esc(state.weatherError)}</p>` : `<div class="skeleton"></div><div class="skeleton" style="width:70%"></div>`}</div>`;
    }
    const s = state.summary;
    const firms = s ? `<div class="section"><h3>NASA FIRMS detections</h3><div class="stats four">
        <div class="stat"><div class="v">${s.count}</div><div class="k">Detections</div></div>
        <div class="stat"><div class="v">${fmt(s.avg_frp)}<small>MW</small></div><div class="k">Average fire power</div></div>
        <div class="stat"><div class="v">${fmt(s.max_frp)}<small>MW</small></div><div class="k">Max fire power</div></div>
        <div class="stat"><div class="v">${s.high_intensity}</div><div class="k">Above 10 MW</div></div></div>
        <p style="font-size:13px;color:var(--lichen)">Confidence labels: ${s.confidence.high} high, ${s.confidence.nominal} nominal, ${s.confidence.low} low${s.confidence.unknown ? `, ${s.confidence.unknown} unknown` : ""}. First seen ${esc(s.first_utc || "n/a")}, latest ${esc(s.last_utc || "n/a")}.</p></div>`
      : `<div class="section"><h3>NASA FIRMS detections</h3><p class="empty">Not fetched yet.</p></div>`;

    let assets;
    if (state.assets) {
      const counts = {};
      state.assets.forEach((a) => (counts[ASSET[a.type] ? a.type : "other"] = (counts[ASSET[a.type] ? a.type : "other"] || 0) + 1));
      const chips = Object.keys(counts).map((t) => `<button type="button" class="chip" data-type="${t}" aria-pressed="${state.assetFilter.has(t)}">${ASSET[t].label} ${counts[t]}</button>`).join("");
      const rows = state.assets.filter((a) => state.assetFilter.has(ASSET[a.type] ? a.type : "other")).slice(0, 150)
        .map((a) => `<tr><td>${esc(a.name || "Unnamed")}</td><td>${ASSET[a.type] ? ASSET[a.type].label : esc(a.type)}</td><td class="num">${fmt(a.dist_km, " km")}</td></tr>`).join("");
      assets = `<div class="section"><h3>Nearby infrastructure <small>OpenStreetMap, may be incomplete</small></h3>
        ${state.assets.length ? `<div class="filter" role="group" aria-label="Filter infrastructure">${chips}</div>
        <table><thead><tr><th>Name</th><th>Type</th><th class="num">From tower</th></tr></thead><tbody>${rows}</tbody></table>` : `<p class="empty">No fire stations, hospitals, helipads, airfields or shelters are mapped in this radius.</p>`}</div>`;
    } else {
      assets = `<div class="section"><h3>Nearby infrastructure</h3>${state.assetsError ? `<p class="notice error">${esc(state.assetsError)}</p>` : `<div class="skeleton"></div><div class="skeleton" style="width:60%"></div>`}</div>`;
    }
    el.innerHTML = weather + firms + assets;
    $$(".chip", el).forEach((c) => c.addEventListener("click", () => {
      const t = c.dataset.type;
      state.assetFilter.has(t) ? state.assetFilter.delete(t) : state.assetFilter.add(t);
      renderConditions(); drawData(false);
    }));
  }

  const SECTION_ORDER = [
    ["level", "Level"], ["confidence", "Confidence"], ["signal", "Signal strength"], ["summary", "Summary"],
    ["findings", "What the data shows"], ["reasoning", "How it reasoned"], ["downwind", "Downwind"],
    ["tasks", "Tasks"], ["authorities", "Likely authorities"], ["actions", "Actions"],
    ["priority", "Priority"], ["objective", "Objective"], ["verify first", "Verify first"], ["public", "For the public"],
    ["missing", "Not in the data"], ["preamble", "Other notes"],
  ];

  function stageBody(id) {
    const r = res(id);
    const st = state.run && state.run.statuses[id];
    const live = state.run && state.run.stream[id];
    if (!r) {
      if (st === "running") return `<div class="stage-body"><p class="stream" data-stream="${id}">${esc(live || "")}</p>${live ? "" : '<div class="skeleton"></div><div class="skeleton" style="width:80%"></div>'}</div>`;
      return `<div class="stage-body"><p class="empty">Waiting.</p></div>`;
    }
    if (r.error) return `<div class="stage-body"><p class="notice error">${esc(r.error)}</p></div>`;
    const s = r.sections || {};
    let html = "";
    SECTION_ORDER.forEach(([k, title]) => {
      if (!(k in s)) return;
      const v = s[k];
      html += `<h4>${title}</h4>` + (Array.isArray(v) ? `<ul>${list(v)}</ul>` : `<p>${esc(v)}</p>`);
    });
    if (!html) html = `<p class="stream">${esc(r.text)}</p>`;
    const bad = r.unverified_numbers || [];
    html += bad.length
      ? `<p class="check flag">Number check: ${bad.map(esc).join(", ")} ${bad.length === 1 ? "does" : "do"} not appear in the fact sheet or earlier stages. Treat ${bad.length === 1 ? "it" : "them"} with care.</p>`
      : `<p class="check">Number check: every number here appears in the source data.</p>`;
    if (r.thinking) html += `<details class="thinking"><summary>Model's own thinking${state.run.demo ? "" : " (summarized)"}</summary><pre>${esc(r.thinking)}</pre></details>`;
    if (r.warning) html += `<p class="notice">${esc(r.warning)}</p>`;
    return `<div class="stage-body">${html}</div>`;
  }

  function renderReasoning() {
    const el = $("#pane-reasoning");
    if (!state.run) {
      el.innerHTML = `<div class="empty"><h3>No reasoning yet</h3><p>Press <b>Run analysis</b>. Seven stages read one shared fact sheet. Each one shows what it saw, how it reasoned and what the data does not say.</p></div>`;
      return;
    }
    const open = new Set($$("details.stage-card[open]", el).map((d) => d.dataset.step));
    const steps = (state.status && state.status.steps) || [];
    const meta = state.run.model ? `<p style="font-size:13px;color:var(--lichen);margin:0 0 12px">${state.run.demo ? "Pre-written demo answers, replayed" : `Model: ${esc(state.run.model)}`}${state.run.elapsed_ms != null ? `, ${(state.run.elapsed_ms / 1000).toFixed(1)} s end to end` : ""}.</p>` : "";
    const facts = state.run.facts ? `<details class="section facts" ${open.has("facts") ? "open" : ""} data-step="facts"><summary style="cursor:pointer"><b>Fact sheet</b> <span style="color:var(--lichen);font-size:13px">the only data every stage is allowed to use</span></summary><pre>${esc(state.run.facts)}</pre></details>` : "";
    el.innerHTML = verdictHtml() + meta + facts + steps.map(([id, name], i) => {
      const r = res(id);
      const st = state.run.statuses[id] || "idle";
      const isOpen = open.has(id) || (st === "running") || (i === 0 && !open.size && r);
      return `<details class="stage-card" data-step="${id}" ${isOpen ? "open" : ""}>
        <summary><span class="n">${i + 1}</span><span class="t">${esc(name)}<small>${esc(STEP_HELP[id] || "")}</small></span>
        <span class="ms">${st === "running" ? "working" : st === "error" ? "failed" : r && r.ms ? (r.ms / 1000).toFixed(1) + " s" : ""}</span></summary>
        ${stageBody(id)}</details>`;
    }).join("");
  }

  function renderDispatch() {
    const el = $("#pane-dispatch");
    const c = res("command");
    if (!c || c.error) {
      el.innerHTML = c && c.error ? `<p class="notice error">${esc(c.error)}</p>` :
        `<div class="empty"><h3>No brief yet</h3><p>The dispatch brief is the last stage. It turns the plan into something a duty officer can read in 20 seconds.</p></div>`;
      return;
    }
    const s = sec("command"), p = sec("plan");
    const pri = L_.asList(s.priority)[0] || c.level || "";
    el.innerHTML = `<p class="draft-tag">Draft for human review. Not an order and not a public alert.${state.run.demo ? " Demo answer." : ""}</p>
      <div class="brief">
        <div class="pri" style="color:var(--lvl-${(c.level || "unknown").toLowerCase()})">${esc(pri)}</div>
        ${s.objective ? `<p class="obj">${esc(L_.asList(s.objective).join(" "))}</p>` : ""}
        ${s.actions ? `<h4>Actions</h4><ul>${list(s.actions)}</ul>` : ""}
        ${s["verify first"] ? `<h4>Verify first</h4><ul>${list(s["verify first"])}</ul>` : ""}
        ${s.reasoning ? `<h4>Why</h4><ul>${list(s.reasoning)}</ul>` : ""}
        <p class="public">${esc(L_.asList(s.public).join(" ") || "Members of the public: follow local officials and call 911 in an emergency.")}</p>
      </div>
      <div class="row-actions">
        <button type="button" class="btn secondary" id="copyBrief">Copy brief</button>
        <button type="button" class="btn secondary" id="downloadBrief">Download brief (.md)</button>
      </div>
      ${p.actions ? `<div class="section"><h3>Response plan</h3><ol class="plan-list">${list(p.actions)}</ol></div>` : ""}
      ${p.missing ? `<div class="section"><h3>What the plan cannot know</h3><ul>${list(p.missing)}</ul></div>` : ""}`;
    const md = () => L_.briefMarkdown({ ...state.run, location: state.location, radius_km: state.radius, summary: state.summary, query: state.query,
      generated: new Date().toISOString(), disclaimer: (state.status && state.status.disclaimer) || "" });
    $("#copyBrief").addEventListener("click", async (e) => {
      try { await navigator.clipboard.writeText(md()); e.target.textContent = "Copied"; }
      catch (_) { e.target.textContent = "Copy failed: use Download"; }
      setTimeout(() => (e.target.textContent = "Copy brief"), 1800);
    });
    $("#downloadBrief").addEventListener("click", () => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([md()], { type: "text/markdown" }));
      a.download = `watchtower-brief-${new Date().toISOString().slice(0, 16).replace(/[:T]/g, "")}.md`;
      a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    });
  }

  function renderAll() {
    renderOverview(); renderConditions(); renderReasoning(); renderDispatch(); renderRelay(); renderDataChip();
  }

  // ------------------------------------------------------------------ keys / mode
  function renderKeys() {
    const s = state.status;
    if (!s) return;
    const prov = s.ai_provider === "cerebras" ? "Cerebras" : "Claude";
    $("#keys").innerHTML = `<span class="key ${s.firms_ready ? "on" : "off"}">FIRMS ${s.firms_ready ? "ready" : "key missing"}</span>
      <span class="key ${s.ai_ready ? "on" : "off"}">${prov} ${s.ai_ready ? "ready" : "key missing"}</span>`;
    $("#disclaimerText").textContent = s.disclaimer;
  }

  function setMode(mode) {
    state.mode = mode;
    document.body.dataset.mode = mode;
    $$(".mode-btn").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === mode)));
    state.run = null;
    if (mode === "demo" && state.demo) {
      const d = state.demo;
      Object.assign(state, { location: d.location, radius: d.radius_km, query: d.query, detections: d.detections, summary: d.summary,
        clusters: d.clusters, notices: [], age_hours: null, weather: d.weather, assets: d.assets, weatherError: null, assetsError: null });
      setStatus("Demo loaded. Press Run analysis.");
    } else {
      Object.assign(state, { location: null, query: null, detections: [], summary: null, clusters: [], notices: [], weather: null, assets: null, weatherError: null, assetsError: null });
      state.radius = Number($("#radius").value);
      const s = state.status || {};
      const missing = [!s.firms_ready && "FIRMS_MAP_KEY", !s.ai_ready && (s.ai_key_name || "ANTHROPIC_API_KEY")].filter(Boolean);
      setStatus(missing.length ? `Missing in .env: ${missing.join(", ")}. Search and weather still work.` : "Search a place to begin.", missing.length ? "warn" : "");
    }
    drawRing(); drawData(true); renderAll();
  }

  // ------------------------------------------------------------------ live inputs
  function setLocation(loc, refit = true) {
    state.location = loc;
    state.query = null; state.detections = []; state.summary = null; state.clusters = []; state.notices = [];
    state.weather = null; state.assets = null; state.weatherError = null; state.assetsError = null; state.run = null;
    $("#placeInput").value = loc.name;
    drawRing(); drawData(refit); renderAll();
    loadSurroundings();
    setStatus("Tower placed. Now fetch detections.");
  }

  async function loadSurroundings() {
    const loc = state.location;
    if (!loc) return;
    const q = `lat=${loc.lat}&lon=${loc.lon}`;
    api(`/api/weather?${q}`).then((w) => { if (state.location === loc) { state.weather = w; drawData(false); renderConditions(); } })
      .catch((e) => { if (state.location === loc) { state.weatherError = e.message; renderConditions(); } });
    api(`/api/assets?${q}&radius_km=${Math.min(state.radius, 50)}`).then((a) => { if (state.location === loc) { state.assets = a.assets; drawData(false); renderConditions(); } })
      .catch((e) => { if (state.location === loc) { state.assetsError = e.message; renderConditions(); } });
  }

  let suggestions = [], activeIdx = -1;
  function showSuggestions(items) {
    suggestions = items; activeIdx = -1;
    const ul = $("#placeList");
    if (!items.length) { ul.hidden = true; return; }
    ul.innerHTML = items.map((r, i) => `<li role="option" id="opt${i}" aria-selected="false" data-i="${i}">${esc(r.name)}</li>`).join("");
    ul.hidden = false;
    $$("li", ul).forEach((li) => li.addEventListener("mousedown", (e) => { e.preventDefault(); pick(Number(li.dataset.i)); }));
  }
  function pick(i) {
    const r = suggestions[i];
    $("#placeList").hidden = true;
    if (r) setLocation(r);
  }

  async function search() {
    const q = $("#placeInput").value.trim();
    if (!q) { setStatus("Type a place name or coordinates.", "warn"); return; }
    setStatus("Searching...");
    try {
      const { results } = await api(`/api/geocode?q=${encodeURIComponent(q)}`);
      if (!results.length) { setStatus(`No place called "${q}" found. Try adding a state or country.`, "warn"); showSuggestions([]); return; }
      if (results.length === 1) { showSuggestions(results); pick(0); return; }
      showSuggestions(results); setStatus(`${results.length} matches. Pick one.`);
    } catch (e) { setStatus(e.message, "error"); }
  }

  async function fetchDetections() {
    if (!state.location) { setStatus("Place the tower first: search a place or click the map.", "warn"); return; }
    const btn = $("#fetchBtn"); btn.disabled = true;
    setScanning(true); setStatus("Asking NASA FIRMS for detections...");
    const p = new URLSearchParams({ lat: state.location.lat, lon: state.location.lon, radius_km: state.radius,
      source: $("#source").value, date: $("#date").value, days: $("#days").value });
    try {
      const d = await api(`/api/firms?${p}`);
      Object.assign(state, { query: d.query, detections: d.detections, summary: d.summary, clusters: d.clusters, notices: d.notices, age_hours: d.age_hours, run: null });
      drawData(false); renderAll();
      setStatus(d.summary.count ? `${d.summary.count} detections in ${state.clusters.length} cluster(s). Run analysis next.` : "No detections. You can still run analysis with an image.");
      selectTab("overview");
    } catch (e) { setStatus(e.message, "error"); }
    finally { setScanning(false); btn.disabled = false; }
  }

  // ------------------------------------------------------------------ image
  function initImage() {
    const input = $("#imageInput"), drop = $("#drop");
    const take = (file) => {
      if (!file) return;
      if (!/^image\/(png|jpeg)$/.test(file.type)) { setStatus("Use a PNG or JPEG image.", "warn"); return; }
      const img = new Image();
      img.onload = () => {
        const scale = Math.min(1, 1600 / Math.max(img.width, img.height));
        const c = document.createElement("canvas");
        c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        state.image = c.toDataURL("image/jpeg", 0.85);
        URL.revokeObjectURL(img.src);
        $("#dropPreview").src = state.image; $("#dropPreview").hidden = false; $("#dropText").hidden = true; $("#clearImage").hidden = false;
        $("#dropPreview").alt = `Uploaded image: ${file.name}`;
        renderOverview();
        setStatus("Image added. The detection fusion stage will look at it.");
      };
      img.onerror = () => setStatus("That image could not be read.", "error");
      img.src = URL.createObjectURL(file);
    };
    input.addEventListener("change", () => take(input.files[0]));
    drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
    ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
    drop.addEventListener("drop", (e) => take(e.dataTransfer.files[0]));
    $("#clearImage").addEventListener("click", () => {
      state.image = null; input.value = "";
      $("#dropPreview").hidden = true; $("#dropText").hidden = false; $("#clearImage").hidden = true;
      renderOverview();
    });
  }

  // ------------------------------------------------------------------ analysis
  let rafPending = false;
  function flushStreams() {
    rafPending = false;
    Object.entries(state.run.stream).forEach(([id, txt]) => {
      const el = document.querySelector(`[data-stream="${id}"]`);
      if (el) {
        el.textContent = txt;
        el.parentElement.querySelectorAll(".skeleton").forEach((s) => s.remove());
      }
    });
  }

  function handleEvent(ev) {
    const run = state.run;
    switch (ev.type) {
      case "facts": run.facts = ev.text; renderReasoning(); break;
      case "tool":
        if (ev.status === "done" && ev.id === "weather") { state.weather = ev.data; drawData(false); renderConditions(); }
        if (ev.status === "done" && ev.id === "assets") { state.assets = ev.data; drawData(false); renderConditions(); }
        if (ev.status === "running") setStatus(ev.id === "weather" ? "Getting weather..." : "Finding nearby infrastructure...");
        break;
      case "step":
        run.statuses[ev.id] = ev.status;
        if (ev.status === "done") { run.results[ev.id] = ev.result; if (ev.result.model) run.model = ev.result.model; }
        if (ev.status === "error") run.results[ev.id] = { error: ev.error, sections: {} };
        if (ev.status === "running") setStatus(`Reasoning: ${((state.status.steps || []).find((s) => s[0] === ev.id) || [])[1] || ev.id}...`);
        renderRelay(); renderReasoning();
        if (["fusion", "risk"].includes(ev.id)) renderOverview();
        if (ev.id === "command" || ev.id === "plan") renderDispatch();
        break;
      case "delta":
        if (ev.kind === "text") {
          run.stream[ev.id] = (run.stream[ev.id] || "") + ev.text;
          if (!rafPending) { rafPending = true; requestAnimationFrame(flushStreams); }
        }
        break;
      case "done": {
        run.running = false; run.elapsed_ms = ev.elapsed_ms;
        renderAll();
        const errs = Object.values(run.results).filter((r) => r.error).length;
        setStatus(errs ? `Finished with ${errs} failed stage(s). See Reasoning.` : `Analysis finished in ${(ev.elapsed_ms / 1000).toFixed(1)} s.`, errs ? "warn" : "");
        break;
      }
      case "fatal":
        run.running = false; setStatus(ev.error, "error"); renderAll(); break;
    }
  }

  async function runAnalysis() {
    if (state.run && state.run.running) return;
    const demo = state.mode === "demo";
    if (!demo) {
      if (!state.location) { setStatus("Place the tower first.", "warn"); return; }
      if (!state.summary && !state.image) { setStatus("Fetch detections or add an image first.", "warn"); return; }
    }
    const btn = $("#runBtn"); btn.disabled = true;
    state.run = { results: {}, statuses: {}, stream: {}, running: true, demo, facts: null, elapsed_ms: null, model: demo ? "demo" : null };
    renderAll();
    selectTab("reasoning");
    setStatus("Starting analysis...");
    const body = demo ? { demo: true, image: state.image } : {
      location: state.location, radius_km: state.radius, query: state.query, detections: state.detections,
      weather: state.weather, assets: state.assets, image: state.image,
    };
    try {
      const r = await fetch("/api/analyze", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!r.ok) {
        let msg = `Analysis failed (${r.status}).`;
        try { msg = (await r.json()).error || msg; } catch (_) {}
        throw new Error(msg);
      }
      const reader = r.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let nl;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, nl).trim(); buf = buf.slice(nl + 1);
          if (line) { try { handleEvent(JSON.parse(line)); } catch (e) { console.error(e); } }
        }
      }
      if (state.run.running) { state.run.running = false; setStatus("The connection closed before the analysis finished.", "warn"); renderAll(); }
    } catch (e) {
      state.run.running = false;
      if (!Object.keys(state.run.results).length) state.run = null;
      setStatus(e.message, "error"); renderAll();
    } finally { btn.disabled = false; }
  }

  // ------------------------------------------------------------------ boot
  async function boot() {
    initMap(); initTabs(); initImage(); renderLegend();
    const today = new Date();
    const d = new Date(today.getTime() - 86400000);
    $("#date").value = d.toISOString().slice(0, 10);
    $("#date").max = today.toISOString().slice(0, 10);
    const dateHint = () => {
      const days = (Date.now() - new Date($("#date").value).getTime()) / 86400000;
      $("#dateHint").textContent = days > 60 ? "Older than about 60 days: Watchtower will switch to the standard archive, which appears months after capture." : "Near real-time data, usually available about 3 hours after a satellite pass.";
    };
    $("#date").addEventListener("change", dateHint); dateHint();

    $("#radius").addEventListener("input", (e) => {
      state.radius = Number(e.target.value);
      $("#radiusOut").textContent = `${state.radius} km`;
      if (state.mode === "live" && state.location) { drawRing(); drawData(false); }
    });
    $("#radius").addEventListener("change", () => { if (state.mode === "live" && state.location) { map.fitBounds(ringPath.getBounds(), { padding: [40, 40] }); state.assets = null; loadSurroundings(); renderConditions(); } });
    $("#liveForm").addEventListener("submit", (e) => { e.preventDefault(); if (activeIdx >= 0) pick(activeIdx); else search(); });
    $("#placeInput").addEventListener("keydown", (e) => {
      const ul = $("#placeList");
      if (ul.hidden) return;
      const d = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (d) {
        e.preventDefault();
        activeIdx = (activeIdx + d + suggestions.length) % suggestions.length;
        $$("li", ul).forEach((li, i) => li.setAttribute("aria-selected", String(i === activeIdx)));
        $("#placeInput").setAttribute("aria-activedescendant", "opt" + activeIdx);
      }
      if (e.key === "Escape") ul.hidden = true;
    });
    $("#placeInput").addEventListener("blur", () => setTimeout(() => ($("#placeList").hidden = true), 150));
    $("#locateBtn").addEventListener("click", () => {
      if (!navigator.geolocation) { setStatus("This browser can't share location.", "warn"); return; }
      setStatus("Asking the browser for your location...");
      navigator.geolocation.getCurrentPosition(
        (p) => setLocation({ name: `My location ${p.coords.latitude.toFixed(3)}, ${p.coords.longitude.toFixed(3)}`, lat: p.coords.latitude, lon: p.coords.longitude }),
        () => setStatus("Location permission was denied. Search a place instead.", "warn"), { timeout: 10000 });
    });
    $("#fetchBtn").addEventListener("click", fetchDetections);
    $("#runBtn").addEventListener("click", runAnalysis);
    $$(".mode-btn").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
    $("#relay").addEventListener("click", (e) => {
      const n = e.target.closest(".node");
      if (!n) return;
      selectTab("reasoning");
      const card = document.querySelector(`details.stage-card[data-step="${n.dataset.step}"]`);
      if (card) { card.open = true; card.scrollIntoView({ behavior: "smooth", block: "start" }); }
    });
    $("#aboutBtn").addEventListener("click", () => $("#about").showModal());
    $("#sightToggle").addEventListener("click", (e) => {
      const body = $("#sightBody"), open = body.hidden;
      body.hidden = !open; e.target.setAttribute("aria-expanded", String(open)); e.target.textContent = open ? "Hide" : "Show";
    });

    try {
      const [status, demo] = await Promise.all([api("/api/status"), api("/api/demo")]);
      state.status = status; state.demo = demo;
      renderKeys();
      // Start in Live only when both keys are present
      setMode(status.firms_ready && status.ai_ready ? "live" : "demo");
    } catch (e) {
      setStatus(e.message, "error");
      renderAll();
    }
  }

  if (!window.L || !window.WTLogic) {
    setStatus("The map library could not load. Watchtower needs an internet connection for map tiles and fonts. Check it and reload.", "error");
    return;
  }
  boot();
})();
