import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.playbook import router
from bus.bus import Bus
from bus.replay import replay
from contracts.fixtures import Foreign
from coordinator.playbook import Playbook


def ep(i, kind="crash", **kw):
    return {"incident_id": f"i{i}", "kind": kind, "segment_id": "s", "hour": 8, "rain": False,
            "road_class": "major", "action_kinds": [], "chosen_option_id": "o", "verdict": "improved",
            "confounded": False, "ts_sim": float(i), **kw}


def stored(tmp_path, *eps):
    pb = Playbook(tmp_path / "p.sqlite")
    for e in eps:
        pb.add(e)
    return pb


def test_similar_returns_same_kind_first(tmp_path):
    # the stall matches hour and class, but the crash must still come first
    pb = stored(tmp_path, ep(1, "stall"), ep(2, "crash", hour=20, road_class="minor"))
    got = pb.similar({"kind": "crash", "segment_id": "s", "ts_sim": 8 * 3600}, k=3)
    assert [e["incident_id"] for e in got] == ["i2", "i1"]


def test_confounded_episode_flagged(tmp_path):
    pb = stored(tmp_path, ep(1, confounded=True, ts_sim=9.0), ep(2, ts_sim=0.5))
    got = pb.similar({"kind": "crash", "ts_sim": 8 * 3600}, k=3)
    assert [e["incident_id"] for e in got] == ["i2", "i1"] and got[1]["confounded"] is True


def test_empty_store_returns_empty(tmp_path):
    assert Playbook(tmp_path / "p.sqlite").similar({"kind": "crash"}, k=3) == []


async def test_episode_recorded_from_s02_replay(tmp_path):
    bus, pb = Bus(), Playbook(tmp_path / "p.sqlite")
    pb.attach(bus)
    net = json.load(open("fixtures/net_small.json"))
    bus.publish(Foreign(type="net.info", source="world", ts_sim=0, **net))
    await replay(bus, "fixtures/S02.jsonl", speed=0)
    await bus.drain()
    [e] = pb.episodes()
    assert e["incident_id"] == "inc-S02-1" and e["kind"] == "crash" and e["verdict"] == "improved"
    assert e["chosen_option_id"] and e["action_kinds"] and e["rain"] is False and e["confounded"] is False
    pb.clear()
    assert pb.episodes() == []


def client(tmp_path):
    bus, pb = Bus(), Playbook(tmp_path / "p.sqlite")
    pb.attach(bus)
    app = FastAPI()
    app.include_router(router(pb, bus))
    return TestClient(app), bus, pb


async def test_learning_endpoint_shapes(tmp_path):
    c, bus, pb = client(tmp_path)
    pb.add(ep(1))
    pb.add(ep(2, verdict="worse"))
    bus.publish(Foreign(type="decision.guarded", source="guard", ts_sim=1, decision_id="d1",
                        actions=[{"action": {"action_id": "a", "kind": "VMS"}}]))
    bus.publish(Foreign(type="operator.response", source="api", ts_sim=5, decision_id="d1",
                        action_ids=["a"], response="approve", operator_id="o"))
    await bus.drain()
    b = c.get("/api/learning").json()
    assert b["curve"] == [{"n": 1, "improved_share": 1.0, "provenance": "SIM"},
                          {"n": 2, "improved_share": 0.5, "provenance": "SIM"}]
    assert b["approvals"]["by_kind"]["VMS"] == {"approved": 1, "rejected": 0, "timed_out": 0, "mean_response_s": 4.0}
    assert b["approvals"]["total"] == 1 and b["proposals"] == []


async def test_similar_endpoint_404_unknown(tmp_path):
    c, bus, pb = client(tmp_path)
    assert c.get("/api/playbook/similar/nope").status_code == 404
    pb.add(ep(1))
    bus.publish(Foreign(type="event.incident", source="brains.incident", ts_sim=1, correlation_id="x",
                        incident_id="x", kind="crash", segment_id="s", status="CONFIRMED"))
    await bus.drain()
    assert [e["incident_id"] for e in c.get("/api/playbook/similar/x").json()] == ["i1"]
