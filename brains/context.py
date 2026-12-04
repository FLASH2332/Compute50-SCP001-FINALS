"""B5: World context & Snapshot assembler consuming bus messages with dedup and health reporting."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from uuid import uuid4

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ContextRestriction,
    ContextRoad,
    Envelope,
    EventIncident,
    ExecCommand,
    ExecResult,
    IncidentStatus,
    NetInfo,
    ObsWeather,
    Provenance,
    RoadState,
    SystemHealth,
    SystemMode,
)


class WorldContext:
    """Maintains a consistent Snapshot from typed bus messages."""

    def __init__(self) -> None:
        self._seen_msg_ids: set[str] = set()
        self._snapshot = Snapshot(taken_at_sim=0.0, taken_at_wall=0.0)
        self._active_expiry: dict[str, float] = {}
        self._pending_actions: dict[str, Action] = {}
        self.health_events: list[SystemHealth] = []

    def snapshot(self, now_sim: float | None = None, now_wall: float | None = None) -> Snapshot:
        if now_sim is not None:
            self._snapshot.taken_at_sim = now_sim
            self._update_time_of_day()
            # Expire TTL-lapsed active actions
            expired = {
                aid for aid, exp in self._active_expiry.items() if now_sim >= exp
            }
            if expired:
                self._snapshot.active_actions = [
                    a for a in self._snapshot.active_actions if a.action_id not in expired
                ]
                for aid in expired:
                    self._active_expiry.pop(aid, None)
        if now_wall is not None:
            self._snapshot.taken_at_wall = now_wall
        return self._snapshot

    def ingest(self, msg: Envelope) -> bool:
        """Consume a bus message; return False if deduplicated or dropped."""
        if msg.msg_id in self._seen_msg_ids:
            return False
        self._seen_msg_ids.add(msg.msg_id)

        self._snapshot.taken_at_sim = max(self._snapshot.taken_at_sim, msg.ts_sim)
        self._snapshot.taken_at_wall = max(self._snapshot.taken_at_wall, msg.ts_wall)
        self._update_time_of_day()

        if isinstance(msg, NetInfo):
            self._snapshot.segments = {s.segment_id: s for s in msg.segments}
            self._snapshot.junctions = {j.junction_id: j for j in msg.junctions}
            self._snapshot.vms_signs = set(msg.vms_signs)
        elif isinstance(msg, RoadState):
            # Drop unknown segments and report degraded health
            known_segs = {}
            for sid, st in msg.segments.items():
                if self._snapshot.segments and sid not in self._snapshot.segments:
                    self._report_degraded(f"Unknown segment_id in road.state: {sid}", msg.ts_sim)
                else:
                    known_segs[sid] = st
            self._snapshot.road_state = msg.model_copy(update={"segments": known_segs})
        elif isinstance(msg, ObsWeather):
            self._snapshot.weather = msg
        elif isinstance(msg, ContextRoad):
            if self._snapshot.segments and msg.segment_id not in self._snapshot.segments:
                self._report_degraded(f"Unknown segment_id in context.road: {msg.segment_id}", msg.ts_sim)
                return False
            self._snapshot.context_road[msg.segment_id] = msg
            if msg.segment_id in self._snapshot.segments:
                seg = self._snapshot.segments[msg.segment_id]
                self._snapshot.segments[msg.segment_id] = seg.model_copy(
                    update={
                        "width_m": msg.width_m,
                        "lanes": msg.lanes,
                        "surface": msg.surface,
                        "lit": msg.lit,
                        "one_way": msg.one_way,
                        "hgv_allowed": msg.hgv_allowed,
                        "blackspot_count": msg.blackspot_count,
                        "is_school_zone": seg.is_school_zone or bool(msg.school_windows),
                        "assumed_fields": list(msg.assumed_fields),
                    }
                )
        elif isinstance(msg, ContextRestriction):
            if self._snapshot.segments and msg.segment_id not in self._snapshot.segments:
                self._report_degraded(f"Unknown segment_id in context.restriction: {msg.segment_id}", msg.ts_sim)
                return False
            # Replace/update matching restriction (handles active=False end messages from A5)
            self._snapshot.restrictions = [
                r
                for r in self._snapshot.restrictions
                if not (
                    r.segment_id == msg.segment_id
                    and r.kind == msg.kind
                    and r.source_name == msg.source_name
                )
            ]
            if msg.to_ts > msg.ts_sim:
                self._snapshot.restrictions.append(msg)
        elif isinstance(msg, EventIncident):
            if self._snapshot.segments and msg.segment_id not in self._snapshot.segments:
                self._report_degraded(f"Unknown segment_id in event.incident: {msg.segment_id}", msg.ts_sim)
                return False
            # Keep CLEARED/REJECTED incidents (with their final status) so the Guard can
            # refuse approvals and timeout fallbacks for an incident that is already over.
            self._snapshot.incidents[msg.incident_id] = msg
        elif isinstance(msg, SystemMode):
            self._snapshot.manual_mode = msg.mode == "manual"
        elif isinstance(msg, ExecCommand):
            self._pending_actions[msg.action.action_id] = msg.action
        elif isinstance(msg, ExecResult):
            if msg.status == "applied":
                act = self._pending_actions.pop(msg.action_id, None)
                if act is not None:
                    self._snapshot.active_actions.append(act)
                    self._active_expiry[act.action_id] = msg.ts_sim + act.ttl_s
            elif msg.status in ("reverted", "expired"):
                self._snapshot.active_actions = [
                    a for a in self._snapshot.active_actions if a.action_id != msg.action_id
                ]
                self._active_expiry.pop(msg.action_id, None)
        return True

    def active_incidents(self) -> dict[str, EventIncident]:
        """Incidents that are still SUSPECTED or CONFIRMED."""
        return {
            iid: inc
            for iid, inc in self._snapshot.incidents.items()
            if inc.status not in (IncidentStatus.CLEARED, IncidentStatus.REJECTED)
        }

    def _update_time_of_day(self) -> None:
        """HH:MM from sim time (SUMO time = seconds since midnight), refreshed on every tick."""
        if self._snapshot.taken_at_sim <= 0:
            return
        secs = int(self._snapshot.taken_at_sim) % 86400
        dt = datetime.fromtimestamp(secs, tz=timezone.utc)
        self._snapshot.sim_time_of_day_hhmm = dt.strftime("%H:%M")

    def _report_degraded(self, detail: str, ts_sim: float) -> None:
        self.health_events.append(
            SystemHealth(
                msg_id=str(uuid4()),
                source="context",
                ts_sim=ts_sim,
                ts_wall=time.time(),
                correlation_id="health",
                provenance=Provenance.SIM,
                module="context",
                status="degraded",
                detail=detail,
            )
        )
