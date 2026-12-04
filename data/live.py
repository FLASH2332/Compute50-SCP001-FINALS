"""Live traffic from TomTom Flow Segment Data, beside the simulation.

    uv run python -m data.live                     # one poll
    uv run python -m data.live --compare am_peak   # one poll beside a short sim run

The key comes from TOMTOM_API_KEY, in the environment or in .env.

TomTom's terms forbid caching or storing results, so readings stay in memory: nothing here
writes a file or puts a traffic value on the bus (the bus is logged). There is no fallback: a
failed request gives no value. Demand is not tuned from these readings, and there is no GEH
fit (that needs vehicle counts), so the simulation is not calibrated.
"""

import argparse
import json
import os
import time
from typing import NamedTuple
from urllib.parse import urlencode
from urllib.request import urlopen

from world.messages import RoadState, SystemHealth
from world.network import CONFIG, ROOT, load_network_info
from world.state import level_of_service

SETTINGS = CONFIG["live_data"]
STALE_S = CONFIG["sensors"]["stale_after_s"]
KEY_NAME = "TOMTOM_API_KEY"
URL = "https://api.tomtom.com/traffic/services/4/flowSegmentData/absolute/{zoom}/json?{query}"
STOP_ON = (403, 429)  # bad key or rate limit: asking for the next point cannot help


class Reading(NamedTuple):
    segment_id: str  # ours; TomTom answers for the road nearest to its midpoint
    speed_mps: float
    free_speed_mps: float
    travel_time_s: float  # over TomTom's road piece, not over our segment
    free_travel_time_s: float
    confidence: float
    road_closed: bool
    road_class: str  # FRC0 (motorway) to FRC7, of the road TomTom matched
    congestion_index: float  # 0 free flow, 1 standing or closed
    los: str
    provenance: str = "REAL"


class Poll(NamedTuple):
    status: str  # "ok", "partial", "down", "throttled" or "quota"
    readings: list
    detail: str = ""


class Row(NamedTuple):
    segment_id: str
    live_index: float
    sim_index: float | None  # None: no trustworthy sim value
    difference: float | None  # sim minus live
    live_provenance: str
    sim_provenance: str


def read_key(env_file=ROOT / ".env", environ=os.environ):
    if environ.get(KEY_NAME):
        return environ[KEY_NAME]
    if not env_file.exists():
        return None
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        name, found, value = line.partition("=")
        if found and name.strip() == KEY_NAME:
            return value.strip().strip("\"'") or None
    return None


def http_fetch(url, timeout_s):
    with urlopen(url, timeout=timeout_s) as response:
        return json.load(response)


def midpoint(shape):
    """The (lon, lat) halfway along a polyline."""
    lengths = [((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(shape, shape[1:])]
    left = sum(lengths) / 2
    for (a, b), length in zip(zip(shape, shape[1:]), lengths):
        if length and left <= length:
            share = left / length
            return a[0] + share * (b[0] - a[0]), a[1] + share * (b[1] - a[1])
        left -= length
    return shape[-1]


def _reading(segment_id, reply):
    """Raises KeyError, TypeError, ValueError or ZeroDivisionError on a reply we cannot use."""
    data = reply["flowSegmentData"]
    speed, free = float(data["currentSpeed"]), float(data["freeFlowSpeed"])
    if speed < 0 or free <= 0:
        raise ValueError("speeds out of range")
    closed = bool(data["roadClosure"])
    ratio = 0.0 if closed else min(1.0, speed / free)
    return Reading(
        segment_id=segment_id,
        speed_mps=speed / 3.6,
        free_speed_mps=free / 3.6,
        travel_time_s=float(data["currentTravelTime"]),
        free_travel_time_s=float(data["freeFlowTravelTime"]),
        confidence=float(data["confidence"]),
        road_closed=closed,
        road_class=str(data["frc"]),
        congestion_index=1.0 - ratio,
        los=level_of_service(ratio),
    )


class LiveTraffic:
    """Call `poll` as often as you like: it keeps to its own interval and daily limit.

    The limit is counted per process, so a restart starts it again.
    """

    def __init__(self, publish, key, net, fetch=http_fetch, clock=time.time, settings=SETTINGS):
        self._publish = publish
        self._key = key
        self._fetch = fetch
        self._clock = clock
        self._settings = settings
        self._points = {s: midpoint(net.segments[s].shape) for s in settings["segments"]}
        self._last_poll = None
        self._day, self._used = None, 0

    def poll(self, ts_sim=0.0):
        if not self._key:
            return self._done(ts_sim, [], [f"no {KEY_NAME} in the environment or .env"])
        now = self._clock()
        if self._last_poll is not None and now - self._last_poll < self._settings["min_interval_s"]:
            return Poll("throttled", [], f"one poll every {self._settings['min_interval_s']} s")
        if int(now // 86_400) != self._day:
            self._day, self._used = int(now // 86_400), 0
        if self._used + len(self._points) > self._settings["daily_request_limit"]:
            return Poll("quota", [], f"daily limit of {self._settings['daily_request_limit']} requests")
        self._last_poll = now

        readings, failures = [], []
        for segment, point in self._points.items():
            self._used += 1
            try:
                readings.append(_reading(segment, self._fetch(self._url(point), self._settings["timeout_s"])))
            except (OSError, KeyError, TypeError, ValueError) as error:
                failures.append(f"{segment}: {self._describe(error)}")
                if getattr(error, "code", None) in STOP_ON:
                    break
        return self._done(ts_sim, readings, failures)

    def _url(self, point):
        lon, lat = point
        query = urlencode({"key": self._key, "point": f"{lat:.6f},{lon:.6f}", "unit": "kmph"})
        return URL.format(zoom=self._settings["zoom"], query=query)

    def _describe(self, error):
        """Why a request failed, without the URL: it holds the key."""
        code = getattr(error, "code", None)
        if code is not None:
            return f"HTTP {code}"
        return str(getattr(error, "reason", None) or type(error).__name__).replace(self._key, "***")

    def _done(self, ts_sim, readings, failures):
        status = "ok" if not failures else "partial" if readings else "down"
        detail = "; ".join(failures)
        self._publish(SystemHealth(
            source="world", ts_sim=ts_sim, provenance="REAL", module="live_traffic",
            status="degraded" if status == "partial" else status, detail=detail,
        ))
        return Poll(status, readings, detail)


def _sim_speed(road_states, segment_id):
    """Mean speed of the vehicles seen on a segment, or None if no trustworthy sample has any."""
    total, weight = 0.0, 0.0
    for road_state in road_states:
        state = road_state.segments.get(segment_id)
        if (state and state.speed_mps is not None and state.quality > 0
                and road_state.ts_sim - state.last_update <= STALE_S):
            # an empty road reports its free speed: weighting by density leaves it out
            vehicles = 1.0 if state.density is None else state.density
            total += vehicles * state.speed_mps
            weight += vehicles
    return total / weight if weight else None


def compare(readings, road_states, net):
    """Live congestion beside the sim's, each against its own free-flow speed.

    `road_states` is one road.state or, better, many: a single one mostly shows the signal phase.
    """
    if isinstance(road_states, RoadState):
        road_states = [road_states]
    rows = []
    for reading in readings:
        speed = _sim_speed(road_states, reading.segment_id)
        free = net.segments[reading.segment_id].free_speed_mps
        sim = None if speed is None else 1.0 - min(1.0, speed / free)
        rows.append(Row(
            segment_id=reading.segment_id,
            live_index=reading.congestion_index,
            sim_index=sim,
            difference=None if sim is None else sim - reading.congestion_index,
            live_provenance=reading.provenance,
            sim_provenance=road_states[-1].provenance,
        ))
    return rows


def sim_road_states(profile, seconds=SETTINGS["sim_seconds"], warmup_s=SETTINGS["sim_warmup_s"], seed=1):
    """The road.state messages of one headless run, after the network has filled."""
    from world.bridge import World
    from world.sensors import Sensors

    states = []
    publish = lambda m: states.append(m) if m.type == "road.state" else None
    world = World(publish=publish)
    sensors = Sensors(publish=publish, seed=seed)
    sensors.attach(world)
    try:
        world.start(seed=seed, scenario=profile)
        begin = world.ts_sim
        for _ in range(seconds):
            world.step()
    finally:
        world.close()
    return [s for s in states if s.ts_sim > begin + warmup_s]


def sim_road_state(profile, seconds=600, seed=1):
    """The last road.state of one headless run."""
    return sim_road_states(profile, seconds=seconds, warmup_s=0, seed=seed)[-1]


def _main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--compare", metavar="PROFILE", choices=sorted(CONFIG["demand"]["profiles"]))
    args = parser.parse_args()
    net = load_network_info()
    poll = LiveTraffic(lambda message: None, read_key(), net).poll()
    print(f"TomTom: {poll.status}. {poll.detail}".strip())
    for r in poll.readings:
        print(f"{r.provenance} {r.segment_id:>14} {net.segments[r.segment_id].name:<30} {r.road_class} "
              f"{r.speed_mps * 3.6:5.0f} of {r.free_speed_mps * 3.6:3.0f} km/h  index {r.congestion_index:.2f}  "
              f"LOS {r.los}  confidence {r.confidence:.2f}{'  CLOSED' if r.road_closed else ''}")
    if args.compare and poll.readings:
        print(f"\nRunning {SETTINGS['sim_seconds']} simulated seconds of {args.compare}; this takes a while...",
              flush=True)
        states = sim_road_states(args.compare)
        print("Beside the simulation (average of the run, junction approaches only; not calibrated):")
        for row in compare(poll.readings, states, net):
            sim = "  n/a" if row.sim_index is None else f"{row.sim_index:.2f}"
            print(f"{row.segment_id:>14}  live {row.live_index:.2f} ({row.live_provenance})  "
                  f"sim {sim} ({row.sim_provenance})")
    raise SystemExit(0 if poll.readings else 1)


if __name__ == "__main__":
    _main()
