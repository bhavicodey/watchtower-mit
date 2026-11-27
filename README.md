# Watchtower

Watchtower watches one area for wildfire signals. It pulls NASA FIRMS satellite fire detections, groups them into clusters, measures each cluster's bearing and distance from your point, adds weather and nearby emergency infrastructure, and then has an AI reason through what it all could mean, in plain language, with its reasoning shown.

AI reasoning is powered by Claude. Cerebras is supported as an alternative.

> **Not an emergency warning system.** Satellite detections are delayed (usually by hours) and can miss fires under cloud or smoke, or flag hot sources that are not fires. Watchtower is a decision-support prototype for trained people. Follow local officials. In an emergency call 911.

This is a fresh rebuild of `watchtowerV2` (a Streamlit app from the TKS x Cerebras sprint). It does the same jobs (see "Feature map" below) with a new interface, for the MIT Climate & Energy Prize. See [MIT_CEP.md](MIT_CEP.md).

---

## Quick start

You need **Python 3.9 or newer**. Nothing else is required. The Claude SDK is installed automatically if possible; if it isn't, Watchtower uses a built-in fallback.

**Windows:** double-click `start.bat` (or run `start.bat` in a terminal).

**macOS / Linux:**

```sh
./start.sh
```

Or run it directly with `python server.py`. Your browser opens at http://localhost:8000. Your browser needs internet access for the map tiles, fonts and the Leaflet map library.

With no keys, Watchtower opens in **Demo** mode. Demo uses a small synthetic, FIRMS-shaped sample near Paradise, California, and pre-written AI answers. Everything in Demo is labelled "Demo data".

---

## Keys (`.env`)

The first run copies `.env.example` to `.env`. Open `.env` in a text editor and fill in:

| Setting | Needed for | Where to get it |
|---|---|---|
| `FIRMS_MAP_KEY` | Live satellite detections | Free. Go to https://firms.modaps.eosdis.nasa.gov/api/map_key/, enter your email, and the key is emailed to you. |
| `ANTHROPIC_API_KEY` | Live AI reasoning (default provider) | https://console.anthropic.com, then Settings, then API keys. The API is billed separately from a Claude.ai subscription. |
| `AI_MODEL` | Optional | Default `claude-opus-5-5`. Use `claude-haiku-5-5` for a cheaper, faster model. |
| `AI_EFFORT` | Optional | `low` (default, fastest), `medium` or `high`. |
| `AI_SHOW_THINKING` | Optional | `true` (default) shows the model's summarized thinking in the Reasoning tab. |
| `AI_PROVIDER` | Optional | `claude` (default) or `cerebras`. |
| `CEREBRAS_API_KEY` | Only if `AI_PROVIDER=cerebras` | https://cloud.cerebras.ai, API Keys page. |
| `CEREBRAS_MODEL` | Optional | Default `qwen-3.8-27b`. The original app's `gemma-4-31b` was removed from Cerebras shared inference in September 2026. |
| `PORT` | Optional | Default `8000`. |

Rules for keys:

- Keys are read **only** from `.env` (or your environment). They are never sent to the browser, printed or logged. The browser only sees whether each key is present.
- `.env` is in `.gitignore`. Never commit it, paste it in chat, or put it in a screenshot.
- The old names from watchtowerV2 (`FIRMS_API_KEY`, `CERBRAS_API_KEY`) still work.
- Weather (Open-Meteo), place search (OpenStreetMap Nominatim) and infrastructure (OpenStreetMap Overpass) need no key.

---

## How to use it

1. Switch to **Live** at the top.
2. Search a place, type coordinates like `39.76, -121.62`, use your location, or click the map. A brass fire-finder ring appears around the point.
3. Set the radius (5 to 150 km), satellite (VIIRS S-NPP, NOAA-20, NOAA-21 or MODIS), start date and number of days (1 to 5).
4. Optional: drop in a PNG or JPEG image (satellite or camera). The detection fusion stage compares it with the hotspots.
5. Press **Fetch detections**. Hotspots appear, coloured by fire radiative power, with dashed sight lines from your point to each cluster labelled with bearing and distance. Weather and nearby fire stations, hospitals, helipads, airfields and shelters load at the same time. A wind arrow on the ring points downwind.
6. Press **Run analysis**. Seven AI stages run; you can watch them in the relay at the bottom of the map. Three of them run in parallel.
7. Read the four tabs:
   - **Overview:** risk level, key numbers, data age, clusters (click one to fly to it), uploaded image.
   - **Conditions:** wind rose, temperature, humidity, gusts, 12-hour wind forecast, FIRMS statistics, and a filterable infrastructure table.
   - **Reasoning:** the shared fact sheet, then every stage with what it saw, how it reasoned, what's missing, the model's summarized thinking, and a number check.
   - **Dispatch:** a 20-second brief for a duty officer (marked as a draft for human review), the response plan, and Copy / Download (.md) buttons.

If the date is older than about 60 days, Watchtower switches to the FIRMS standard-processing archive (`_SP`) automatically and tells you, as the original app did.

---

## How the AI is kept honest

- **One fact sheet.** The server builds a plain-text fact sheet from the data (counts, fire power, clusters, times, weather, infrastructure) and a list of what is *not* in the data (terrain, fuels, perimeter, evacuation orders, incident name...). Every stage gets the same sheet, and you can read it in the Reasoning tab.
- **Ground rules in every prompt:** use only the fact sheet; never invent fire names, numbers, places, units or zones; say "not in the data"; call hotspots hotspots, not confirmed fires; label general knowledge as such; point the public to officials and 911.
- **Fixed answer format** (Summary, Findings, Reasoning, Missing...), so each answer shows its reasoning in plain language.
- **Number check.** Each answer is scanned for numbers that don't appear in the fact sheet or earlier stages, and the UI flags them. It is a simple check, not proof, but it catches made-up figures.
- **Partial failure is visible.** If one stage fails, the others still run and the failed one says why.

---

## Feature map (original to new)

| watchtowerV2 (Streamlit) | Watchtower (this build) |
|---|---|
| Sandbox Demo / Live Intelligence modes | Demo / Live switch; Demo needs no keys and is clearly labelled |
| Location search (Nominatim), radius 5 to 150 km, satellite select, start date | Same, plus coordinates, use-my-location, click-to-place, NOAA-21 and 1 to 5 days |
| NRT to SP swap for dates older than 60 days, empty-result warning | Same, with plain-language notices |
| Optional image upload sent to the fusion agent | Same (drag and drop, resized in the browser) |
| Center preview map | Live map with fire-finder ring |
| Fetch FIRMS data, UTC timestamps | Same, plus clustering, bearing/distance, data age |
| Open-Meteo weather (temp, wind speed/direction, humidity) | Same, plus gusts, precipitation, 12-hour wind forecast |
| Overpass assets: fire stations, hospitals, helipads, aerodromes, shelters | Same, with distances and type filters |
| 7 agents: fusion, orchestrator, context, risk, jurisdiction, plan, command | Same 7 stages; context/risk/jurisdiction run in parallel; each gets real weather and infrastructure data |
| Progress bar and elapsed time | Live relay graph with per-stage timing and streaming text |
| Tactical map: FRP-coloured hotspots, asset icons, popups | Same, plus satellite/terrain/street base maps, sight lines, wind arrow, legend |
| Environment & Assets tab: weather cards, FIRMS metrics, asset table | Conditions tab |
| Multi-agent tab: pipeline view, threat badge, expanders | Reasoning tab |
| Command Dispatch tab: dispatch card, response plan | Dispatch tab, plus copy/download |
| Idle empty state, missing-secret errors | Empty, loading and error states throughout; missing keys shown in the header |

---

## Project layout

```
server.py               local web server and API routes (standard library)
watchtower/
  config.py             reads .env; keys never leave the server
  firms.py              FIRMS URL, CSV parsing, NRT/SP switch, summary, clustering
  sources.py            geocoding, weather, infrastructure, FIRMS download
  agents.py             fact sheet, prompts, 7-stage pipeline, answer parsing, number check
  ai.py                 AI provider interface: Claude (default) or Cerebras
  demo.py               demo scenario loader and replay
data/                   demo_firms.csv (synthetic) and demo_scenario.json
static/                 index.html, css/app.css, js/app.js, js/logic.js
tests/                  test_core.py (Python) and test_logic.js (Node)
```

API routes: `GET /api/status`, `/api/demo`, `/api/geocode?q=`, `/api/firms?lat&lon&radius_km&source&date&days`, `/api/weather?lat&lon`, `/api/assets?lat&lon&radius_km`, and `POST /api/analyze` (streams newline-delimited JSON events).

## Tests

```sh
python -m unittest discover -s tests
node tests/test_logic.js
```

## Notes and limits

- FIRMS near-real-time data is usually available about 3 hours after a satellite pass. Satellites pass a given spot only a few times a day.
- OpenStreetMap infrastructure can be incomplete. The infrastructure search is capped at 50 km to keep the public Overpass server happy.
- Nominatim and Overpass are free public services with fair-use limits. Don't hammer them.
- Claude calls cost money per token. `AI_MODEL=claude-haiku-5-5` and `AI_EFFORT=low` keep costs down.

## Credits

Data: NASA FIRMS (LANCE), Open-Meteo, OpenStreetMap contributors. Imagery: Esri. Map: Leaflet. Reasoning: Anthropic Claude (Cerebras optional). Original concept and watchtowerV2 by the Watchtower team.
