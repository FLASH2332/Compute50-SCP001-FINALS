"""B2: Incident detector with lifecycle SUSPECTED -> CONFIRMED -> CLEARED / REJECTED."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from uuid import uuid4

from decision_contracts.messages import (
    EventIncident,
    IncidentKind,
    IncidentStatus,
    Provenance,
    SegmentState,
)
from brains.config import PolicyConfig, load_policy_config
from brains.fusion import EvidenceFusion, EvidenceItem
from brains.profiles import SpeedProfileStore
from brains.recovery import estimate_recovery


CAMERA_CRASH_MIN = 0.8  # a camera crash report at least this strong starts an incident on its own


def camera_alert(extra_evidence, now_sim, stale_after_s) -> bool:
    """True when a fresh camera item of strength >= CAMERA_CRASH_MIN is among the evidence (option a, 2.5)."""
    return any(
        e.source_type == "camera"
        and not e.contradicts
        and e.strength >= CAMERA_CRASH_MIN
        and (now_sim - e.ts_sim) <= stale_after_s
        for e in extra_evidence or []
    )


def classify_incident_kind(
    seg: SegmentState,
    free_speed_mps: float,
    restriction_kinds: set[str] | None = None,
    stopped_vehicles: int = 0,
    ttc_conflicts: int = 0,
) -> IncidentKind:
    """Classify incident kind from sensor, restriction, and camera signals (B2)."""
    rkinds = restriction_kinds or set()
    if "closure" in rkinds:
        return IncidentKind.CLOSURE
    if "waterlogging" in rkinds:
        return IncidentKind.FLOOD
    if "pothole" in rkinds or "roadworks" in rkinds:
        return IncidentKind.HAZARD
    if stopped_vehicles == 1 and seg.occupancy < 0.7 and ttc_conflicts == 0:
        return IncidentKind.BREAKDOWN
    if seg.speed_mps < 0.25 * max(1.0, free_speed_mps) and (
        seg.occupancy >= 0.65 or ttc_conflicts > 0 or stopped_vehicles >= 2
    ):
        return IncidentKind.CRASH
    if seg.occupancy >= 0.35 and seg.speed_mps >= 0.2 * max(1.0, free_speed_mps):
        return IncidentKind.BREAKDOWN if stopped_vehicles == 1 else IncidentKind.CONGESTION
    return IncidentKind.CRASH


@dataclass
class _SegmentTracker:
    recent_speeds: list[float] = field(default_factory=list)
    recent_occupancies: list[float] = field(default_factory=list)
    anomaly_streak: int = 0
    normal_since_sim: float | None = None


class IncidentDetector:
    """Detects and tracks incidents across segments."""

    def __init__(
        self,
        profiles: SpeedProfileStore | None = None,
        fusion: EvidenceFusion | None = None,
        config: PolicyConfig | None = None,
        upstream_map: dict[str, list[str]] | None = None,
    ) -> None:
        self.cfg = config or load_policy_config()
        self.profiles = profiles or SpeedProfileStore()
        self.fusion = fusion or EvidenceFusion(self.cfg)
        # downstream_seg -> list of upstream_segs (for spillback merging)
        self.upstream_map = upstream_map or {}
        self._trackers: dict[str, _SegmentTracker] = {}
        self._active_by_segment: dict[str, EventIncident] = {}
        self._dismissed_labels: list[dict[str, object]] = []

    def _is_anomalous_sample(
        self,
        seg: SegmentState,
        free_speed_mps: float,
        hour: int,
        tracker: _SegmentTracker,
    ) -> bool:
        if seg.quality <= 0.0:
            return False

        z = self.profiles.z_score(seg.segment_id, hour, seg.speed_mps)
        below_free_ratio = seg.speed_mps < (self.cfg.no_profile_speed_ratio * free_speed_mps)
        if z is None:
            speed_bad = below_free_ratio
        else:
            prof = self.profiles.get(seg.segment_id, hour)
            speed_bad = z <= self.cfg.z_score_threshold
            if prof is not None and prof.assumed:
                # Borrowed from another hour (not simulated for this hour): do not trust it
                # alone; the plain slow-speed rule must agree too.
                speed_bad = speed_bad and below_free_ratio

        if not speed_bad:
            return False

        # Rising occupancy over recent samples (prevents static/red-light oscillation triggers)
        occ = tracker.recent_occupancies
        if len(occ) >= 2:
            rising = occ[-1] > occ[-2] or occ[-1] >= 0.75
        else:
            rising = occ[-1] >= 0.35
        return rising

    def _find_spillback_parent(self, segment_id: str) -> EventIncident | None:
        for downstream_id, upstreams in self.upstream_map.items():
            if segment_id in upstreams:
                parent = self._active_by_segment.get(downstream_id)
                if parent is not None and parent.status in (
                    IncidentStatus.SUSPECTED,
                    IncidentStatus.CONFIRMED,
                ):
                    return parent
        return None

    def update_segment(
        self,
        seg: SegmentState,
        free_speed_mps: float,
        hour: int,
        now_sim: float,
        extra_evidence: list[EvidenceItem] | None = None,
        kind: IncidentKind | None = None,
        correlation_id: str | None = None,
        restriction_kinds: set[str] | None = None,
        stopped_vehicles: int = 0,
        ttc_conflicts: int = 0,
    ) -> EventIncident | None:
        """Process one RoadState sample for `seg` and return an EventIncident on creation/transition."""
        tr = self._trackers.setdefault(seg.segment_id, _SegmentTracker())
        tr.recent_speeds.append(seg.speed_mps)
        tr.recent_occupancies.append(seg.occupancy)
        if len(tr.recent_speeds) > 10:
            tr.recent_speeds.pop(0)
            tr.recent_occupancies.pop(0)

        speed_anomalous = self._is_anomalous_sample(seg, free_speed_mps, hour, tr)
        # a strong fresh camera crash report is an abnormal sample by itself; it can only
        # suspect, because it adds no loop evidence and CONFIRMED needs a second source type
        anomalous = speed_anomalous or camera_alert(extra_evidence, now_sim, self.cfg.stale_after_sim_s)
        if anomalous:
            tr.anomaly_streak += 1
            tr.normal_since_sim = None
        else:
            tr.anomaly_streak = 0
            if tr.normal_since_sim is None:
                tr.normal_since_sim = now_sim

        existing = self._active_by_segment.get(seg.segment_id)

        # Check recovery -> CLEARED
        if existing is not None and existing.status in (
            IncidentStatus.SUSPECTED,
            IncidentStatus.CONFIRMED,
        ):
            if (
                not anomalous
                and tr.normal_since_sim is not None
                and (now_sim - tr.normal_since_sim) >= self.cfg.clear_after_sim_s
            ):
                cleared = existing.model_copy(
                    update={
                        "msg_id": str(uuid4()),
                        "ts_sim": now_sim,
                        "ts_wall": time.time(),
                        "status": IncidentStatus.CLEARED,
                    }
                )
                self._active_by_segment.pop(seg.segment_id, None)
                return cleared

        # Not enough consecutive anomalous samples yet
        if tr.anomaly_streak < self.cfg.min_consecutive_samples:
            return None

        # Spillback merge: if downstream segment already has an active incident, merge into it
        parent = self._find_spillback_parent(seg.segment_id)
        if parent is not None and existing is None:
            return None

        evidence = list(extra_evidence or [])
        if speed_anomalous:
            evidence.append(
                EvidenceItem(
                    source_type="loop",
                    strength=0.9,
                    ts_sim=now_sim,
                    detail=f"speed={seg.speed_mps:.1f} occ={seg.occupancy:.2f}",
                )
            )
        fused = self.fusion.fuse(evidence, now_sim)
        status = fused.status or IncidentStatus.SUSPECTED
        resolved_kind = kind or classify_incident_kind(
            seg,
            free_speed_mps,
            restriction_kinds=restriction_kinds,
            stopped_vehicles=stopped_vehicles,
            ttc_conflicts=ttc_conflicts,
        )
        rec = estimate_recovery(
            queue_veh=seg.queue_veh,
            arrival_vph=max(300.0, seg.flow_vph * 0.8),
            discharge_vph=max(600.0, seg.flow_vph * 1.4),
        )

        if existing is None:
            inc = EventIncident(
                source="incident",
                ts_sim=now_sim,
                ts_wall=time.time(),
                correlation_id=correlation_id or f"corr-{uuid4().hex[:8]}",
                provenance=Provenance.SIM,
                incident_id=f"inc-{uuid4().hex[:8]}",
                kind=resolved_kind,
                segment_id=seg.segment_id,
                status=status,
                confidence=fused.confidence,
                evidence=[
                    {"sources": fused.active_source_types, "streak": tr.anomaly_streak}
                ],
                recovery_min_s=rec.min_s,
                recovery_max_s=rec.max_s,
            )
            self._active_by_segment[seg.segment_id] = inc
            return inc

        if status != existing.status or abs(fused.confidence - existing.confidence) > 0.1:
            updated = existing.model_copy(
                update={
                    "msg_id": str(uuid4()),
                    "ts_sim": now_sim,
                    "ts_wall": time.time(),
                    "status": status,
                    "confidence": fused.confidence,
                    "recovery_min_s": rec.min_s,
                    "recovery_max_s": rec.max_s,
                }
            )
            self._active_by_segment[seg.segment_id] = updated
            return updated

        return None

    def dismiss(
        self, incident_id: str, operator_id: str, reason: str, now_sim: float
    ) -> EventIncident | None:
        """Operator dismisses an incident -> REJECTED and logged as label."""
        for seg_id, inc in list(self._active_by_segment.items()):
            if inc.incident_id == incident_id:
                rejected = inc.model_copy(
                    update={
                        "msg_id": str(uuid4()),
                        "ts_sim": now_sim,
                        "ts_wall": time.time(),
                        "status": IncidentStatus.REJECTED,
                    }
                )
                self._active_by_segment.pop(seg_id, None)
                self._dismissed_labels.append(
                    {
                        "incident_id": incident_id,
                        "segment_id": seg_id,
                        "operator_id": operator_id,
                        "reason": reason,
                        "ts_sim": now_sim,
                    }
                )
                return rejected
        return None
