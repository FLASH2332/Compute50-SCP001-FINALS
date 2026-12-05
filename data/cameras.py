"""Camera positions from OpenStreetMap and which road segments each one sees (design 2.1, 2.2).

    uv run python -m data.cameras        # writes data/cameras.json

A pin means someone mapped a camera, not that it works. Ranges and view angle are assumed values
in config/world.yaml (`cameras:`). Offline: reads world/net/raw/tile*.osm.gz, makes no network call.
"""

import gzip
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "world" / "net" / "raw"
OUT = ROOT / "data" / "cameras.json"
CREDIT = "© OpenStreetMap contributors (ODbL)"
M_PER_DEG_LAT = 110540.0
M_PER_DEG_LON_EQ = 111320.0
COMPASS = {"N": 0, "NNE": 22.5, "NE": 45, "ENE": 67.5, "E": 90, "ESE": 112.5, "SE": 135, "SSE": 157.5,
           "S": 180, "SSW": 202.5, "SW": 225, "WSW": 247.5, "W": 270, "WNW": 292.5, "NW": 315, "NNW": 337.5}


def settings():
    return yaml.safe_load((ROOT / "config" / "world.yaml").read_text(encoding="utf-8"))["cameras"]


def _direction(tags):
    """Degrees clockwise from north, or None when the tag is missing or not a single bearing."""
    raw = tags.get("camera:direction") or tags.get("direction")
    if raw is None:
        return None
    raw = raw.strip()
    if raw.upper() in COMPASS:
        return float(COMPASS[raw.upper()])
    try:
        return float(raw) % 360
    except ValueError:
        return None  # a range such as "90-120" or a list: no single direction


def read_osm(raw_dir=RAW_DIR):
    """Every man_made=surveillance node of the tiles, once (tiles overlap), sorted by OSM id."""
    found = {}
    for tile in sorted(Path(raw_dir).glob("tile*.osm.gz")):
        with gzip.open(tile) as handle:
            for _, element in ET.iterparse(handle):
                if element.tag != "node":
                    continue
                tags = {t.get("k"): t.get("v") for t in element if t.tag == "tag"}
                if tags.get("man_made") == "surveillance":
                    osm_id = int(element.get("id"))
                    found[osm_id] = {
                        "id": f"cam-osm-{osm_id}", "osm_id": osm_id,
                        "lon": float(element.get("lon")), "lat": float(element.get("lat")),
                        "direction_deg": _direction(tags), "zone": tags.get("surveillance:zone"),
                        "source": "osm",
                    }
                element.clear()
    return [found[k] for k in sorted(found)]


def placed(cfg=None):
    """Cameras placed by hand in config/world.yaml for the demo."""
    cfg = cfg or settings()
    return [{"id": c["id"], "osm_id": None, "lon": float(c["lon"]), "lat": float(c["lat"]),
             "direction_deg": None if c.get("direction_deg") is None else float(c["direction_deg"]) % 360,
             "zone": c.get("zone"), "source": "placed"} for c in cfg.get("placed", [])]


# geometry (small area: a flat local plane in metres is exact enough)

def to_xy(lon, lat, origin):
    return ((lon - origin[0]) * M_PER_DEG_LON_EQ * math.cos(math.radians(origin[1])),
            (lat - origin[1]) * M_PER_DEG_LAT)


def bearing_deg(dx, dy):
    """Compass bearing of a vector (x east, y north)."""
    return math.degrees(math.atan2(dx, dy)) % 360


def angle_diff(a, b):
    return abs((a - b + 180) % 360 - 180)


def sample_points(shape, step_m):
    """[(lon, lat, travel bearing)] along a polyline every `step_m`, with both ends."""
    if len(shape) == 1:
        return [(shape[0][0], shape[0][1], None)]
    origin = shape[0]
    xy = [to_xy(lon, lat, origin) for lon, lat in shape]
    out = []
    for (x0, y0), (x1, y1), (lon0, lat0), (lon1, lat1) in zip(xy, xy[1:], shape, shape[1:]):
        length = math.hypot(x1 - x0, y1 - y0)
        if length == 0:
            continue
        heading = bearing_deg(x1 - x0, y1 - y0)
        for i in range(max(1, math.ceil(length / step_m))):
            f = i * step_m / length
            out.append((lon0 + (lon1 - lon0) * f, lat0 + (lat1 - lat0) * f, heading))
    out.append((shape[-1][0], shape[-1][1], out[-1][2] if out else None))
    return out


def sees_point(camera, lon, lat, cfg):
    """True when the point is in range and, for a camera with a direction, inside its view."""
    x, y = to_xy(lon, lat, (camera["lon"], camera["lat"]))
    distance = math.hypot(x, y)
    if camera.get("direction_deg") is None:
        return distance <= cfg["range_no_direction_m"]
    if distance > cfg["range_m"]:
        return False
    if distance < 1.0:
        return True
    return angle_diff(bearing_deg(x, y), camera["direction_deg"]) <= cfg["fov_deg"] / 2


def closest_visible(camera, shape, cfg):
    """(distance m, lon, lat, travel bearing) of the visible point nearest the camera, or None."""
    best = None
    for lon, lat, heading in sample_points(shape, cfg["sample_step_m"]):
        if not sees_point(camera, lon, lat, cfg):
            continue
        x, y = to_xy(lon, lat, (camera["lon"], camera["lat"]))
        d = math.hypot(x, y)
        if best is None or d < best[0]:
            best = (d, lon, lat, heading)
    return best


def sees(camera, segments, cfg=None):
    """Ids of the segments (id -> Segment or shape) this camera sees, sorted."""
    cfg = cfg or settings()
    out = []
    for seg_id, segment in segments.items():
        shape = getattr(segment, "shape", segment)
        if closest_visible(camera, shape, cfg):
            out.append(seg_id)
    return sorted(out)


def build(segments=None, raw_dir=RAW_DIR, cfg=None):
    """All cameras with their `sees` lists. `segments` defaults to the corridor network."""
    cfg = cfg or settings()
    if segments is None:
        from world.network import load_network_info
        segments = load_network_info().segments
    cameras = read_osm(raw_dir) + placed(cfg)
    return [{**c, "sees": sees(c, segments, cfg)} for c in cameras]


def write(path=OUT, **kwargs):
    cfg = kwargs.get("cfg") or settings()
    cameras = build(**kwargs)
    document = {
        "credit": CREDIT,
        "note": "A pin means someone mapped a camera, not that it works. Visibility uses assumed ranges.",
        "assumed": {k: cfg[k] for k in ("range_m", "fov_deg", "range_no_direction_m")},
        "cameras": cameras,
    }
    Path(path).write_text(json.dumps(document, indent=1), encoding="utf-8")
    return cameras


def load(path=OUT):
    """The camera records of data/cameras.json; an empty list when it has not been built."""
    path = Path(path)
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))["cameras"]


if __name__ == "__main__":
    cams = write()
    seen = sum(1 for c in cams if c["sees"])
    print(f"{len(cams)} cameras ({sum(c['source'] == 'osm' for c in cams)} OSM), {seen} see a segment -> {OUT}")


def fraction_along(shape, lon, lat):
    """How far along a polyline (0 to 1, by length) the point nearest to (lon, lat) lies."""
    xy = [to_xy(a, b, shape[0]) for a, b in shape]
    px, py = to_xy(lon, lat, shape[0])
    total = best = 0.0
    best_d = None
    for (x0, y0), (x1, y1) in zip(xy, xy[1:]):
        length = math.hypot(x1 - x0, y1 - y0)
        if length:
            t = max(0.0, min(1.0, ((px - x0) * (x1 - x0) + (py - y0) * (y1 - y0)) / length**2))
            d = math.hypot(px - (x0 + t * (x1 - x0)), py - (y0 + t * (y1 - y0)))
            if best_d is None or d < best_d:
                best_d, best = d, total + t * length
        total += length
    return best / total if total else 0.5
