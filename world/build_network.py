"""Rebuild world/net/ from the OpenStreetMap extract: uv run python -m world.build_network

Map data (c) OpenStreetMap contributors, ODbL.
"""

import gzip
import json
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import sumo
import sumolib

from world.bus_demand import add_buses, bus_trips
from world.network import (
    CONFIG, DETECTORS_FILE, FEATURES_FILE, NET_DIR, NET_FILE, PROFILES, VTYPES_FILE,
    junction_nodes, route_file,
)

HOME = Path(sumo.SUMO_HOME)
OSM_FILES = sorted((NET_DIR / "raw").glob("*.osm.gz"))

VTYPES = {
    "two_wheeler": 'vClass="motorcycle" length="2.0" width="0.8" minGap="1.0" minGapLat="0.3" latAlignment="arbitrary"',
    "auto": 'vClass="taxi" length="2.8" width="1.4" minGap="1.2" minGapLat="0.4" maxSpeed="13.9" latAlignment="arbitrary"',
    "car": 'vClass="passenger" length="4.3" width="1.8" minGapLat="0.5"',
    "bus": 'vClass="bus" length="11.0" width="2.6" accel="1.2" maxSpeed="19.4"',
    "truck": 'vClass="truck" length="9.0" width="2.5" accel="1.0" maxSpeed="19.4"',
}


def netconvert(*args):
    subprocess.run([HOME / "bin" / "netconvert", *map(str, args), "--no-warnings"], check=True)


def strip_comments(path):
    """SUMO's file headers record local paths and timestamps; keep them out of git."""
    with gzip.open(path, "rb") as handle:
        text = re.sub(rb"<!--.*?-->\s*", b"", handle.read(), flags=re.DOTALL)
    path.write_bytes(gzip.compress(text, mtime=0))


def drop_vtypes(path):
    with gzip.open(path, "rb") as handle:
        text = re.sub(rb"\s*<vType [^>]*/>", b"", handle.read())
    path.write_bytes(gzip.compress(text, mtime=0))


def build_net():
    signals = CONFIG["signals"]
    with tempfile.TemporaryDirectory() as folder:
        full = Path(folder) / "full.net.xml"
        netconvert(
            "--osm-files", ",".join(map(str, OSM_FILES)), "-o", full,
            "--keep-edges.in-geo-boundary", ",".join(map(str, CONFIG["area"]["bbox"])),
            "--keep-edges.by-vclass", "passenger", "--keep-edges.components", 1,
            "--lefthand", "--geometry.remove", "--ramps.guess", "--junctions.join",
            "--tls.guess-signals", "--tls.join", "--tls.default-type", "static",
            "--tls.cycle.time", signals["cycle_s"],
            "--tls.yellow.time", signals["yellow_s"],
            "--tls.allred.time", signals["all_red_s"],
            "--sidewalks.guess", "--sidewalks.guess.min-speed", 0,
            "--sidewalks.guess.max-speed", 40, "--crossings.guess",
            "--output.street-names",
        )
        net = sumolib.net.readNet(str(full), withPrograms=True)
        found = {t.getID() for t in net.getTrafficLights()}
        missing = set(CONFIG["junctions"]) - found
        if missing:
            sys.exit(f"junctions in config/world.yaml not found in the import: {missing}")
        unset = sorted(
            node.getID()
            for tls in net.getTrafficLights() if tls.getID() not in CONFIG["junctions"]
            for node in junction_nodes(tls)
        )
        netconvert("-s", full, "-o", NET_FILE, "--tls.unset", ",".join(unset))
    strip_comments(NET_FILE)
    return sumolib.net.readNet(str(NET_FILE))


def osm_features(net):
    """Way tags used by NetworkInfo, and the road segment nearest each school and hospital."""
    nodes, way_tags, places = {}, {}, {}
    for path in OSM_FILES:
        with gzip.open(path) as handle:
            root = ET.parse(handle).getroot()
        for node in root.iter("node"):
            nodes[node.get("id")] = (float(node.get("lon")), float(node.get("lat")))
        for element in root:
            if element.tag not in ("node", "way"):
                continue
            tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
            if element.tag == "way" and "highway" in tags:
                way_tags[element.get("id")] = {k: tags[k] for k in ("width", "lanes", "oneway", "surface", "lit", "hgv") if k in tags}
            if tags.get("amenity") in ("school", "hospital"):
                refs = [element.get("id")] if element.tag == "node" else [n.get("ref") for n in element.findall("nd")]
                points = [nodes[r] for r in refs if r in nodes]
                if points:
                    places[element.get("id")] = (
                        tags["amenity"],
                        sum(p[0] for p in points) / len(points),
                        sum(p[1] for p in points) / len(points),
                    )

    near = {"school": set(), "hospital": set()}
    for kind, lon, lat in places.values():
        edge = nearest_edge(net, lon, lat, CONFIG["feature_search_radius_m"])
        if edge:
            near[kind].add(edge.getID())

    used = {e.getID().lstrip("-").split("#")[0] for e in net.getEdges()}
    return {
        "way_tags": {k: v for k, v in sorted(way_tags.items()) if k in used},
        "schools": sorted(near["school"]),
        "hospitals": sorted(near["hospital"]),
    }


def nearest_edge(net, lon, lat, radius):
    x, y = net.convertLonLat2XY(lon, lat)
    candidates = [(d, e.getID(), e) for e, d in net.getNeighboringEdges(x, y, radius) if e.allows("passenger")]
    return min(candidates)[2] if candidates else None


def demo_od(net):
    """The edge pair nearest the configured points with the shortest route between them."""
    def around(point):
        x, y = net.convertLonLat2XY(*point)
        found = sorted((d, e.getID(), e) for e, d in net.getNeighboringEdges(x, y, 80) if e.allows("passenger"))
        return [e for _, _, e in found[:6]]

    routes = []
    for start in around(CONFIG["demo_od_points"]["origin"]):
        for goal in around(CONFIG["demo_od_points"]["destination"]):
            path, cost = net.getShortestPath(start, goal, vClass="passenger")
            if path:
                routes.append((cost, start.getID(), goal.getID()))
    _, start, goal = min(routes)
    return [start, goal]


def build_detectors():
    """An area detector and an entry loop on every lane approaching a signalised junction.

    The map splits roads into short pieces, so coverage continues upstream, piece by
    piece, until `detector_length_m` is covered or another road joins.
    """
    net = sumolib.net.readNet(str(NET_FILE), withPrograms=True)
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
    DETECTORS_FILE.write_text("<additional>\n" + "\n".join(lines) + "\n</additional>\n", encoding="utf-8")


def mix_for(profile, scheduled):
    """vType probabilities for the random trips: the mix, less the buses that are scheduled instead."""
    demand = CONFIG["demand"]
    mix = dict(demand["mix"])
    random_trips = demand["duration_s"] / demand["profiles"][profile]["period_s"]
    mix["bus"] = max(0.0, (mix["bus"] * (random_trips + scheduled) - scheduled) / random_trips)
    total = sum(mix.values())
    return {name: round(share / total, 4) for name, share in mix.items()}


def build_demand():
    demand = CONFIG["demand"]
    types = "".join(f'    <vType id="{name}" {attrs}/>\n' for name, attrs in VTYPES.items())
    scheduled = {name: bus_trips(PROFILES[name], demand["duration_s"])[0] for name in demand["profiles"]}
    distributions = ""
    for name in demand["profiles"]:
        shares = " ".join(str(mix_for(name, len(scheduled[name]))[t]) for t in VTYPES)
        distributions += f'    <vTypeDistribution id="mix_{name}" vTypes="{" ".join(VTYPES)}" probabilities="{shares}"/>\n'
    VTYPES_FILE.write_text(f"<additional>\n{types}{distributions}</additional>\n", encoding="utf-8")
    for name, profile in demand["profiles"].items():
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(
                [sys.executable, HOME / "tools" / "randomTrips.py",
                 "-n", NET_FILE, "-o", Path(folder) / "trips.xml", "-r", route_file(name),
                 "-b", str(PROFILES[name]), "-e", str(PROFILES[name] + demand["duration_s"]),
                 "-p", str(profile["period_s"]), "--seed", str(demand["seed"]),
                 "--additional-files", VTYPES_FILE, "--trip-attributes", f'type="mix_{name}"',
                 "--fringe-factor", "10", "--min-distance", "500", "--validate"],
                check=True, cwd=folder,
            )
        strip_comments(route_file(name))
        drop_vtypes(route_file(name))  # loaded from VTYPES_FILE instead
        buses = add_buses(route_file(name), PROFILES[name], demand["duration_s"])
        print(f"{name}: {buses[0]} scheduled BMTC buses on {buses[2]} route variants ({buses[1]} patterns not routable)")


def main():
    net = build_net()
    features = osm_features(net)
    features["demo_od"] = demo_od(net)
    FEATURES_FILE.write_text(json.dumps(features, indent=1) + "\n", encoding="utf-8")
    build_detectors()
    build_demand()


if __name__ == "__main__":
    main()
