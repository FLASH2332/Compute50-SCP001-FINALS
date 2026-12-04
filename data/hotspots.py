"""Ranks road segments by incidents, near misses and congested time, from a message log.

    uv run python -m data.hotspots data/recordings/am_peak_seed1.jsonl.gz hotspots.csv

Each row carries the weakest provenance of the messages behind it: simulated history is not
real crash history.
"""

import csv
import gzip
import json
import sys
from typing import NamedTuple

from world.network import CONFIG

SETTINGS = CONFIG["hotspots"]
STATE_EVERY_S = CONFIG["sensors"]["state_every_s"]
STALE_S = CONFIG["sensors"]["stale_after_s"]
WEAKEST_FIRST = ("SYNTHETIC", "SIM", "REAL")


class Hotspot(NamedTuple):
    segment_id: str
    score: float  # 0 to 1: each factor against the worst segment, weighted
    incidents: int
    conflicts: int
    congested_min: float
    top_factor: str  # "incidents", "conflicts" or "congestion"
    provenance: str


def read_log(path):
    """Messages of a JSONL log, gzipped or not."""
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def hotspots(messages):
    incidents, rejected = {}, set()  # (segment, incident id) -> provenance
    conflicts, congested, provenance = {}, {}, {}
    seen = set()

    def note(segment, tag):
        provenance.setdefault(segment, set()).add(tag)

    for m in messages:
        if m["msg_id"] in seen:
            continue
        seen.add(m["msg_id"])
        if m["type"] == "event.incident":
            if m["status"] == "REJECTED":
                rejected.add(m["incident_id"])
            elif m["status"] == "CONFIRMED":
                incidents[m["segment_id"], m["incident_id"]] = m["provenance"]
        elif m["type"] == "safety.conflicts":
            for s in m["segments"]:
                if s["conflict_count"]:
                    conflicts[s["segment_id"]] = conflicts.get(s["segment_id"], 0) + s["conflict_count"]
                    note(s["segment_id"], m["provenance"])
        elif m["type"] == "road.state":
            for segment, state in m["segments"].items():
                fresh = m["ts_sim"] - state.get("last_update", m["ts_sim"]) <= STALE_S
                if fresh and state.get("los") in SETTINGS["congested_los"]:
                    congested[segment] = congested.get(segment, 0) + STATE_EVERY_S / 60
                    note(segment, m["provenance"])

    counted = {}
    for (segment, incident_id), tag in incidents.items():
        if incident_id not in rejected:
            counted[segment] = counted.get(segment, 0) + 1
            note(segment, tag)

    factors = {"incidents": counted, "conflicts": conflicts, "congestion": congested}
    worst = {name: max(values.values(), default=0) for name, values in factors.items()}
    found = []
    for segment in set().union(*factors.values()):
        parts = {
            name: SETTINGS["weights"][name] * values.get(segment, 0) / worst[name] if worst[name] else 0.0
            for name, values in factors.items()
        }
        found.append(Hotspot(
            segment_id=segment,
            score=round(sum(parts.values()), 4),
            incidents=counted.get(segment, 0),
            conflicts=conflicts.get(segment, 0),
            congested_min=round(congested.get(segment, 0), 2),
            top_factor=max(parts, key=parts.get),
            provenance=min(provenance[segment], key=WEAKEST_FIRST.index),
        ))
    return sorted(found, key=lambda h: (-h.score, h.segment_id))


def write_csv(found, path):
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["rank", *Hotspot._fields])
        writer.writerows([rank, *row] for rank, row in enumerate(found, 1))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python -m data.hotspots <log.jsonl[.gz]> <out.csv>")
    result = hotspots(read_log(sys.argv[1]))
    write_csv(result, sys.argv[2])
    print(f"{len(result)} segments -> {sys.argv[2]}")
