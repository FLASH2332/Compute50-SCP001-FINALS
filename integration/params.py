"""Action params between the bus and the Guard.

On the bus (cards, plans, exec.command) params have the world's form: `via`, SUMO phase indices,
SUMO vehicle classes, `segment`. The Guard reads `via_route`, green groups `p1`, `p2`..., its own
class names and `segment_id`. Passing one form to the other unchanged lets a rule check nothing,
so the Guard only ever sees `to_guard` output.

What cannot be translated is not guessed: `to_guard` returns params the Guard blocks (rule R14)
and `to_world` raises Refused.
"""

import math

from guard.config import load_guard_config

_KEYS = {
    "SIGNAL_RETIME": {"junction_id", "green_deltas", "duration_s", "green_wave_offset_s", "spillback_warning"},
    "GREEN_CORRIDOR": {"vehicle_id", "junction_ids", "full_junction_ids", "max_hold_s", "cross_street_red_s",
                       "via_route", "priority"},
    "DIVERSION": {"from_segment", "via", "via_route", "share", "classes", "until", "stagger_s"},
    "VMS_TEMPLATE": {"sign_id", "template_id", "slots"},
    "VMS_FREETEXT": {"sign_id", "text", "slots"},
    "SPEED_ADVISORY": {"segments", "speed_kmh"},
    "VSL": {"segments", "limit_kmh", "speed_kmh"},
    "LANE_CLOSURE": {"segment", "segment_id", "lane", "until"},
    "LANE_REVERSAL": {"segment", "segment_id", "lane", "until"},
    "DISPATCH_RECOMMEND": {"service", "location", "note"},
}
# any accepted name -> SUMO vehicle class (see world/net/vtypes.add.xml)
_SUMO_CLASS = {
    "two_wheeler": "motorcycle", "motorcycle": "motorcycle", "auto": "taxi", "taxi": "taxi",
    "car": "passenger", "passenger": "passenger", "bus": "bus", "truck": "truck", "hgv": "truck",
}
_GUARD_CLASS = {
    "motorcycle": "two_wheeler", "two_wheeler": "two_wheeler", "taxi": "auto", "auto": "auto",
    "passenger": "car", "car": "car", "bus": "bus", "truck": "truck", "hgv": "hgv",
}
_EVERY_CLASS = ["two_wheeler", "auto", "car", "bus", "truck"]


class Refused(ValueError):
    """The params cannot be translated; the message says why."""


class Translator:
    def __init__(self, net_info):
        """`net_info` is the world's net.info as a dict: junctions with their SUMO phases."""
        self._phases = {j: v["phases"] for j, v in net_info["junctions"].items()}
        self._min_green = load_guard_config().min_green_s

    @classmethod
    def for_network(cls, loaded):
        """A translator for a `world.net_loader.LoadedNetwork`."""
        return cls(loaded.raw_net_info())

    def greens(self, junction_id):
        """SUMO phase indices of each green group, in the order of the Guard's p1, p2..."""
        groups, open_group = [], False
        for index, phase in enumerate(self._phases[junction_id]):
            state = phase["state"]
            green = "g" in state.lower() and "y" not in state.lower()
            if green and open_group:
                groups[-1].append(index)
            elif green:
                groups.append([index])
            open_group = green
        return groups

    def to_guard(self, kind, params):
        try:
            return self._guard_form(kind, params)
        except Refused as why:
            return {"junction_ids": f"refused: {why}"}  # not a list: the Guard blocks it and says so

    def to_world(self, kind, params, now_sim=None, ttl_s=None):
        """With `now_sim` and `ttl_s`, end times the executor needs are filled in."""
        out = self._checked(kind, params)
        timed = now_sim is not None and ttl_s is not None
        if kind == "DIVERSION":
            out["via"] = self._route(out)
            out.pop("via_route", None)
            out["classes"] = [_SUMO_CLASS[c] for c in self._classes(out)]
            if timed:
                out.setdefault("until", now_sim + ttl_s)
        elif kind in ("LANE_CLOSURE", "LANE_REVERSAL"):
            out["segment"] = self._segment(out)
            out.pop("segment_id", None)
            if timed:
                out.setdefault("until", now_sim + ttl_s)
        elif kind == "SIGNAL_RETIME":
            groups = self._deltas(out)
            greens = self.greens(out["junction_id"]) if groups else []
            out["green_deltas"] = {str(greens[n][0]): delta for n, delta in groups.items()}
            if timed:
                out.setdefault("duration_s", ttl_s)
        return out

    def _guard_form(self, kind, params):
        out = self._checked(kind, params)
        if kind == "DIVERSION":
            out["via_route"] = self._route(out)
            out.pop("via", None)
            out["classes"] = list(dict.fromkeys(_GUARD_CLASS[c] for c in self._classes(out)))
        elif kind in ("LANE_CLOSURE", "LANE_REVERSAL"):
            out["segment_id"] = self._segment(out)
            out.pop("segment", None)
        elif kind == "SIGNAL_RETIME":
            out["green_deltas"] = self._guard_deltas(out)
        return out

    def _guard_deltas(self, params):
        groups = self._deltas(params)
        if not groups:
            return {}
        junction = params["junction_id"]
        greens, phases = self.greens(junction), self._phases[junction]
        out = {}
        for n, delta in groups.items():
            first = phases[greens[n][0]]["duration_s"]
            if delta < 0 and first + delta < min(self._min_green, first):
                # The Guard checks the group's total green, but only its first phase changes:
                # show it that phase alone, so a green cut too short fails R01.
                delta = first + delta - sum(phases[i]["duration_s"] for i in greens[n])
            out[f"p{n + 1}"] = delta
        return out

    def _deltas(self, params):
        """green group number (from 0) -> seconds, from SUMO indices or p1, p2... keys."""
        deltas = params.get("green_deltas")
        if not isinstance(deltas, dict):
            raise Refused("green_deltas must be a table of phase to seconds")
        if not deltas:
            return {}
        junction = params.get("junction_id")
        if not isinstance(junction, str) or junction not in self._phases:
            raise Refused(f"unknown junction {junction!r}")
        greens = self.greens(junction)
        names = {f"p{n + 1}": n for n in range(len(greens))}
        names.update({str(group[0]): n for n, group in enumerate(greens)})
        out = {}
        for key, delta in deltas.items():
            n = names.get(str(key))
            if n is None:
                raise Refused(f"phase {key!r} does not start a green")
            if n in out:
                raise Refused(f"phase {key!r} changes a green twice")
            if isinstance(delta, bool) or not isinstance(delta, (int, float)) or not math.isfinite(delta):
                raise Refused(f"phase {key!r}: {delta!r} is not a number of seconds")
            out[n] = delta
        return out

    @staticmethod
    def _checked(kind, params):
        allowed = _KEYS.get(kind)
        if allowed is None:
            raise Refused(f"unknown action kind {kind!r}")
        unknown = set(params) - allowed
        if unknown:
            raise Refused(f"unknown params {sorted(unknown)}")
        return dict(params)

    @staticmethod
    def _route(params):
        routes = [params[k] for k in ("via", "via_route") if k in params]
        if not routes or not isinstance(routes[0], list) or not routes[0]:
            raise Refused("a diversion needs a list of roads to go by")
        if any(r != routes[0] for r in routes) or not all(isinstance(s, str) for s in routes[0]):
            raise Refused("via and via_route disagree or are not road ids")
        return list(routes[0])

    @staticmethod
    def _classes(params):
        classes = params.get("classes", ["car"])
        if not isinstance(classes, list) or not classes:
            raise Refused("classes must be a list of vehicle classes")
        if "all" in classes:
            return _EVERY_CLASS
        unknown = [c for c in classes if not isinstance(c, str) or c not in _SUMO_CLASS]
        if unknown:
            raise Refused(f"unknown vehicle classes {unknown}")
        return classes

    @staticmethod
    def _segment(params):
        names = {params[k] for k in ("segment", "segment_id") if isinstance(params.get(k), str)}
        if len(names) != 1:
            raise Refused("a lane action needs exactly one segment")
        return names.pop()
