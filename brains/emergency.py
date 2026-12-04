"""B5: EmergencyAgent for fastest safe ambulance corridor & conflict detection."""

from __future__ import annotations

import time
from uuid import uuid4

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    InterventionProposal,
    ObsEmergency,
    Provenance,
)
from brains.routing import RoadEdge, RoutingAgent

_HAZARD_RESTRICTIONS = {"closure", "roadworks", "waterlogging", "pothole"}


class EmergencyAgent:
    """Builds safe green corridors avoiding waterlogged/potholed roads."""

    def __init__(
        self,
        edges: list[RoadEdge],
        segment_to_junction: dict[str, str] | None = None,
    ) -> None:
        self.routing = RoutingAgent(edges)
        self.segment_to_junction = segment_to_junction or {}

    def _unsafe_segments(self, snapshot: Snapshot) -> set[str]:
        return {
            r.segment_id
            for r in snapshot.restrictions
            if r.kind in _HAZARD_RESTRICTIONS
            and r.from_ts <= snapshot.taken_at_sim <= r.to_ts
        }

    def propose(
        self,
        emergency: ObsEmergency,
        start_node: str,
        end_node: str,
        incident_id: str,
        snapshot: Snapshot,
        correlation_id: str,
    ) -> InterventionProposal | None:
        unsafe = self._unsafe_segments(snapshot)
        paths = self.routing.k_shortest_legal_paths(
            start_node=start_node,
            end_node=end_node,
            snapshot=snapshot,
            k=1,
            exclude_segments=unsafe,
        )
        if not paths:
            return None

        route_segs = paths[0]
        junction_ids: list[str] = []
        for s in route_segs:
            jid = self.segment_to_junction.get(s)
            if jid and jid not in junction_ids:
                junction_ids.append(jid)

        if not junction_ids:
            junction_ids = list(snapshot.junctions.keys())[:2]

        next_two = junction_ids[:2]
        act_id = f"act-cor-{uuid4().hex[:8]}"
        action = Action(
            action_id=act_id,
            kind=ActionKind.GREEN_CORRIDOR,
            incident_id=incident_id,
            ttl_s=180.0,
            params={
                "vehicle_id": emergency.vehicle_id,
                "junction_ids": next_two,
                "full_junction_ids": junction_ids,
                "via_route": route_segs,
                "max_hold_s": 25.0,
                "priority": emergency.priority,
            },
        )
        return InterventionProposal(
            source="emergency",
            ts_sim=snapshot.taken_at_sim,
            ts_wall=time.time(),
            correlation_id=correlation_id,
            provenance=Provenance.SIM,
            proposal_id=f"prop-{uuid4().hex[:8]}",
            incident_id=incident_id,
            agent="emergency",
            actions=[action],
            reason_codes=["EMERGENCY_CORRIDOR"],
            urgency=0.95,
            safe_subset=[act_id],
        )

    @staticmethod
    def detect_conflicts(
        proposals: list[InterventionProposal],
    ) -> list[dict[str, object]]:
        """Flag shared junctions across multiple ambulance corridor proposals."""
        junction_owners: dict[str, list[str]] = {}
        for prop in proposals:
            for act in prop.actions:
                if act.kind != ActionKind.GREEN_CORRIDOR:
                    continue
                vid = str(act.params.get("vehicle_id", prop.proposal_id))
                jids = act.params.get("full_junction_ids") or act.params.get("junction_ids", [])
                for jid in jids:
                    junction_owners.setdefault(str(jid), []).append(vid)

        conflicts: list[dict[str, object]] = []
        for jid, vids in junction_owners.items():
            unique = list(dict.fromkeys(vids))
            if len(unique) > 1:
                conflicts.append({"junction_id": jid, "vehicles": unique})
        return conflicts
