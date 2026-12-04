"""Playbook: one episode per measured outcome, looked up by similarity (spec 10.1)."""

import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from coordinator.views import view


class Playbook:
    def __init__(self, path: Path | str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS episodes(id INTEGER PRIMARY KEY AUTOINCREMENT, json TEXT)")
        self._rain = False
        self._net = None
        self._incidents: dict = {}  # incident_id -> latest IncidentView
        self._guarded: dict = {}  # decision_id -> GuardedView
        self._active: dict = defaultdict(set)  # segment_id -> decision_ids with commands applied

    def attach(self, bus) -> None:
        bus.subscribe("*", self._on, "playbook")  # one subscriber keeps message order

    def _on(self, msg) -> None:
        v = view(msg)
        t = msg.type
        if t == "obs.weather":
            self._rain = (v.rain_mm_h or 0) > 0
        elif t == "net.info":
            self._net = v
        elif t == "event.incident":
            self._incidents[v.incident_id] = v
        elif t == "decision.guarded":
            self._guarded[v.decision_id] = v
        elif t == "exec.command":
            seg = self._segment(self._guarded.get(v.decision_id))
            (self._active[seg].add if v.op == "apply" else self._active[seg].discard)(v.decision_id)
        elif t == "outcome.measure":
            self._record(msg, v)

    def _segment(self, g, cid=None):
        inc = self._incidents.get((g.incident_id if g else None) or cid)
        return inc.segment_id if inc else None

    def _road_class(self, seg):
        info = self._net.segments.get(seg) if self._net and seg else None
        return None if info is None or info.lanes is None else ("major" if info.lanes >= 2 else "minor")

    def _record(self, msg, o) -> None:
        g = self._guarded.get(o.decision_id)
        cid = getattr(msg, "correlation_id", None)
        inc = self._incidents.get((g.incident_id if g else None) or cid)
        seg = self._segment(g, cid)
        others = self._active[seg] - {o.decision_id}
        self._active[seg].discard(o.decision_id)
        self.add({
            "incident_id": inc.incident_id if inc else cid, "kind": inc.kind if inc else None, "segment_id": seg,
            "hour": int(msg.ts_sim % 86400 // 3600), "rain": self._rain, "road_class": self._road_class(seg),
            "action_kinds": [a.action.kind for a in g.actions] if g else [],
            "chosen_option_id": g.option_id if g else None, "verdict": o.verdict,
            "confounded": bool(msg.model_dump().get("confounded")) or bool(others), "ts_sim": msg.ts_sim})

    def add(self, episode: dict) -> None:
        self.db.execute("INSERT INTO episodes(json) VALUES (?)", (json.dumps(episode),))
        self.db.commit()

    def episodes(self) -> list[dict]:
        return [json.loads(j) for (j,) in self.db.execute("SELECT json FROM episodes ORDER BY id")]

    def clear(self) -> None:
        self.db.execute("DELETE FROM episodes")
        self.db.commit()

    def similar(self, incident: dict, k: int = 3) -> list[dict]:
        seg = incident.get("segment_id")
        want = (self._rain, self._road_class(seg), int(incident.get("ts_sim", 0) % 86400 // 3600))

        def key(e):
            score = (e["rain"] == want[0]) + (e["road_class"] == want[1]) + (abs(e["hour"] - want[2]) <= 1)
            return (e["kind"] == incident.get("kind"), score, not e["confounded"], e["ts_sim"])

        return sorted(self.episodes(), key=key, reverse=True)[:k]
