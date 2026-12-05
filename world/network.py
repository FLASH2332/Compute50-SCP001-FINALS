"""The built corridor: how to run it and what is in it.

`NetworkInfo` is the `net.info` message. Move these models to `contracts/` at Task 0.
"""

import gzip
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import sumolib
import yaml
from pydantic import BaseModel, ConfigDict

from world.sumo_env import STATE_ARGS

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "config" / "world.yaml").read_text(encoding="utf-8"))
NET_DIR = ROOT / "world" / "net"
NET_FILE = NET_DIR / "silkboard.net.xml.gz"
FEATURES_FILE = NET_DIR / "features.json"
DETECTORS_FILE = NET_DIR / "detectors.add.xml"
VTYPES_FILE = NET_DIR / "vtypes.add.xml"
BUSSTOPS_FILE = NET_DIR / "busstops.add.xml"

# profile name -> simulated start time (seconds since midnight)
PROFILES = {name: p["start"] for name, p in CONFIG["demand"]["profiles"].items()}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Phase(_Model):
    state: str
    duration_s: float


class Crossing(_Model):
    id: str
    width_m: float


class Junction(_Model):
    id: str
    name: str
    lon: float
    lat: float
    phases: list[Phase]
    crossings: list[Crossing]


class Segment(_Model):
    id: str
    name: str
    length_m: float
    free_speed_mps: float
    lanes: int
    width_m: float
    one_way: bool
    shape: list[tuple[float, float]]
    assumed_fields: list[str]


class NetworkInfo(_Model):
    segments: dict[str, Segment]
    junctions: dict[str, Junction]
    schools: list[str]
    hospitals: list[str]
    demo_od: tuple[str, str]
    cameras: list[str] = []


def route_file(profile):
    return NET_DIR / f"demand_{profile}.rou.xml.gz"


def sumo_args(profile, seed):
    """Command-line arguments (without the binary) for one seeded run.

    A profile named `net:<name>` is a network from world/net_loader.py, not a Silk Board demand.
    """
    if profile.startswith("net:"):
        from world.net_loader import load
        return load(profile[4:]).sumo_args(seed)
    return [
        "--net-file", str(NET_FILE),
        "--route-files", str(route_file(profile)),
        "--begin", str(PROFILES[profile]),
        "--seed", str(seed),
        "--lateral-resolution", str(CONFIG["sublane_resolution_m"]),
        # a closed road must not stop SUMO when a vehicle bound for it departs
        "--ignore-route-errors",
        # all vehicle types exist from the first second, not only once demand uses them
        "--additional-files", f"{VTYPES_FILE},{DETECTORS_FILE},{BUSSTOPS_FILE}",
        # near-miss measures, read live over TraCI (no output file)
        "--device.ssm.probability", "1",
        "--device.ssm.measures", "TTC PET",
        "--device.ssm.thresholds", "3.0 2.0",
        "--device.ssm.file", "NUL",
        *STATE_ARGS,
    ]


def junction_nodes(tls):
    """The network nodes one traffic light controls."""
    return {connection[0].getEdge().getToNode() for connection in tls.getConnections()}


def _crossing_widths():
    """crossing edge id -> width in metres."""
    with gzip.open(NET_FILE) as handle:
        root = ET.parse(handle).getroot()
    return {
        edge.get("id"): float(edge.find("lane").get("width", 4.0))
        for edge in root.iter("edge")
        if edge.get("function") == "crossing"
    }


def _junction(net, tls, crossings):
    nodes = sorted(junction_nodes(tls), key=lambda n: n.getID())
    x = sum(n.getCoord()[0] for n in nodes) / len(nodes)
    y = sum(n.getCoord()[1] for n in nodes) / len(nodes)
    lon, lat = net.convertXY2LonLat(x, y)
    program = next(iter(tls.getPrograms().values()))
    prefixes = tuple(f":{n.getID()}_c" for n in nodes)
    return Junction(
        id=tls.getID(),
        name=CONFIG["junctions"].get(tls.getID(), tls.getID()),
        lon=lon,
        lat=lat,
        phases=[Phase(state=p.state, duration_s=p.duration) for p in program.getPhases()],
        crossings=[Crossing(id=i, width_m=w) for i, w in crossings.items() if i.startswith(prefixes)],
    )


def _segment(net, edge, way_tags):
    # OSM way id: SUMO prefixes "-" for the reverse direction and appends "#n" for splits.
    tags = way_tags.get(edge.getID().lstrip("-").split("#")[0], {})
    lanes = [lane for lane in edge.getLanes() if lane.allows("passenger")]
    assumed = []
    try:
        width = float(tags["width"])
    except (KeyError, ValueError):
        width = sum(lane.getWidth() for lane in lanes)
        assumed.append("width_m")
    if "lanes" not in tags:
        assumed.append("lanes")
    return Segment(
        id=edge.getID(),
        name=edge.getName() or "",
        length_m=edge.getLength(),
        free_speed_mps=edge.getSpeed(),
        lanes=len(lanes),
        width_m=round(width, 2),
        one_way=tags.get("oneway") in ("yes", "-1", "1", "true"),
        shape=[net.convertXY2LonLat(x, y) for x, y in edge.getShape()],
        assumed_fields=assumed,
    )


def load_network_info():
    from data.cameras import load as load_cameras
    net = sumolib.net.readNet(str(NET_FILE), withPrograms=True)
    features = json.loads(FEATURES_FILE.read_text(encoding="utf-8"))
    crossings = _crossing_widths()
    return NetworkInfo(
        segments={
            e.getID(): _segment(net, e, features["way_tags"])
            for e in net.getEdges()
            if e.allows("passenger")
        },
        junctions={t.getID(): _junction(net, t, crossings) for t in net.getTrafficLights()},
        schools=features["schools"],
        hospitals=features["hospitals"],
        demo_od=features["demo_od"],
        cameras=[c["id"] for c in load_cameras()],  # ids; full records: data.cameras.load()
    )
