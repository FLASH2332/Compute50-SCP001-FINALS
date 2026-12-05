"""2c: real Bengaluru data as simulation defaults (data/real/, world/bus_demand.py)."""

import csv
import gzip
import json
from collections import Counter

import pytest

from data.real import bmtc, vehicle_mix
from data.real import weather as real_weather
from world.network import BUSSTOPS_FILE, CONFIG, PROFILES, route_file
from world.bridge import World
from world.weather import default_history

HERE = vehicle_mix.HERE


# Test fixtures below are tiny made-up inputs, not data.

def test_weather_typical_day_is_median_per_hour():
    reply = {"hourly": {"time": ["2024-01-01T05:00", "2024-01-02T05:00", "2024-01-03T05:00"],
                        "precipitation": [0.0, 4.0, 2.0]}}
    profile = real_weather.derive(reply)
    assert profile["rain_mm_h"]["5"] == 2.0
    assert profile["wet_share"]["5"] == pytest.approx(0.667, abs=1e-3)
    assert profile["provenance"] == "REAL"


def test_committed_weather_is_default_history():
    history = default_history()
    assert sorted(history) == list(range(24))
    saved = json.loads((HERE / "weather_typical_day.json").read_text())
    assert saved["hours_total"] == 3 * 365 * 24 + 24  # 2023-2025, one leap year


def test_class_mapping_covers_every_uvh26_class_and_shares_sum_to_one():
    saved = json.loads((HERE / "uvh26_vehicle_mix.json").read_text())
    assert set(saved["class_counts"]) == set(vehicle_mix.MAPPING)
    assert sum(saved["shares"].values()) == pytest.approx(1.0, abs=1e-3)
    assert saved["shares"] == vehicle_mix.shares(Counter(saved["class_counts"]))


def test_config_mix_is_the_uvh26_shares():
    saved = json.loads((HERE / "uvh26_vehicle_mix.json").read_text())
    assert CONFIG["demand"]["mix"] == saved["shares"]


def test_gtfs_extract_keeps_weekday_trips_with_two_corridor_stops(tmp_path):
    def write(name, header, rows):
        with open(tmp_path / name, "w", newline="") as handle:
            csv.writer(handle).writerows([header, *rows])

    west, south, east, north = CONFIG["area"]["bbox"]
    inside, outside = (south + 0.005, west + 0.005), (south - 1, west - 1)
    write("stops.txt", ["stop_id", "stop_name", "stop_lat", "stop_lon"],
          [["a", "A", inside[0], inside[1]], ["b", "B", inside[0] + 0.001, inside[1]], ["x", "X", *outside]])
    write("routes.txt", ["route_id", "route_short_name"], [["r1", "500"]])
    write("calendar.txt", ["service_id", "monday"], [["wk", "1"], ["sun", "0"]])
    write("trips.txt", ["route_id", "service_id", "trip_id", "direction_id"],
          [["r1", "wk", "t1", "0"], ["r1", "sun", "t2", "0"], ["r1", "wk", "t3", "0"]])
    write("stop_times.txt", ["trip_id", "arrival_time", "stop_id", "stop_sequence"],
          [["t1", "09:00:00", "x", 1], ["t1", "09:10:00", "a", 2], ["t1", "09:12:30", "b", 3],
           ["t2", "10:00:00", "a", 1], ["t2", "10:02:00", "b", 2],
           ["t3", "11:00:00", "a", 1]])  # one corridor stop only
    result = bmtc.extract(tmp_path, CONFIG["area"]["bbox"])
    assert [(p["route"], p["stops"], p["departures"], p["offsets_s"]) for p in result["patterns"]] == [
        ("500", ["a", "b"], [9 * 3600 + 600], [0, 150])]


def test_bus_flows_in_route_files_and_stops_in_net():
    for name in PROFILES:
        text = gzip.open(route_file(name), "rt").read()
        assert text.count('<vehicle id="bmtc_') > 100 and "busStop=" in text
    assert BUSSTOPS_FILE.read_text().count("<busStop ") > 5


def test_300s_offpeak_has_every_class_and_buses_dwelling_at_stops():
    world = World(publish=lambda message: None)
    world.start(seed=2, scenario="offpeak")
    vehicles = world.conn.vehicle
    seen, ids, at_stop = Counter(), set(), set()
    for _ in range(300):
        world.step()
        for vehicle in vehicles.getIDList():
            if vehicle not in ids:
                ids.add(vehicle)
                seen["bmtc" if vehicle.startswith("bmtc_") else vehicles.getVehicleClass(vehicle)] += 1
            if vehicle.startswith("bmtc_") and vehicles.getStopState(vehicle) & 16:
                at_stop.add(vehicle)
    for vclass in ("motorcycle", "taxi", "passenger", "truck", "bmtc"):
        assert seen[vclass] > 0, seen
    assert at_stop, "no scheduled bus stopped at a bus stop"
