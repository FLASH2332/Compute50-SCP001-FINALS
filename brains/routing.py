"""B5: RoutingAgent finding up to 3 shortest legal paths with staggered shares <= 0.4."""

from __future__ import annotations

import heapq
import time
from dataclasses import dataclass
from uuid import uuid4

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    InterventionProposal,
    Provenance,
)

_BLOCKING_RESTRICTIONS = {"closure", "roadworks", "waterlogging"}


@dataclass(frozen=True)
class RoadEdge:
    segment_id: str
    from_node: str
    to_node: str


class RoutingAgent:
    """Computes legal diversion routes avoiding closed/restricted segments."""

    def __init__(self, edges: list[RoadEdge], max_share: float = 0.4) -> None:
        self.edges = edges
        self.max_share = max_share
        self._adj: dict[str, list[RoadEdge]] = {}
        for e in edges:
            self._adj.setdefault(e.from_node, []).append(e)

    def _blocked_segments(self, snapshot: Snapshot) -> set[str]:
        return {
            r.segment_id
            for r in snapshot.restrictions
            if r.kind in _BLOCKING_RESTRICTIONS
            and r.from_ts <= snapshot.taken_at_sim <= r.to_ts
        }

    def _edge_travel_time(
        self,
        seg_id: str,
        snapshot: Snapshot,
        forecast_speeds: dict[str, float] | None = None,
    ) -> float:
        seg = snapshot.segments.get(seg_id)
        if seg is None:
            return 1e6
        speed = seg.free_speed_mps
        if forecast_speeds and seg_id in forecast_speeds:
            speed = forecast_speeds[seg_id]
        elif snapshot.road_state and seg_id in snapshot.road_state.segments:
            speed = snapshot.road_state.segments[seg_id].speed_mps
        speed = max(1.0, speed)
        return seg.length_m / speed

    def k_shortest_legal_paths(
        self,
        start_node: str,
        end_node: str,
        snapshot: Snapshot,
        k: int = 3,
        exclude_segments: set[str] | None = None,
        forecast_speeds: dict[str, float] | None = None,
        max_expansions: int = 2000,
    ) -> list[list[str]]:
        blocked = self._blocked_segments(snapshot) | (exclude_segments or set())
        pq: list[tuple[float, str, list[str], set[str]]] = [
            (0.0, start_node, [], {start_node})
        ]
        paths: list[list[str]] = []
        node_visits: dict[str, int] = {}

        while pq and len(paths) < k:
            cost, node, segs, visited = heapq.heappop(pq)
            node_visits[node] = node_visits.get(node, 0) + 1
            if node_visits[node] > k:
                continue
            if node == end_node and segs:
                if segs not in paths:
                    paths.append(segs)
                continue
            for edge in self._adj.get(node, []):
                if edge.segment_id in blocked or edge.to_node in visited:
                    continue
                tt = self._edge_travel_time(edge.segment_id, snapshot, forecast_speeds)
                heapq.heappush(
                    pq,
                    (
                        cost + tt,
                        edge.to_node,
                        segs + [edge.segment_id],
                        visited | {edge.to_node},
                    ),
                )
        return paths

    def propose(
        self,
        incident_id: str,
        from_segment: str,
        start_node: str,
        end_node: str,
        snapshot: Snapshot,
        correlation_id: str,
        fallback_junction_id: str | None = None,
        forecast_speeds: dict[str, float] | None = None,
    ) -> InterventionProposal:
        paths = self.k_shortest_legal_paths(
            start_node=start_node,
            end_node=end_node,
            snapshot=snapshot,
            k=3,
            exclude_segments={from_segment},
            forecast_speeds=forecast_speeds,
        )
        if not paths:
            # No legal alternative -> return signal-only option with reason
            actions: list[Action] = []
            if fallback_junction_id and fallback_junction_id in snapshot.junctions:
                actions.append(
                    Action(
                        action_id=f"act-sigonly-{uuid4().hex[:8]}",
                        kind=ActionKind.SIGNAL_RETIME,
                        incident_id=incident_id,
                        ttl_s=180.0,
                        params={
                            "junction_id": fallback_junction_id,
                            "green_deltas": {},
                            "duration_s": 180.0,
                        },
                    )
                )
            return InterventionProposal(
                source="routing",
                ts_sim=snapshot.taken_at_sim,
                ts_wall=time.time(),
                correlation_id=correlation_id,
                provenance=Provenance.SIM,
                proposal_id=f"prop-{uuid4().hex[:8]}",
                incident_id=incident_id,
                agent="routing",
                actions=actions,
                reason_codes=["NO_LEGAL_ALTERNATIVE"],
                urgency=0.7,
                safe_subset=[a.action_id for a in actions],
            )

        stagger_shares = [min(self.max_share, s) for s in (0.35, 0.25, 0.20)]
        actions = []
        for idx, path in enumerate(paths):
            actions.append(
                Action(
                    action_id=f"act-div-{uuid4().hex[:8]}",
                    kind=ActionKind.DIVERSION,
                    incident_id=incident_id,
                    ttl_s=300.0,
                    params={
                        "from_segment": from_segment,
                        "via_route": path,
                        "share": stagger_shares[idx],
                        "classes": ["car"],
                        "stagger_s": idx * 30.0,
                    },
                )
            )
        return InterventionProposal(
            source="routing",
            ts_sim=snapshot.taken_at_sim,
            ts_wall=time.time(),
            correlation_id=correlation_id,
            provenance=Provenance.SIM,
            proposal_id=f"prop-{uuid4().hex[:8]}",
            incident_id=incident_id,
            agent="routing",
            actions=actions,
            reason_codes=["DIVERSION_STAGGERED"],
            urgency=0.7,
            safe_subset=[],
        )
