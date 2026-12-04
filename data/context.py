"""Road context (context.road) and restrictions (context.restriction)."""

import csv
import json
import logging
from pathlib import Path

from world.messages import ContextRestriction, ContextRoad, RoadContext, SystemHealth
from world.network import CONFIG, FEATURES_FILE, load_network_info

log = logging.getLogger("data.context")
DATA = Path(__file__).resolve().parent
SETTINGS = CONFIG["context"]
_EVENT_KINDS = {"road_works": "roadworks", "waterlogging": "waterlogging"}


class Restriction:
    def __init__(self, segment_id, kind, from_s, to_s, source_text, provenance="SYNTHETIC", key=None):
        self.segment_id, self.kind = segment_id, kind
        self.from_s, self.to_s = float(from_s), float(to_s)
        self.source_text, self.provenance, self.key = source_text, provenance, key
        self.active = False


def _rows(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


class Context:
    def __init__(self, publish, injector=None, events_file=DATA / "events.csv",
                 blackspots_file=DATA / "blackspots.csv"):
        self._publish = publish
        info = load_network_info()
        self._segments = self._road_context(info, _rows(blackspots_file))
        self.planned = [Restriction(r["segment_id"], r["kind"], r["from_s"], r["to_s"], r["source"])
                        for r in _rows(events_file)]
        self._now = 0.0
        self._restrictions = []
        self._injector = injector
        if injector:
            injector.on_event(self._on_event)

    def _road_context(self, info, blackspot_rows):
        self.blackspots = {r["segment_id"]: int(r["count"]) for r in blackspot_rows}
        way_tags = json.loads(FEATURES_FILE.read_text(encoding="utf-8"))["way_tags"]
        schools = set(info.schools)
        found = {}
        for segment_id, segment in info.segments.items():
            tags = way_tags.get(segment_id.lstrip("-").split("#")[0], {})
            assumed = list(segment.assumed_fields)
            values = dict(SETTINGS["defaults"])
            if "surface" in tags:
                values["surface"] = tags["surface"]
            else:
                assumed.append("surface")
            if "lit" in tags:
                values["lit"] = tags["lit"] != "no"
            else:
                assumed.append("lit")
            if "hgv" in tags:
                values["hgv_allowed"] = tags["hgv"] != "no"
            else:
                assumed.append("hgv_allowed")
            found[segment_id] = RoadContext(
                width_m=segment.width_m, lanes=segment.lanes, one_way=segment.one_way,
                school_windows=SETTINGS["school_windows"] if segment_id in schools else [],
                blackspot_count=self.blackspots.get(segment_id, 0),
                assumed_fields=assumed, **values,
            )
        return found

    def attach(self, world):
        world.on_start(self._start)
        world.on_step(self._on_step)

    def active_restrictions(self):
        return [r for r in self._restrictions if r.active]

    def advisory(self, message):
        """Consume one obs.advisory."""
        if message.segment_id not in self._segments:
            self._publish(SystemHealth(
                source="world", module="context", status="degraded", ts_sim=self._now,
                detail=f"advisory for unknown segment {message.segment_id!r} dropped",
            ))
            return
        if self._injector:  # closes lanes or caps speed in SUMO for the kinds that do
            try:
                self._injector.advise(message.msg_id, message.kind, message.segment_id, message.from_s, message.to_s)
            except ValueError as why:
                log.warning("advisory %s: %s", message.msg_id, why)
        self._add(Restriction(message.segment_id, message.kind, message.from_s, message.to_s,
                              message.source_text, message.provenance, key=message.msg_id))

    def _start(self, world):
        self._now = world.ts_sim
        self._restrictions = [Restriction(r.segment_id, r.kind, r.from_s, r.to_s, r.source_text)
                              for r in self.planned]
        self._publish(ContextRoad(
            source="world", ts_sim=self._now, segments=self._segments,
            # a derived message takes its weakest input's tag
            provenance="SYNTHETIC" if self.blackspots else "REAL",
        ))
        self._update()

    def _on_step(self, world):
        self._now = world.ts_sim
        self._update()

    def _on_event(self, ts_sim, event):
        self._now = ts_sim
        if event["type"] in _EVENT_KINDS:
            self._add(Restriction(event["segment"], _EVENT_KINDS[event["type"]], ts_sim, 1e9,
                                  f"scenario:{event['id']}", key=event["id"]))
        elif event["type"] == "advisory":
            end = ts_sim + float(event["duration_s"]) if "duration_s" in event else 1e9
            self._add(Restriction(event["segment"], event["kind"], ts_sim, end, event["text"],
                                  key=event["id"]))
        elif event["type"] == "clear":
            for restriction in self._restrictions:
                if restriction.key == event["target"]:
                    restriction.to_s = ts_sim
            self._update()

    def _add(self, restriction):
        self._restrictions.append(restriction)
        self._update()

    def _update(self):
        for r in list(self._restrictions):
            if self._now >= r.to_s:
                self._restrictions.remove(r)
                if r.active:
                    r.active = False
                    self._send(r)
            elif not r.active and self._now >= r.from_s:
                r.active = True
                self._send(r)

    def _send(self, r):
        self._publish(ContextRestriction(
            source="world", ts_sim=self._now, provenance=r.provenance, segment_id=r.segment_id,
            kind=r.kind, from_s=r.from_s, to_s=r.to_s, source_text=r.source_text, active=r.active,
        ))
