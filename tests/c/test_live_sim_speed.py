"""The live panel reads simulated speeds from road.state as the bus carries it: segments as plain dicts."""

import types

from contracts.fixtures import Foreign
from tests.c.test_live_api import client, reply


def test_sim_speed_when_segments_are_plain_dicts(monkeypatch):
    state = Foreign(type="road.state", source="world", ts_sim=10.0,
                    segments={"a": {"speed_mps": 5.0, "quality": 1.0, "last_update": 10.0, "density": 1.0}})
    bus = types.SimpleNamespace(latest=lambda t: state)
    got = client("k", lambda u, t: reply(30), lambda: 0, monkeypatch, bus=bus).get("/api/live/speeds")
    assert got.status_code == 200
    assert [r["sim_kmh"] for r in got.json()["roads"]] == [18.0, None]


def test_a_reading_without_every_field_shows_no_sim_speed(monkeypatch):
    state = Foreign(type="road.state", source="world", ts_sim=10.0, segments={"a": {"speed_mps": 5.0}})
    bus = types.SimpleNamespace(latest=lambda t: state)
    got = client("k", lambda u, t: reply(30), lambda: 0, monkeypatch, bus=bus).get("/api/live/speeds")
    assert got.status_code == 200 and got.json()["roads"][0]["sim_kmh"] is None
