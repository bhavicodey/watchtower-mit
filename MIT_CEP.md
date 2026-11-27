# Watchtower and the MIT Climate & Energy Prize

**Track:** Climate Adaptation (wildfire management is one of the track's listed focus areas).

## What Watchtower does

Watchtower turns raw satellite fire detections into a short, explained situation brief for one area.

1. A user picks an area and a radius.
2. Watchtower pulls NASA FIRMS thermal detections for that area and groups them into clusters, with each cluster's bearing and distance from the user's point.
3. It adds current weather (Open-Meteo) and nearby fire stations, hospitals, helipads, airfields and shelters (OpenStreetMap).
4. Seven AI stages, powered by Claude (Cerebras is supported as an alternative), read one shared fact sheet and produce: what the sensors show, what needs analysing, how weather affects spread, a risk level, likely responsible authorities, a draft response plan, and a 20-second brief for a duty officer.
5. Every answer shows its reasoning, lists what the data does not say, and flags numbers that don't appear in the source data.

It is decision support for trained people. It is not an emergency warning system, and it tells users to follow local officials and call 911.

## Who the customer is

- **Fire agencies and emergency managers**, especially small county and rural departments without a dedicated intelligence or GIS team, who need a quick read on new satellite hotspots in their area.
- **Electric utilities**, which watch for fire near their lines and must make power-shutoff and patrol decisions.
- **Insurers and reinsurers**, which track active fire exposure across policies.
- **Land managers**: state and federal land agencies, tribal nations, timber companies, conservation groups and large ranches.

## Why speed matters

Wildfires can grow quickly, especially in wind and low humidity. Satellite detections are already hours old when they arrive. Then someone still has to download them, put them on a map, compare them with weather and local resources, and decide what matters. Each step takes time and expertise. Watchtower does that first pass in seconds and shows its work, so a human can check it and act sooner.

## How it fits Climate Adaptation

Climate change is making fire seasons longer and fire weather more frequent in many regions. Adaptation means helping communities and institutions live with that risk. Watchtower adapts by:

- making existing public data (NASA FIRMS, open weather and map data) usable by organisations that can't afford custom tools;
- shortening the time from detection to an informed human decision;
- being honest about uncertainty: satellite delay, missing terrain and fuel data, and incomplete maps are stated every time.

## What is real today

- A working local prototype with live NASA FIRMS, weather and map data, a seven-stage AI pipeline, and a demo mode.
- It was first built as watchtowerV2 in a one-month TKS x Cerebras sprint, and rebuilt here with a new interface.

We have no customers, pilots or performance metrics yet. Any claims about accuracy or time saved must be measured before they are made.

## Next steps we would test

- Compare Watchtower's briefs with what happened in past fires, using archived FIRMS data, and measure how often the risk level and key facts match.
- Interview fire agencies, utilities and insurers to learn which output they would actually use.
- Add fire-relevant data that is missing today: terrain, fuels, and official incident feeds.
