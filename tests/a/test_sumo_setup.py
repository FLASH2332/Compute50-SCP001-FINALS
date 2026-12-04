"""Smoke tests: the SUMO install from `uv sync` can do what the plan needs."""

import re
import subprocess
from pathlib import Path

import pytest
import sumo
import traci

BIN = Path(sumo.SUMO_HOME) / "bin"


@pytest.fixture(scope="module")
def grid(tmp_path_factory):
    """A 3x3 signalised grid with one flow across it."""
    folder = tmp_path_factory.mktemp("grid")
    net = folder / "grid.net.xml"
    subprocess.run(
        [BIN / "netgenerate", "--grid", "--grid.number=3", "--grid.length=100",
         "--grid.attach-length=100", "--default-junction-type=traffic_light",
         "-o", net],
        check=True,
        capture_output=True,
    )
    routes = folder / "grid.rou.xml"
    routes.write_text(
        '<routes><flow id="f" begin="0" end="300" period="3" from="left0A0" to="C0right0"/></routes>'
    )
    return net, routes


def start(grid, *extra):
    net, routes = grid
    traci.start([
        str(BIN / "sumo"), "-n", str(net), "-r", str(routes), "--seed=7",
        "--lateral-resolution=0.8", "--device.ssm.probability=1",
        "--device.ssm.file=NUL", "--no-step-log", *extra,
    ])


def snapshot():
    signals = {
        t: (traci.trafficlight.getPhase(t), traci.trafficlight.getNextSwitch(t) - traci.simulation.getTime())
        for t in traci.trafficlight.getIDList()
    }
    vehicles = {v: traci.vehicle.getPosition(v) for v in traci.vehicle.getIDList()}
    return signals, vehicles


def test_sumo_version_is_at_least_1_20():
    out = subprocess.run([BIN / "sumo", "--version"], check=True, capture_output=True, text=True).stdout
    major, minor = re.search(r"sumo (\d+)\.(\d+)", out).groups()
    assert (int(major), int(minor)) >= (1, 20)


def test_traci_steps_with_sublane_and_ssm(grid):
    start(grid)
    try:
        for _ in range(30):
            traci.simulationStep()
        assert traci.simulation.getTime() == 30
        assert traci.vehicle.getIDCount() > 0
    finally:
        traci.close()


def steps(count):
    for _ in range(count):
        traci.simulationStep()


def test_new_process_load_matches_live_run(grid, tmp_path):
    """Look-ahead (A7) loads the live state into a separate SUMO process."""
    from world.sumo_env import STATE_ARGS

    state = str(tmp_path / "state.xml")
    start(grid, *STATE_ARGS)
    try:
        steps(60)
        traci.simulation.saveState(state)
        steps(40)
        live_signals, live_vehicles = snapshot()
    finally:
        traci.close()

    start(grid, *STATE_ARGS, "--load-state", state)
    try:
        assert traci.simulation.getTime() == 60
        steps(40)
        signals, vehicles = snapshot()
    finally:
        traci.close()

    assert signals == live_signals
    assert vehicles.keys() == live_vehicles.keys()
    for vehicle, position in vehicles.items():
        assert position == pytest.approx(live_vehicles[vehicle], abs=0.01), vehicle
