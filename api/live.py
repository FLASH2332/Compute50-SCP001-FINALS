"""Live reality panel: TomTom speed beside the simulation's, for the corridor roads data/live.py polls.

Readings live in this process only: they are never published on the bus (it is logged) and never
written to disk (TomTom's terms forbid storing them). No key or no network gives `available: false`
and no values. At most one poll per `live_data.min_interval_s` (15 min), whatever the browser asks.
"""

import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import APIRouter

from data import live as live_data

CREDIT = "© TomTom"
UNAVAILABLE = "live data unavailable"
CAVEATS = [
    "TomTom covers a longer road piece than our 100 m detectors.",
    "Some simulated roads use a 100 km/h import default for free speed.",
    "Live values are now; the simulation shows its own profile's time of day.",
    "The simulation is not calibrated to these readings.",
]


_NO_DATA = {"speed_mps": None, "quality": 0.0, "last_update": float("-inf"), "density": None}


def as_models(road_state):
    """road.state as `_sim_speed` reads it: attributes, not dicts.

    The live world publishes A's RoadState models; fixture replay (run.py --world=fake) publishes plain
    dicts, which made every /api/live/speeds call fail once TomTom returned readings."""
    segments = {k: SimpleNamespace(**{**_NO_DATA, **v}) if isinstance(v, dict) else v
                for k, v in road_state.segments.items()}
    return SimpleNamespace(segments=segments, ts_sim=road_state.ts_sim)


def router(controls, cfg, fetch=live_data.http_fetch, clock=time.time, key=None, net=None) -> APIRouter:
    r = APIRouter(prefix="/api/live")
    lock = threading.Lock()
    state = {"traffic": None, "net": None, "readings": [], "polled_at": None}

    def traffic():
        if state["traffic"] is None:
            k = key or live_data.read_key()
            if not k:
                return None
            state["net"] = net or live_data.load_network_info()
            state["traffic"] = live_data.LiveTraffic(lambda message: None, k, state["net"], fetch=fetch, clock=clock)
        return state["traffic"]

    def sim_kmh(segment_id):
        bus = getattr(controls, "bus", None)
        latest = bus.latest("road.state") if bus is not None else None
        speed = live_data._sim_speed([as_models(latest)], segment_id) if latest is not None else None
        return None if speed is None else round(speed * 3.6, 1)

    def refresh():
        t = traffic()
        if t is None:
            state.update(readings=[], polled_at=None)
            return
        poll = t.poll()
        if poll.status == "throttled":
            return  # keep what we have
        if poll.readings:
            state.update(readings=poll.readings, polled_at=clock())
        else:
            state.update(readings=[], polled_at=None)

    @r.get("/speeds")
    def speeds():
        with lock:
            refresh()
            if not state["readings"]:
                return {"available": False, "reason": UNAVAILABLE, "credit": CREDIT,
                        "polled_at": None, "caveats": CAVEATS, "roads": []}
            segs = state["net"].segments
            roads = [{
                "segment_id": x.segment_id, "name": segs[x.segment_id].name or x.segment_id,
                "real_kmh": round(x.speed_mps * 3.6, 1), "sim_kmh": sim_kmh(x.segment_id),
                "real_tag": "REAL", "sim_tag": "SIM",
            } for x in state["readings"]]
            return {"available": True, "reason": None, "credit": CREDIT,
                    "polled_at": datetime.fromtimestamp(state["polled_at"], timezone.utc).isoformat(),
                    "caveats": CAVEATS, "roads": roads}

    return r
