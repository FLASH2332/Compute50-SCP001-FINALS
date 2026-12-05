# data/real: real Bengaluru data behind the simulation defaults

Design: `docs/superpowers/specs/2026-12-05-benchmark-design.md`, section 2c. Sources, licences and credits: `SOURCES.md`.
Each input has a script that fetches or derives it and a committed output, so the simulation runs offline.

## Done

| Input | Script | Output | Used by |
|---|---|---|---|
| Weather history, Open-Meteo, 2023-2025 | `weather.py` | `weather_silkboard_2023_2025.json`, `weather_typical_day.json` | `world/weather.py`: default rain of every run that sets none (REAL). A scenario or injected rain event replaces it (SYNTHETIC). |
| Vehicle mix, UVH-26 | `vehicle_mix.py` | `uvh26_vehicle_mix.json` | `config/world.yaml` `demand.mix` |
| BMTC stops and timetables | `bmtc.py` | `bmtc_corridor.json` | `world/bus_demand.py`, run by `world.build_network.build_demand()`; writes `world/net/busstops.add.xml` and adds bus vehicles to `world/net/demand_*.rou.xml.gz` |

Rebuild: `uv run python -m data.real.weather`, `... vehicle_mix DIR`, `... bmtc GTFS_DIR` (DIR = new empty folder; GTFS_DIR = unzipped `bmtc.zip`), then
`uv run python -c "from world.build_network import build_demand; build_demand()"`.
(`python -m world.build_network` also rebuilds the road network, which is not needed here.)

## What is real and what is not

- Weather default: the **median** rain of each hour of day over 3 years. Bengaluru is dry in most hours, so this is 0 mm/h at every hour (condition "clear", provenance REAL). `wet_share` in the file says how often it does rain (6 to 35 % of hours depending on the hour). It is a grid-cell reanalysis, not a gauge. Wet days still come from scenario rain events.
- Vehicle mix: UVH-26 counts boxes in frames from about 2,800 Bengaluru CCTV cameras (Feb 2025, 06:00-18:00), not unique vehicles and not Silk Board. Mapping: Two-wheeler -> two_wheeler; Three-wheeler -> auto; Hatchback, Sedan, SUV, MUV, Van, Tempo-traveller -> car; Bus, Mini-bus -> bus; Truck, LCV -> truck; Bicycle and Others dropped (not simulated), shares renormalised. Tempo-traveller (12-seat van, ~5.5 m) is a car-size vehicle, not an 11 m bus. Class counts are computed from the released annotation files, not from the paper's tables.
- BMTC buses: stop positions and trip times are REAL as published by the Namma BMTC app (known to contain errors; arrival times only, interpolated where missing). Weekday services only. A trip is kept if it calls at two or more stops in the bbox. Stops snap to the nearest bus-allowed edge within 40 m, on the kerb (highest-index) lane; a trip runs the shortest path between its stops. 44 route variants are dropped because their stops cannot be joined in our network. **Dwell time (20 s) and stop length (12 m) are ASSUMED** (`config/world.yaml` `demand.buses`). The bus departs at the clock time of its first corridor stop, at the start of that stop's edge.
- Bus share: the scheduled buses number 569-724 per 4,500 s window (about 20 % of all vehicles), more than the UVH-26 bus share (3.25 %), so the randomly generated bus share is 0 in every profile (`mix_<profile>` in `vtypes.add.xml`). This is what the timetable says; Silk Board is a BMTC hub, but the UVH-26 cameras are city-wide.

## Not done: source blocked

data.opencity.in is not reachable from this environment, so these are not done and the simulation keeps its assumed values:

- Signal timings (BTP timing sheets): still SUMO-generated 90 s cycles.
- Crash history and black spots (BTP data): `data/blackspots.csv` is still SYNTHETIC.
- Traffic counts / volumes (consultant reports): demand is not calibrated; trip rates are still assumed.
