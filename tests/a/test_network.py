"""A1: the Silk Board corridor and its demand."""

import heapq
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import sumo
import sumolib

from world.network import NET_FILE, PROFILES, load_network_info, sumo_args

SUMO = str(Path(sumo.SUMO_HOME) / "bin" / "sumo")


@pytest.fixture(scope="module")
def info():
    return load_network_info()


@pytest.fixture(scope="module")
def net():
    return sumolib.net.readNet(str(NET_FILE), withPrograms=True)


def simulate(folder, profile, seed, duration_s):
    """Run one profile; return (trips by vehicle id, statistics root)."""
    trips, stats = folder / "trips.xml", folder / "stats.xml"
    subprocess.run(
        [SUMO, *sumo_args(profile, seed),
         "--end", str(PROFILES[profile] + duration_s),
         "--tripinfo-output", str(trips), "--tripinfo-output.write-unfinished",
         "--statistic-output", str(stats), "--no-step-log", "--no-warnings"],
        check=True,
        capture_output=True,
    )
    by_id = {t.get("id"): dict(t.attrib) for t in ET.parse(trips).getroot().iter("tripinfo")}
    return by_id, ET.parse(stats).getroot()


def shortest_path(net, start, goal, banned=frozenset()):
    """Length-weighted route between two edges for a passenger car."""
    queue = [(0.0, start.getID(), [start])]
    seen = set()
    while queue:
        cost, edge_id, path = heapq.heappop(queue)
        edge = path[-1]
        if edge_id == goal.getID():
            return path
        if edge_id in seen:
            continue
        seen.add(edge_id)
        for nxt in edge.getOutgoing():
            if nxt.getID() not in banned and nxt.allows("passenger"):
                heapq.heappush(queue, (cost + nxt.getLength(), nxt.getID(), path + [nxt]))
    return None


def test_six_to_eight_signalised_junctions(info, net):
    assert 6 <= len(info.junctions) <= 8
    assert set(info.junctions) == {t.getID() for t in net.getTrafficLights()}


def test_two_distinct_routes_exist_between_demo_od_pair(info, net):
    start, goal = (net.getEdge(e) for e in info.demo_od)
    main = shortest_path(net, start, goal)
    assert main
    middle = main[len(main) // 3: 2 * len(main) // 3]
    other = shortest_path(net, start, goal, banned={e.getID() for e in middle})
    assert other
    length = lambda path: sum(e.getLength() for e in path)
    shared = set(main) & set(other)
    assert length(shared) < 0.7 * length(main)
    assert length(other) < 2 * length(main)


def test_required_features_present(info):
    assert info.schools and set(info.schools) <= set(info.segments)
    assert info.hospitals and set(info.hospitals) <= set(info.segments)
    assert any(s.width_m < 6 for s in info.segments.values())
    assert any(s.one_way for s in info.segments.values())
    assert any(not s.one_way for s in info.segments.values())


def test_missing_width_is_listed_as_assumed(info, net):
    assumed = [s for s in info.segments.values() if "width_m" in s.assumed_fields]
    assert assumed
    for segment in info.segments.values():
        assert segment.length_m > 0 and segment.free_speed_mps > 0 and segment.lanes >= 1
        assert len(segment.shape) >= 2
        lon, lat = segment.shape[0]
        assert 77.5 < lon < 77.7 and 12.8 < lat < 13.0


def test_every_signalised_junction_has_a_crossing_with_width(info):
    for junction in info.junctions.values():
        assert junction.crossings, junction.id
        assert all(c.width_m > 0 for c in junction.crossings)


def test_signal_programs_have_yellow_and_all_red(info):
    for junction in info.junctions.values():
        assert any("y" in p.state and p.duration_s >= 3 for p in junction.phases), junction.id
        assert any(set(p.state) <= {"r", "s"} and p.duration_s >= 2 for p in junction.phases), junction.id


def test_demand_profiles_and_sublane():
    assert set(PROFILES) == {"offpeak", "am_peak", "pm_peak", "school_exit"}
    assert PROFILES["school_exit"] == 15 * 3600
    for profile in PROFILES:
        args = sumo_args(profile, seed=1)
        assert "--lateral-resolution" in args
        assert "--time-to-teleport" not in args  # gridlock must stay visible


def test_peak_is_busier_than_offpeak_and_traffic_is_mixed(tmp_path):
    (tmp_path / "off").mkdir()
    (tmp_path / "peak").mkdir()
    offpeak, _ = simulate(tmp_path / "off", "offpeak", 1, 600)
    peak, _ = simulate(tmp_path / "peak", "am_peak", 1, 600)
    assert len(peak) > 1.3 * len(offpeak)
    kinds = {t["vType"].split("@")[0] for t in peak.values()}
    assert kinds >= {"two_wheeler", "auto", "car", "bus", "truck"}


def test_same_seed_same_trip_stats(tmp_path):
    runs = []
    for name, seed in (("a", 7), ("b", 7), ("c", 8)):
        (tmp_path / name).mkdir()
        runs.append(simulate(tmp_path / name, "am_peak", seed, 600)[0])
    assert runs[0] == runs[1]
    assert runs[0] != runs[2]


def test_offpeak_has_no_permanent_gridlock(tmp_path):
    trips, stats = simulate(tmp_path, "offpeak", 1, 3600)
    inserted = int(stats.find("vehicles").get("inserted"))
    teleports = int(stats.find("teleports").get("total"))
    assert inserted > 500
    assert teleports < 0.01 * inserted
    assert sum(float(t["arrival"]) >= 0 for t in trips.values()) > 0.5 * inserted
