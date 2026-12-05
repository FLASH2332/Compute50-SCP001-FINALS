"""Any SUMO network with demand, made ready for the whole system.

    uv run python -m world.net_loader cologne8 [--profiles] [--scenarios]

`load(name)` finds `world/nets/<name>/` (fetching a known one if it is missing) and returns a
`LoadedNetwork`: SUMO arguments, `NetworkInfo`, detectors, and speed profiles from seeded simulated
days. Everything made here goes to `world/nets/<name>/generated/` and can be rebuilt.

A scenario or `World.start` names a loaded network as the profile `net:<name>` (see
`world.network.sumo_args`). What OpenStreetMap or the net file does not say is filled with defaults and
named in each segment's `assumed_fields`: widths (the net's lane widths), and school and hospital
places unless an OSM file is given. All numbers from the runs are SIM.
"""

import gzip
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import sumolib

from world.network import CONFIG, ROOT, NetworkInfo, Segment, _junction, junction_nodes
from world.sumo_env import STATE_ARGS

NETS_DIR = ROOT / "world" / "nets"
SCENARIOS_DIR = ROOT / "world" / "scenarios"
PROFILE_DEFAULTS = {"seeds": (1, 2, 3), "seconds": 900, "warmup_s": 300}  # 3 simulated days, shortened
CAR_TYPE = '<vType id="car" vClass="passenger" length="4.3" width="1.8" minGapLat="0.5"/>'
PLACES = ("school", "hospital")


@dataclass(frozen=True)
class LoadedNetwork:
    name: str
    net_file: Path
    route_files: tuple[Path, ...]
    begin_s: float  # simulated time of day the demand starts
    folder: Path  # holds the files above
    generated: Path
    net_info: NetworkInfo
    scenario_dir: Path
    assumed: tuple[str, ...]  # what is a default, not data

    @property
    def scenario(self):
        """The profile name that starts this network in `World.start` and scenario files."""
        return f"net:{self.name}"

    @property
    def detectors_file(self):
        return self.generated / "detectors.add.xml"

    @property
    def vtypes_file(self):
        return self.generated / "vtypes.add.xml"

    @property
    def profiles_path(self):
        return self.generated / "profiles.csv.gz"

    @property
    def net_info_path(self):
        return self.generated / "net_info.json.gz"

    def sumo_args(self, seed):
        """Command-line arguments (without the binary) for one seeded run, as `world.network.sumo_args`."""
        return [
            "--net-file", str(self.net_file),
            "--route-files", ",".join(map(str, self.route_files)),
            "--begin", str(self.begin_s),
            "--seed", str(seed),
            "--ignore-route-errors",
            "--additional-files", f"{self.vtypes_file},{self.detectors_file}",
            "--device.ssm.probability", "1",
            "--device.ssm.measures", "TTC PET",
            "--device.ssm.thresholds", "3.0 2.0",
            "--device.ssm.file", "NUL",
            *STATE_ARGS,
        ]

    def raw_net_info(self):
        """The `net.info` message body as a dict, the form `integration.params.Translator` takes."""
        return self.net_info.model_dump(mode="json")

    def scenarios(self):
        """Scenario names for `load_scenario` and `--scenario`: `<net>/<event>`."""
        return sorted(f"{self.name}/{p.stem}" for p in self.scenario_dir.glob("*.yaml"))

    def make_sensors(self, publish, **options):
        """`world.sensors.Sensors` on this network's detectors."""
        from world.sensors import Sensors
        return Sensors(publish, net_file=self.net_file, detectors_file=self.detectors_file, **options)

    def ensure_profiles(self, seeds=None, seconds=None, warmup_s=None):
        """Path of the speed profiles, simulating them (3 seeded days) if the file is missing."""
        if not self.profiles_path.exists():
            write_profiles(self, build_profiles(self, seeds, seconds, warmup_s))
        return self.profiles_path


# Loading


@lru_cache(maxsize=None)
def load(name, osm_file=None):
    """The network `world/nets/<name>/` (or an absolute folder), ready to run. Cheap after the first call."""
    folder = Path(name) if Path(name).is_absolute() else NETS_DIR / name
    if not any(folder.glob("*.net.xml*")):
        from world.nets import fetch
        if folder.name not in fetch.SHA256:
            raise FileNotFoundError(f"no network in {folder}")
        fetch.fetch(folder.name)
    return load_files(folder.name, _only(folder, "*.net.xml*"), sorted(folder.glob("*.rou.xml*")),
                      folder=folder, osm_file=osm_file)


def load_files(name, net_file, route_files, folder=None, begin_s=None, osm_file=None):
    """Any SUMO net and route files. `begin_s` defaults to the .sumocfg's begin, else the first departure."""
    net_file, route_files = Path(net_file), tuple(Path(r) for r in route_files)
    folder = Path(folder or net_file.parent)
    generated = folder / "generated"
    generated.mkdir(exist_ok=True)
    begin_s = _begin(folder, route_files) if begin_s is None else begin_s
    net = sumolib.net.readNet(str(net_file), withPrograms=True)
    _write_detectors(net, generated / "detectors.add.xml")
    _write_vtypes(route_files, generated / "vtypes.add.xml")
    info, assumed = _network_info(net, net_file, route_files, osm_file)
    loaded = LoadedNetwork(
        name=name, net_file=net_file, route_files=route_files, begin_s=begin_s, folder=folder,
        generated=generated, net_info=info, scenario_dir=SCENARIOS_DIR / name, assumed=tuple(assumed),
    )
    with gzip.open(loaded.net_info_path, "wt", encoding="utf-8") as handle:
        json.dump(loaded.raw_net_info(), handle, separators=(",", ":"))
    return loaded


def _only(folder, pattern):
    found = sorted(folder.glob(pattern))
    if len(found) != 1:
        raise FileNotFoundError(f"expected one {pattern} in {folder}, found {len(found)}")
    return found[0]


def _open(path):
    return gzip.open(path, "rb") if Path(path).suffix == ".gz" else open(path, "rb")


def _begin(folder, route_files):
    for config in sorted(folder.glob("*.sumocfg")):
        begin = ET.parse(config).getroot().find("time/begin")
        if begin is not None:
            return float(begin.get("value"))
    return min(depart for depart, _, _ in _trips(route_files))


def _trips(route_files):
    """(depart, from edge, to edge) of every trip, or vehicle with a route, in the route files."""
    out = []
    for path in route_files:
        with _open(path) as handle:
            for _, element in ET.iterparse(handle):
                if element.tag == "trip":
                    out.append((float(element.get("depart")), element.get("from"), element.get("to")))
                elif element.tag == "vehicle":
                    route = element.find("route")
                    edges = (route.get("edges") if route is not None else element.get("route", "")).split()
                    if edges:
                        out.append((float(element.get("depart")), edges[0], edges[-1]))
    return sorted(out)


# What the system needs from the network


def _write_vtypes(route_files, path):
    """Silk Board's injector adds vehicles of type `car`; add it unless the demand defines it."""
    defined = set()
    for route in route_files:
        with _open(route) as handle:
            defined |= {e.get("id") for _, e in ET.iterparse(handle) if e.tag == "vType"}
    body = "" if "car" in defined else f"    {CAR_TYPE}\n"
    path.write_text(f"<additional>\n{body}</additional>\n", encoding="utf-8")


def _write_detectors(net, path):
    """An area detector and an entry loop on every lane approaching a signalised junction, as build_network does."""
    approaches = {}
    for tls in net.getTrafficLights():
        nodes = junction_nodes(tls)
        for node in nodes:
            for edge in node.getIncoming():
                if edge.allows("passenger") and edge.getFromNode() not in nodes:
                    approaches[edge.getID()] = edge
    covered = {}  # edge id -> (edge, metres from its downstream end)
    for _, edge in sorted(approaches.items()):
        left = float(CONFIG["sensors"]["detector_length_m"])
        while edge is not None and left > 1 and edge.getID() not in covered:
            covered[edge.getID()] = (edge, min(left, edge.getLength()))
            left -= edge.getLength()
            before = [e for e in edge.getIncoming() if e.allows("passenger")]
            edge = before[0] if len(before) == 1 else None
    lines = []
    for _, (edge, metres) in sorted(covered.items()):
        for lane in edge.getLanes():
            if not lane.allows("passenger"):
                continue
            end = lane.getLength()
            start = max(0.0, end - metres)
            lines.append(f'    <laneAreaDetector id="e2_{lane.getID()}" lane="{lane.getID()}" pos="{start:.2f}" endPos="{end:.2f}" period="60" file="NUL" friendlyPos="true"/>')
            lines.append(f'    <inductionLoop id="e1_{lane.getID()}" lane="{lane.getID()}" pos="{start:.2f}" period="60" file="NUL" friendlyPos="true"/>')
    path.write_text("<additional>\n" + "\n".join(lines) + "\n</additional>\n", encoding="utf-8")


def _crossing_widths(net_file):
    with _open(net_file) as handle:
        root = ET.parse(handle).getroot()
    return {
        edge.get("id"): float(edge.find("lane").get("width", 4.0))
        for edge in root.iter("edge") if edge.get("function") == "crossing"
    }


def _osm_places(net, osm_file):
    """Road segments nearest each school and hospital in an OSM file (.osm or .osm.gz)."""
    with _open(osm_file) as handle:
        root = ET.parse(handle).getroot()
    nodes = {n.get("id"): (float(n.get("lon")), float(n.get("lat"))) for n in root.iter("node")}
    found = {kind: set() for kind in PLACES}
    for element in root:
        tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
        kind = tags.get("amenity")
        if kind not in found or element.tag not in ("node", "way"):
            continue
        refs = [element.get("id")] if element.tag == "node" else [n.get("ref") for n in element.findall("nd")]
        points = [nodes[r] for r in refs if r in nodes]
        if not points:
            continue
        x, y = net.convertLonLat2XY(sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
        near = [(d, e.getID()) for e, d in net.getNeighboringEdges(x, y, CONFIG["feature_search_radius_m"])
                if e.allows("passenger")]
        if near:
            found[kind].add(min(near)[1])
    return {kind: sorted(edges) for kind, edges in found.items()}


def _segment(net, edge, has_projection, assumed):
    lanes = [lane for lane in edge.getLanes() if lane.allows("passenger")]
    reverse = any(e.getToNode() == edge.getFromNode() for e in edge.getToNode().getOutgoing())
    shape = [net.convertXY2LonLat(x, y) for x, y in edge.getShape()] if has_projection else list(edge.getShape())
    return Segment(
        id=edge.getID(),
        name=edge.getName() or "",
        length_m=edge.getLength(),
        free_speed_mps=edge.getSpeed(),
        lanes=len(lanes),
        width_m=round(sum(lane.getWidth() for lane in lanes), 2),  # the net's lane widths, not measured
        one_way=not reverse,
        shape=shape,
        assumed_fields=list(assumed),
    )


def _demo_od(net, route_files):
    """The longest shortest path among the first trips: a pair of edges a diversion demo can use."""
    best = None
    for _, start, goal in _trips(route_files)[:60]:
        if net.hasEdge(start) and net.hasEdge(goal):
            path, cost = net.getShortestPath(net.getEdge(start), net.getEdge(goal), vClass="passenger")
            if path and (best is None or cost > best[0]):
                best = (cost, start, goal)
    if best is None:
        edges = sorted(e.getID() for e in net.getEdges() if e.allows("passenger"))
        return edges[0], edges[-1]
    return best[1], best[2]


def _network_info(net, net_file, route_files, osm_file):
    projected = bool(net.hasGeoProj())
    assumed = ["width_m"]
    if osm_file:
        places = _osm_places(net, osm_file)
    else:
        places = {kind: [] for kind in PLACES}
        assumed += ["school_zone", "hospital"]  # none known: empty, not "none exist"
    if not projected:
        assumed.append("shape")  # metres on the net's own grid, not longitude and latitude
    crossings = _crossing_widths(net_file)
    segments = {e.getID(): _segment(net, e, projected, assumed) for e in net.getEdges() if e.allows("passenger")}
    junctions = {}
    for tls in net.getTrafficLights():
        junctions[tls.getID()] = _junction(net, tls, crossings) if projected else _junction_flat(net, tls, crossings)
    info = NetworkInfo(
        segments=segments, junctions=junctions, schools=places["school"], hospitals=places["hospital"],
        demo_od=_demo_od(net, route_files),
    )
    return info, assumed


def _junction_flat(net, tls, crossings):
    """A junction of a net without a geo projection: lon and lat are 0 (assumed)."""
    class Flat:
        def __getattr__(self, name):
            return getattr(net, name)

        def convertXY2LonLat(self, x, y):
            return 0.0, 0.0
    return _junction(Flat(), tls, crossings)


# Speed profiles from seeded simulated days


def _speeds(loaded, seed, seconds, warmup_s):
    """segment id -> [count, sum, sum of squares] of the speeds one seeded run reported, probes on every vehicle."""
    from world.bridge import World

    found = {}

    def collect(message):
        if message.type != "road.state" or message.ts_sim <= loaded.begin_s + warmup_s:
            return
        for segment, state in message.segments.items():
            if state.speed_mps is not None:
                entry = found.setdefault(segment, [0, 0.0, 0.0])
                entry[0] += 1
                entry[1] += state.speed_mps
                entry[2] += state.speed_mps ** 2

    world = World(publish=lambda message: None)
    loaded.make_sensors(collect, seed=seed, probe_share=1.0).attach(world)
    try:
        world.start(seed=seed, scenario=loaded.scenario)
        for _ in range(warmup_s + seconds):
            world.step()
    finally:
        world.close()
    return found


def build_profiles(loaded, seeds=None, seconds=None, warmup_s=None):
    """(segment id, hour, weekday) -> `data.history.Profile`, from seeded runs of this network's own demand.

    The demand covers one stretch of the day, so other hours borrow it and are marked assumed, as history does.
    """
    from data.history import Profile

    seeds = PROFILE_DEFAULTS["seeds"] if seeds is None else seeds
    seconds = PROFILE_DEFAULTS["seconds"] if seconds is None else seconds
    warmup_s = PROFILE_DEFAULTS["warmup_s"] if warmup_s is None else warmup_s
    total = {}
    for seed in seeds:
        for segment, (count, speeds, squares) in _speeds(loaded, seed, seconds, warmup_s).items():
            entry = total.setdefault(segment, [0, 0.0, 0.0])
            entry[0] += count
            entry[1] += speeds
            entry[2] += squares
    start, end = loaded.begin_s + warmup_s, loaded.begin_s + warmup_s + seconds
    profiles = {}
    for hour in range(24):
        simulated = start < (hour + 1) * 3600 and end > hour * 3600
        for segment, info in loaded.net_info.segments.items():
            count, speeds, squares = total.get(segment, (0, 0.0, 0.0))
            mean = speeds / count if count else info.free_speed_mps
            std = max(0.0, squares / count - mean**2) ** 0.5 if count else 0.0
            profile = Profile(mean, std, count, loaded.name, not simulated)
            for weekday in range(7):
                profiles[segment, hour, weekday] = profile
    return profiles


def write_profiles(loaded, profiles):
    """Same file format as data/profiles.csv.gz."""
    from data.history import write_profiles as write

    write(profiles, loaded.profiles_path)


# Scenario overlays: crash, ambulance, rain on this network's own segment ids


def _edge_use(loaded, net):
    """edge id -> trips whose shortest route uses it; and each trip's route, longest first."""
    use, routes = {}, []
    for _, start, goal in _trips(loaded.route_files):
        if not (net.hasEdge(start) and net.hasEdge(goal)):
            continue
        path, _ = net.getShortestPath(net.getEdge(start), net.getEdge(goal), vClass="passenger")
        if path:
            routes.append([e.getID() for e in path])
            for edge in path:
                use[edge.getID()] = use.get(edge.getID(), 0) + 1
    return use, routes


def pick_events(loaded):
    """Real segment ids for the overlays: the busiest detected, long enough, multi-lane road; the route
    crossing the most signals for the ambulance."""
    net = sumolib.net.readNet(str(loaded.net_file), withPrograms=True)
    use, routes = _edge_use(loaded, net)
    detected = {e.get("lane").rsplit("_", 1)[0] for e in ET.parse(loaded.detectors_file).getroot()}
    segments = loaded.net_info.segments

    def crash_rank(edge):
        s = segments[edge]
        return (s.lanes >= 2, s.length_m >= 80, use[edge], edge)
    crash = max((e for e in use if e in detected and e in segments), key=crash_rank)
    lanes = segments[crash].lanes
    signalised = {e.getID() for tls in net.getTrafficLights() for c in tls.getConnections() for e in [c[0].getEdge()]}
    ambulance = max(
        (r for r in routes if len(r) >= 6 and r[0] in segments and r[-1] in segments),
        key=lambda r: (len({e for e in r if e in signalised}), len(r), r[0]),
    )
    return {"crash": crash, "crash_lanes": 2 if lanes >= 3 else 1, "ambulance": (ambulance[0], ambulance[-1])}


def make_scenarios(loaded):
    """Write crash, ambulance and rain scenario files into `world/scenarios/<name>/`."""
    picked = pick_events(loaded)
    start, goal = picked["ambulance"]
    scenarios = {
        "crash": ("Crash, then cleared.", [
            {"at": 120, "type": "crash", "id": "crash1", "segment": picked["crash"], "position": 0.7,
             "lanes": picked["crash_lanes"]},
            {"at": 600, "type": "clear", "target": "crash1"}]),
        "ambulance": ("Ambulance across the network.", [
            {"at": 120, "type": "ambulance", "id": "amb1", "from": start, "to": goal, "priority": 1}]),
        "rain": ("Heavy rain from 2 minutes in.", [{"at": 120, "type": "rain", "rain_mm_h": 25}]),
    }
    loaded.scenario_dir.mkdir(parents=True, exist_ok=True)
    for name, (what, events) in scenarios.items():
        lines = [f"# {what} `at` is seconds after the start. Segment ids from {loaded.name} (world/net_loader.py).",
                 "seed: 2", f"profile: {loaded.scenario}", "events:"]
        for event in events:
            fields = ", ".join(f"{k}: {json.dumps(v)}" for k, v in event.items())
            lines.append("  - {" + fields + "}")
        (loaded.scenario_dir / f"{name}.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return picked


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name")
    parser.add_argument("--profiles", action="store_true", help="simulate and write the speed profiles")
    parser.add_argument("--scenarios", action="store_true", help="write the crash, ambulance and rain scenarios")
    parser.add_argument("--osm", help="OSM file for school and hospital places")
    args = parser.parse_args()
    network = load(args.name, args.osm)
    print(f"{network.name}: {len(network.net_info.segments)} segments, {len(network.net_info.junctions)} junctions")
    if args.scenarios:
        print(make_scenarios(network))
    if args.profiles:
        print(network.ensure_profiles())
