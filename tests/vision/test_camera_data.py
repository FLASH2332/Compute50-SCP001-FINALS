"""Camera positions and visibility (design 2.1, 2.2). The segments here are test fixtures."""

import json

from data import cameras as cd

CFG = {"range_m": 120, "fov_deg": 90, "range_no_direction_m": 60, "sample_step_m": 5}
M = 1 / 110540.0  # degrees of latitude per metre


def cam(direction, lon=77.62, lat=12.92):
    return {"id": "c", "lon": lon, "lat": lat, "direction_deg": direction}


def test_osm_tiles_hold_73_cameras_once_each():
    cams = cd.read_osm()
    assert len(cams) == 73
    assert len({c["osm_id"] for c in cams}) == 73
    assert all(c["source"] == "osm" and c["id"] == f"cam-osm-{c['osm_id']}" for c in cams)
    assert sum(c["direction_deg"] is not None for c in cams) >= 40


def test_direction_parsing():
    assert cd._direction({"camera:direction": "90"}) == 90
    assert cd._direction({"direction": "NE"}) == 45
    assert cd._direction({"camera:direction": "90-120"}) is None
    assert cd._direction({}) is None


def test_view_cone_and_range():
    north = cam(0)
    assert cd.sees_point(north, 77.62, 12.92 + 100 * M, CFG)  # 100 m ahead
    assert not cd.sees_point(north, 77.62, 12.92 + 130 * M, CFG)  # beyond 120 m
    assert not cd.sees_point(north, 77.62, 12.92 - 50 * M, CFG)  # behind
    assert cd.sees_point(north, 77.62 + 50 / 108500, 12.92 + 100 * M, CFG)  # about 27 degrees off
    assert not cd.sees_point(north, 77.62 + 100 / 108500, 12.92 + 60 * M, CFG)  # about 59 degrees off


def test_no_direction_sees_only_60_m_all_round():
    around = cam(None)
    assert cd.sees_point(around, 77.62, 12.92 - 50 * M, CFG)
    assert not cd.sees_point(around, 77.62, 12.92 + 70 * M, CFG)


def test_sees_lists_segments_whose_shape_enters_the_view():
    ahead = [(77.62, 12.92 + 50 * M), (77.62, 12.92 + 150 * M)]
    far = [(77.62, 12.92 + 300 * M), (77.62, 12.92 + 400 * M)]
    behind = [(77.62, 12.92 - 50 * M), (77.62, 12.92 - 100 * M)]
    assert cd.sees(cam(0), {"a": ahead, "f": far, "b": behind}, CFG) == ["a"]


def test_fraction_along():
    shape = [(77.62, 12.92), (77.62, 12.92 + 100 * M), (77.62, 12.92 + 200 * M)]
    assert abs(cd.fraction_along(shape, 77.62, 12.92 + 50 * M) - 0.25) < 0.01
    assert cd.fraction_along(shape, 77.62, 12.92 + 500 * M) == 1.0


def test_placed_cameras_come_from_config():
    placed = cd.placed()
    assert len(placed) == 2 and all(c["source"] == "placed" and c["direction_deg"] is not None for c in placed)


def test_built_file_matches_osm_and_credits_it():
    doc = json.loads(cd.OUT.read_text(encoding="utf-8"))
    assert "OpenStreetMap contributors" in doc["credit"]
    assert sum(c["source"] == "osm" for c in doc["cameras"]) == 73
    assert all(c["source"] == "osm" or c["sees"] for c in doc["cameras"])  # the demo cameras watch something
    assert [c["id"] for c in cd.load()] == [c["id"] for c in doc["cameras"]]


def test_network_info_lists_camera_ids():
    from world.network import load_network_info
    info = load_network_info()
    assert info.cameras == [c["id"] for c in cd.load()]
