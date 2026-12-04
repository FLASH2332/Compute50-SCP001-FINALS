"""Trace store: every message with a correlation_id goes to SQLite; traces are assembled on read."""

import json
import sqlite3
import time
from pathlib import Path

from api.snapshot import timeline_item
from coordinator.views import view

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
  msg_id TEXT PRIMARY KEY, correlation_id TEXT, type TEXT, source TEXT,
  ts_sim REAL, ts_wall REAL, recv_wall REAL, json TEXT);
CREATE INDEX IF NOT EXISTS messages_cid ON messages(correlation_id, ts_sim);
CREATE TABLE IF NOT EXISTS forecasts(segment_id TEXT PRIMARY KEY, json TEXT);
"""


class TraceStore:
    def __init__(self, path: Path | str, clock=time.time):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;" + _SCHEMA)
        self._clock = clock

    def attach(self, bus) -> None:
        bus.subscribe("*", self.add, "trace")

    def clear(self) -> None:
        self.db.executescript("DELETE FROM messages; DELETE FROM forecasts;")

    def add(self, msg) -> None:
        d = msg.model_dump(mode="json")
        text = json.dumps(d)
        if d["type"] == "predict.forecast" and d.get("segment_id"):
            self.db.execute("INSERT OR REPLACE INTO forecasts VALUES (?,?)", (d["segment_id"], text))
        if d.get("correlation_id"):
            self.db.execute(
                "INSERT OR IGNORE INTO messages VALUES (?,?,?,?,?,?,?,?)",
                (d["msg_id"], d["correlation_id"], d["type"], d["source"], d["ts_sim"], d["ts_wall"],
                 self._clock(), text))
        self.db.commit()

    def _rows(self, cid):
        return self.db.execute(
            "SELECT json, recv_wall FROM messages WHERE correlation_id=? ORDER BY ts_sim, rowid", (cid,)).fetchall()

    def get(self, cid: str) -> dict | None:
        rows = self._rows(cid)
        if not rows:
            return None
        msgs = [json.loads(j) for j, _ in rows]
        recv = {m["msg_id"]: r for m, (_, r) in zip(msgs, rows)}
        of = lambda t: [m for m in msgs if m["type"] == t]  # noqa: E731
        last = lambda t: (of(t) or [None])[-1]  # noqa: E731

        incidents = of("event.incident")
        incident = incidents[-1] if incidents else None
        evidence = {}
        for inc in incidents:
            for ev in inc.get("evidence", []):
                evidence[(ev.get("source_type"), ev.get("ref"))] = ev
        forecast = None
        if incident and incident.get("segment_id"):
            row = self.db.execute("SELECT json FROM forecasts WHERE segment_id=?", (incident["segment_id"],)).fetchone()
            forecast = json.loads(row[0]) if row else None

        plan, choice, guarded = last("intervention.plan"), last("decision.choice"), last("decision.guarded")
        evals = {}
        for m in of("eval.result"):
            if plan and m["plan_id"] == plan["plan_id"]:
                evals[m["option_id"]] = view(m).model_dump(exclude={"plan_id", "option_id"})
        scores = view(choice).scores if choice else {}
        options = []
        for o in (plan or {}).get("options", []):
            sc = scores.get(o["option_id"])
            options.append({
                "option_id": o["option_id"], "label": o["label"], "origin": o["origin"], "actions": o["actions"],
                "eval": evals.get(o["option_id"]),
                "score": {"total": sc.total, "breakdown": sc.breakdown} if sc else None,
                "blocked_by": sc.blocked_by if sc else [],
            })

        g = view(guarded) if guarded else None
        responses = []
        for m in of("operator.response"):
            base = recv.get(guarded["msg_id"]) if guarded else None
            responses.append({**m, "response_time_s": None if base is None else round(recv[m["msg_id"]] - base, 3)})

        return {
            "correlation_id": cid,
            "incident": incident,
            "trigger": incidents[0] if incidents else None,
            "evidence": list(evidence.values()),
            "reports": of("obs.parsed_report"),
            "forecast": forecast,
            "plan": plan,
            "options": options,
            "conflicts_resolved": (plan or {}).get("conflicts_resolved", []),
            "choice": choice,
            "guarded": None if g is None else {
                "decision_id": g.decision_id, "plan_id": g.plan_id, "option_id": g.option_id,
                "confidence": g.confidence, "timeout_s": g.timeout_s, "fallback_action_ids": g.fallback_action_ids,
                "actions": [a.model_dump() for a in g.actions]},
            "responses": responses,
            "commands": of("exec.command"),
            "results": of("exec.result"),
            "outcome": last("outcome.measure"),
            "overrides": [r for r in responses if r["response"] in ("reject", "revert")],
            "timeline": [timeline_item(m) for m in msgs],
        }

    def list(self) -> list[dict]:
        out = []
        for cid, first, last in self.db.execute(
                "SELECT correlation_id, MIN(ts_sim), MAX(ts_sim) FROM messages GROUP BY correlation_id"):
            row = self.db.execute(
                "SELECT json FROM messages WHERE correlation_id=? AND type='event.incident' "
                "ORDER BY ts_sim DESC, rowid DESC LIMIT 1", (cid,)).fetchone()
            inc = json.loads(row[0]) if row else {}
            out.append({"correlation_id": cid, "incident_kind": inc.get("kind"), "segment_id": inc.get("segment_id"),
                        "status": inc.get("status"), "opened_ts_sim": first, "last_ts_sim": last})
        return out
