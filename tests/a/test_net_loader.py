"""Other networks: RESCO cologne8 loaded into what the system needs (files fetched by world/nets/fetch.py)."""

import pytest
import sumolib

from world.bridge import World
from world.injector import Injector, load_scenario
from world.net_loader import build_profiles, load
from world.network import sumo_args


@pytest.fixture(scope="module")
def cologne():
    try:
        return load("cologne8")
    except OSError as error:  # not fetched and no network
        pytest.skip(f"cologne8 not available: {error}")


def test_network_info_matches_the_net(cologne):
    net = sumolib.net.readNet(str(cologne.net_file), withPrograms=True)
    info = cologne.net_info
    passenger = [e for e in net.getEdges() if e.allows("passenger")]
    assert len(info.segments) == len(passenger) == 149
    assert len(info.junctions) == len(net.getTrafficLights()) == 8
    assert all(j.phases for j in info.junctions.values())
    assert info.demo_od[0] in info.segments and info.demo_od[1] in info.segments
    # defaults are named, not hidden
    assert info.schools == [] and info.hospitals == []
    assert {"width_m", "school_zone", "hospital"} <= set(cologne.assumed)
    assert all("width_m" in s.assumed_fields for s in info.segments.values())
    lon, lat = info.segments[info.demo_od[0]].shape[0]
    assert 6 < lon < 8 and 50 < lat < 52  # Cologne


def test_detectors_sit_on_signal_approaches(cologne):
    sensors = cologne.make_sensors(lambda m: None)
    assert 16 <= len(sensors.detected) <= len(cologne.net_info.segments)
    assert set(sensors.detected) <= set(cologne.net_info.segments)


def test_profile_name_gives_the_loaded_networks_arguments(cologne):
    args = sumo_args(cologne.scenario, 3)
    assert args[args.index("--net-file") + 1] == str(cologne.net_file)
    assert args[args.index("--seed") + 1] == "3"
    assert float(args[args.index("--begin") + 1]) == 25200  # 07:00


def test_scenarios_use_real_segment_ids(cologne):
    names = cologne.scenarios()
    assert names == ["cologne8/ambulance", "cologne8/crash", "cologne8/rain"]
    segments = cologne.net_info.segments
    for name in names:
        scenario = load_scenario(name)
        assert scenario["profile"] == cologne.scenario
        for event in scenario["events"]:
            for key in ("segment", "from", "to"):
                if key in event:
                    assert event[key] in segments


def test_120_seconds_seeded_run_sends_sensor_messages(cologne):
    runs = []
    for _ in range(2):
        messages = []
        world = World(publish=messages.append)
        cologne.make_sensors(messages.append, seed=1).attach(world)
        try:
            world.start(seed=1, scenario=cologne.scenario)
            for _ in range(120):
                world.step()
        finally:
            world.close()
        runs.append(messages)
    states = [m for m in runs[0] if m.type == "road.state"]
    assert len(states) == 24  # every 5 s
    assert states[-1].ts_sim == cologne.begin_s + 120
    assert len(states[-1].junctions) == 8
    assert any(s.speed_mps for m in states for s in m.segments.values())
    again = [m for m in runs[1] if m.type == "road.state"]
    assert [m.segments for m in states] == [m.segments for m in again]  # same seed, same run


def test_crash_scenario_runs_on_the_loaded_network(cologne):
    messages = []
    world = World(publish=messages.append)
    injector = Injector(world, sensors=cologne.make_sensors(messages.append, seed=2))
    try:
        injector.load("cologne8/crash")
        for _ in range(130):
            world.step()
        stopped = [v for v in world.conn.vehicle.getIDList() if v.startswith("crash-")]
        assert stopped
    finally:
        world.close()


def test_profiles_have_the_silk_board_format(cologne, tmp_path):
    from data.history import load_profiles, write_profiles

    profiles = build_profiles(cologne, seeds=(1,), seconds=60, warmup_s=60)
    assert len(profiles) == len(cologne.net_info.segments) * 24 * 7
    path = tmp_path / "profiles.csv.gz"
    write_profiles(profiles, path)
    back = load_profiles(path)
    assert back.keys() == profiles.keys()
    key = next(k for k, p in profiles.items() if p.samples)
    assert back[key].mean_speed_mps == pytest.approx(profiles[key].mean_speed_mps, abs=1e-3)
    assert back[key].samples == profiles[key].samples
    assert any(p.samples > 0 and not p.assumed for k, p in profiles.items() if k[1] == 7)
    assert all(p.assumed for k, p in profiles.items() if k[1] == 3)


def test_brain_and_translator_take_the_loaded_network(cologne):
    from brains.pipeline import DecisionPipeline
    from integration.params import Translator

    pipe = DecisionPipeline.for_loaded_network(None, cologne, profiles=None)
    assert set(pipe.edge_by_id) >= set(cologne.net_info.segments)
    assert set(pipe.segment_to_junction.values()) == set(cologne.net_info.junctions)
    junction = next(iter(cologne.net_info.junctions))
    assert Translator.for_network(cologne).greens(junction)
