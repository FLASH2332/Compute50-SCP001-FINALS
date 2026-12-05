"""BMTC bus stops and timetables inside the corridor, from the community GTFS.

uv run python -m data.real.bmtc GTFS_DIR     GTFS_DIR = the unzipped bmtc.zip from github.com/Vonter/bmtc-gtfs
                                             (ODbL; data from the Namma BMTC 2.0 app, known to have errors).
Writes data/real/bmtc_corridor.json: the stops in the bbox and, per route variant, the trips that
call there, with the clock time (seconds since midnight) each trip reaches its first corridor stop.
Timetables are REAL as published by BMTC's app (arrival times, interpolated where missing);
dwell time is not in GTFS and is ASSUMED in config/world.yaml (demand.bus_dwell_s).
"""

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from world.network import CONFIG

OUT = Path(__file__).parent / "bmtc_corridor.json"
WEEKDAY = "monday"  # the demand profiles stand for a weekday


def seconds(text):
    h, m, s = map(int, text.split(":"))
    return h * 3600 + m * 60 + s  # GTFS hours may pass 24


def read(folder, name):
    with open(Path(folder) / name, newline="", encoding="utf-8") as handle:
        yield from csv.DictReader(handle)


def extract(folder, bbox):
    west, south, east, north = bbox
    stops = {
        r["stop_id"]: {"id": r["stop_id"], "name": r["stop_name"], "lat": float(r["stop_lat"]), "lon": float(r["stop_lon"])}
        for r in read(folder, "stops.txt")
        if south <= float(r["stop_lat"]) <= north and west <= float(r["stop_lon"]) <= east
    }
    calls = defaultdict(list)  # trip -> [(sequence, stop id, arrival s)]
    for r in read(folder, "stop_times.txt"):
        if r["stop_id"] in stops:
            calls[r["trip_id"]].append((int(r["stop_sequence"]), r["stop_id"], seconds(r["arrival_time"])))
    weekday = {r["service_id"] for r in read(folder, "calendar.txt") if r[WEEKDAY] == "1"}
    routes = {r["route_id"]: r["route_short_name"] for r in read(folder, "routes.txt")}
    variants = defaultdict(lambda: {"departures": []})
    for trip in read(folder, "trips.txt"):
        stop_calls = sorted(calls.get(trip["trip_id"], []))
        if len(stop_calls) < 2 or trip["service_id"] not in weekday:
            continue  # a bus that touches one corridor stop never drives along the corridor
        key = (trip["route_id"], trip["direction_id"], tuple(c[1] for c in stop_calls))
        variants[key]["departures"].append(stop_calls[0][2])
        variants[key]["arrivals"] = [c[2] - stop_calls[0][2] for c in stop_calls]
    patterns = []
    for (route_id, direction, stop_ids), v in sorted(variants.items()):
        patterns.append({
            "route": routes[route_id], "route_id": route_id, "direction": direction,
            "stops": list(stop_ids), "offsets_s": v["arrivals"], "departures": sorted(v["departures"]),
        })
    used = {s for p in patterns for s in p["stops"]}
    return {
        "provenance": "REAL",
        "source": "https://github.com/Vonter/bmtc-gtfs (gtfs/bmtc.zip), unofficial, from the Namma BMTC 2.0 app",
        "licence": "ODbL",
        "credit": "Contains information from BMTC via Vonter/bmtc-gtfs (ODbL)",
        "bbox": bbox,
        "stops": [stops[s] for s in sorted(used)],
        "patterns": patterns,
    }


if __name__ == "__main__":
    result = extract(sys.argv[1], CONFIG["area"]["bbox"])
    OUT.write_text(json.dumps(result, separators=(",", ":")) + "\n", encoding="utf-8")
    print(len(result["stops"]), "stops,", len(result["patterns"]), "patterns,",
          sum(len(p["departures"]) for p in result["patterns"]), "trips")
