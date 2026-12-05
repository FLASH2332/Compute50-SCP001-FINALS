"""Scheduled BMTC buses: stops on our edges and one vehicle per real trip.

Input is data/real/bmtc_corridor.json (data/real/bmtc.py). Used by world/build_network.py.
"""

import gzip
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import sumolib

from world.network import BUSSTOPS_FILE, CONFIG, NET_FILE

CORRIDOR_FILE = Path(__file__).resolve().parent.parent / "data" / "real" / "bmtc_corridor.json"
SETTINGS = CONFIG["demand"]["buses"]


def place_stops(net, stops):
    """GTFS stop id -> (busStop id, lane id, start, end). Stops that land on the same spot share one busStop."""
    length = SETTINGS["stop_length_m"]
    placed, spots = {}, []
    for stop in sorted(stops, key=lambda s: s["id"]):
        x, y = net.convertLonLat2XY(stop["lon"], stop["lat"])
        near = [(d, e) for e, d in net.getNeighboringEdges(x, y, SETTINGS["snap_radius_m"])
                if e.getFunction() == "" and e.allows("bus") and e.getLength() >= 4 * length]
        if not near:
            continue
        edge = min(near, key=lambda item: item[0])[1]
        lane = [l for l in edge.getLanes() if l.allows("bus")][-1]  # left-hand traffic: the kerb is the highest lane
        offset, _ = sumolib.geomhelper.polygonOffsetAndDistanceToPoint((x, y), lane.getShape())
        end = min(max(offset + length / 2, 2 * length), lane.getLength() - length)
        spot = next((s for s in spots if s["lane"] == lane.getID() and abs(s["end"] - end) < length), None)
        if spot is None:
            spot = {"id": f"bs_{stop['id']}", "lane": lane.getID(), "start": end - length, "end": end, "name": stop["name"]}
            spots.append(spot)
        placed[stop["id"]] = spot
    return placed, spots


def write_stops(spots):
    lines = [f'    <busStop id="{s["id"]}" lane="{s["lane"]}" startPos="{s["start"]:.1f}" endPos="{s["end"]:.1f}" '
             f'name={_quote(s["name"])} friendlyPos="true"/>' for s in spots]
    BUSSTOPS_FILE.write_text("<additional>\n" + "\n".join(lines) + "\n</additional>\n", encoding="utf-8")


def _quote(text):
    return '"' + text.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;") + '"'


def bus_trips(profile_start, duration_s):
    """[(depart s, [busStop ids], [edge ids], label)] for the trips inside the window, from the real timetable."""
    net = sumolib.net.readNet(str(NET_FILE), withInternal=False)
    data = json.loads(CORRIDOR_FILE.read_text(encoding="utf-8"))
    placed, spots = place_stops(net, data["stops"])
    write_stops(spots)
    trips, dropped = [], 0
    for pattern in data["patterns"]:
        stops = []
        for stop_id, offset in zip(pattern["stops"], pattern["offsets_s"]):
            spot = placed.get(stop_id)
            if spot and (not stops or stops[-1][0]["id"] != spot["id"]):
                stops.append((spot, offset))
        route = _route(net, [s for s, _ in stops])
        if route is None:
            dropped += 1
            continue
        for number, depart in enumerate(pattern["departures"]):
            at = depart  # the clock time the real trip reaches its first corridor stop
            if profile_start <= at < profile_start + duration_s:
                trips.append((at, [s["id"] for s, _ in stops], route, f"bmtc_{pattern['route'].replace(' ', '_')}_{pattern['direction']}_{at}_{number}"))
    return sorted(trips, key=lambda t: t[0]), dropped


def _route(net, spots):
    """Edge ids that visit the spots in order, or None when the stops cannot be joined."""
    if len(spots) < 2:
        return None
    lanes = {l.getID(): l for e in net.getEdges() for l in e.getLanes()}
    edges = [lanes[s["lane"]].getEdge() for s in spots]
    route = [edges[0]]
    for before, after, spot_before, spot_after in zip(edges, edges[1:], spots, spots[1:]):
        if before == after:
            if spot_after["end"] <= spot_before["end"]:
                return None
            continue
        path, _ = net.getShortestPath(before, after, vClass="bus")
        if not path:
            return None
        route += path[1:]
    return [e.getID() for e in route]


def add_buses(route_file, profile_start, duration_s):
    """Insert the scheduled buses into a generated gzip route file, sorted by departure. Returns (buses, patterns dropped, route variants used)."""
    trips, dropped = bus_trips(profile_start, duration_s)
    with gzip.open(route_file, "rb") as handle:
        tree = ET.ElementTree(ET.fromstring(handle.read()))
    root = tree.getroot()
    dwell = str(SETTINGS["dwell_s"])
    for depart, stops, edges, label in trips:
        vehicle = ET.SubElement(root, "vehicle", id=label, type="bus", depart=str(depart), departLane="best")
        ET.SubElement(vehicle, "route", edges=" ".join(edges))
        for stop in stops:
            ET.SubElement(vehicle, "stop", busStop=stop, duration=dwell)
    vehicles = sorted(root.findall("vehicle"), key=lambda v: float(v.get("depart")))
    for v in vehicles:
        root.remove(v)
    root.extend(vehicles)
    ET.indent(tree)
    route_file.write_bytes(gzip.compress(ET.tostring(root, encoding="utf-8") + b"\n", mtime=0))
    return len(trips), dropped, len(set(t[3].rsplit("_", 2)[0] for t in trips))
