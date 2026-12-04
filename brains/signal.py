"""B5: Bounded max-pressure SignalAgent (one per junction, local + neighbour summaries only)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from uuid import uuid4

from decision_contracts.messages import (
    Action,
    ActionKind,
    InterventionProposal,
    JunctionInfo,
    JunctionState,
    Provenance,
)


@dataclass(frozen=True)
class NeighbourSummary:
    """Only neighbour exit fullness & spillback warnings; no far-junction access."""

    exit_full: dict[str, bool] = field(default_factory=dict)
    upstream_spillback: bool = False
    link_length_m: float = 0.0
    free_speed_mps: float = 13.9


class SignalAgent:
    """Per-junction bounded max-pressure signal agent."""

    def __init__(
        self,
        junction_info: JunctionInfo,
        max_delta_s: float = 10.0,
        min_pressure_diff: float = 2.0,
    ) -> None:
        self.junction_info = junction_info
        self.max_delta_s = max_delta_s
        self.min_pressure_diff = min_pressure_diff

    def propose(
        self,
        local_state: JunctionState,
        neighbour: NeighbourSummary,
        incident_id: str,
        now_sim: float,
        correlation_id: str,
        phase_to_approach: dict[str, str] | None = None,
        phase_to_exit: dict[str, str] | None = None,
    ) -> InterventionProposal | None:
        """Compute bounded max-pressure green deltas using only local & neighbour summaries."""
        if not self.junction_info.phases:
            return None

        p2a = phase_to_approach or {}
        p2e = phase_to_exit or {}

        pressures: dict[str, float] = {}
        for ph in self.junction_info.phases:
            app_seg = p2a.get(ph.phase_id)
            exit_seg = p2e.get(ph.phase_id)
            if exit_seg and neighbour.exit_full.get(exit_seg, False):
                # Do not give green to an approach whose exit is full
                pressures[ph.phase_id] = -1.0
                continue
            q_in = local_state.approach_queues.get(app_seg or ph.phase_id, 0.0)
            pressures[ph.phase_id] = q_in

        valid = {pid: p for pid, p in pressures.items() if p >= 0.0}
        if not valid:
            return None

        best_phase = max(valid, key=lambda k: valid[k])
        min_q = min(valid.values())
        has_blocked_exit = len(valid) < len(pressures)
        if not has_blocked_exit and (valid[best_phase] - min_q < self.min_pressure_diff):
            return None
        if has_blocked_exit and valid[best_phase] < self.min_pressure_diff:
            return None

        deltas: dict[str, float] = {}
        for ph in self.junction_info.phases:
            if ph.phase_id == best_phase:
                deltas[ph.phase_id] = self.max_delta_s
            elif pressures.get(ph.phase_id, -1.0) < 0.0:
                deltas[ph.phase_id] = -self.max_delta_s
            else:
                deltas[ph.phase_id] = 0.0

        offset_s = (
            round(neighbour.link_length_m / max(1.0, neighbour.free_speed_mps), 1)
            if neighbour.link_length_m > 0
            else 0.0
        )
        emit_spillback_warn = (
            neighbour.upstream_spillback or max(local_state.approach_queues.values(), default=0.0) >= 20.0
        )
        act_id = f"act-sig-{uuid4().hex[:8]}"
        action = Action(
            action_id=act_id,
            kind=ActionKind.SIGNAL_RETIME,
            incident_id=incident_id,
            ttl_s=180.0,
            params={
                "junction_id": self.junction_info.junction_id,
                "green_deltas": deltas,
                "duration_s": 180.0,
                "green_wave_offset_s": offset_s,
                "spillback_warning": emit_spillback_warn,
            },
        )
        return InterventionProposal(
            source="signal",
            ts_sim=now_sim,
            ts_wall=time.time(),
            correlation_id=correlation_id,
            provenance=Provenance.SIM,
            proposal_id=f"prop-{uuid4().hex[:8]}",
            incident_id=incident_id,
            agent=f"signal:{self.junction_info.junction_id}",
            actions=[action],
            reason_codes=["MAX_PRESSURE", "SPILLBACK_GUARD"]
            if neighbour.upstream_spillback
            else ["MAX_PRESSURE"],
            urgency=0.6,
            safe_subset=[act_id],
        )
