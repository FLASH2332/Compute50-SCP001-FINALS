"""Tests for B1 (Evidence Fusion) and B2 (Incident Detector)."""

from __future__ import annotations

from decision_contracts.messages import IncidentKind, IncidentStatus, SegmentState
from brains.fusion import EvidenceFusion, EvidenceItem
from brains.incident import IncidentDetector
from brains.profiles import SpeedProfileStore


# --- B1: Evidence Fusion ---


def test_loop_plus_camera_confirms() -> None:
    f = EvidenceFusion()
    res = f.fuse(
        [
            EvidenceItem(source_type="loop", strength=1.0, ts_sim=100.0),
            EvidenceItem(source_type="camera", strength=1.0, ts_sim=100.0),
        ],
        now_sim=102.0,
    )
    # 1 - (1 - 0.6)*(1 - 0.8) = 0.92 >= 0.8, 2 sources
    assert res.status == IncidentStatus.CONFIRMED
    assert res.confidence >= 0.8


def test_camera_alone_is_suspected() -> None:
    f = EvidenceFusion()
    res = f.fuse(
        [EvidenceItem(source_type="camera", strength=1.0, ts_sim=100.0)],
        now_sim=102.0,
    )
    assert res.status == IncidentStatus.SUSPECTED
    assert res.confidence == 0.8


def test_ten_reports_never_confirm() -> None:
    f = EvidenceFusion()
    items = [
        EvidenceItem(
            source_type="report",
            strength=1.0,
            ts_sim=100.0,
            report_id=f"rep-{i}",
        )
        for i in range(10)
    ]
    res = f.fuse(items, now_sim=102.0)
    assert res.status == IncidentStatus.SUSPECTED
    assert res.confidence <= 0.35


def test_stale_source_has_zero_weight() -> None:
    f = EvidenceFusion()
    res = f.fuse(
        [
            EvidenceItem(source_type="camera", strength=1.0, ts_sim=50.0),
            EvidenceItem(source_type="loop", strength=1.0, ts_sim=100.0),
        ],
        now_sim=102.0,
    )
    assert "camera" not in res.active_source_types
    assert res.status == IncidentStatus.SUSPECTED


def test_contradicting_sensor_lowers_confidence() -> None:
    f = EvidenceFusion()
    res = f.fuse(
        [
            EvidenceItem(source_type="report", strength=1.0, ts_sim=100.0, report_id="r1"),
            EvidenceItem(source_type="loop", strength=1.0, ts_sim=100.0, contradicts=True),
        ],
        now_sim=102.0,
    )
    assert res.contradicted is True
    assert res.confidence < 0.2
    assert res.status is None


def test_duplicate_report_counted_once() -> None:
    f = EvidenceFusion()
    res = f.fuse(
        [
            EvidenceItem(source_type="report", strength=0.9, ts_sim=100.0, report_id="r1"),
            EvidenceItem(source_type="report", strength=1.0, ts_sim=101.0, report_id="r2", duplicate_of="r1"),
        ],
        now_sim=102.0,
    )
    assert len(res.active_source_types) == 1
    assert res.confidence == 0.315  # 0.35 * 0.9


# --- B2: Incident Detector ---


def _seg(sid: str, speed: float, occ: float, t: float) -> SegmentState:
    return SegmentState(
        segment_id=sid,
        speed_mps=speed,
        density=30.0,
        queue_veh=10.0,
        occupancy=occ,
        los="D",
        quality=1.0,
        last_update=t,
    )


def test_rush_hour_slowdown_is_not_incident() -> None:
    profiles = SpeedProfileStore()
    profiles.set_profile("seg-1", hour=9, mean_mps=6.0, std_mps=1.5)
    det = IncidentDetector(profiles=profiles)
    for i in range(5):
        t = float(i * 5)
        # 5.0 m/s is within 1 std of 6.0 m/s -> normal AM peak
        out = det.update_segment(_seg("seg-1", 5.0, 0.5 + i * 0.05, t), 13.9, 9, t)
        assert out is None


def test_crash_detected_within_90_sim_s() -> None:
    profiles = SpeedProfileStore()
    profiles.set_profile("seg-1", hour=12, mean_mps=12.0, std_mps=1.0)
    det = IncidentDetector(profiles=profiles)
    detected_at = None
    for i in range(18):  # 18 * 5s = 90s
        t = float(i * 5)
        cam = [EvidenceItem(source_type="camera", strength=0.95, ts_sim=t)]
        out = det.update_segment(
            _seg("seg-1", 2.0, 0.3 + i * 0.1, t), 13.9, 12, t, extra_evidence=cam
        )
        if out is not None and out.status == IncidentStatus.CONFIRMED:
            detected_at = t
            break
    assert detected_at is not None and detected_at <= 90.0


def test_one_noisy_sample_ignored() -> None:
    det = IncidentDetector()
    assert det.update_segment(_seg("seg-1", 1.0, 0.8, 5.0), 13.9, 12, 5.0) is None
    assert det.update_segment(_seg("seg-1", 12.0, 0.2, 10.0), 13.9, 12, 10.0) is None


def test_red_light_queue_is_not_incident() -> None:
    det = IncidentDetector()
    # Oscillating red/green speeds -> never 3 consecutive anomalous rising samples
    samples = [(2.0, 0.6), (11.0, 0.2), (2.0, 0.6), (11.0, 0.2)]
    for idx, (sp, occ) in enumerate(samples):
        assert det.update_segment(_seg("seg-1", sp, occ, idx * 5.0), 13.9, 12, idx * 5.0) is None


def test_spillback_merges_into_one_incident() -> None:
    det = IncidentDetector(upstream_map={"seg-down": ["seg-up"]})
    # Downstream crash confirmed
    for i in range(3):
        t = float(i * 5)
        det.update_segment(_seg("seg-down", 1.5, 0.4 + i * 0.2, t), 13.9, 12, t)
    assert "seg-down" in det._active_by_segment

    # Upstream spillback should merge, not create a second incident
    for i in range(3):
        t = 15.0 + float(i * 5)
        out = det.update_segment(_seg("seg-up", 2.0, 0.4 + i * 0.2, t), 13.9, 12, t)
        assert out is None
    assert len(det._active_by_segment) == 1


def test_two_separate_crashes_two_incidents() -> None:
    det = IncidentDetector()
    for i in range(3):
        t = float(i * 5)
        det.update_segment(_seg("seg-a", 1.5, 0.4 + i * 0.2, t), 13.9, 12, t)
        det.update_segment(_seg("seg-z", 1.5, 0.4 + i * 0.2, t), 13.9, 12, t)
    assert len(det._active_by_segment) == 2


def test_cleared_after_recovery() -> None:
    det = IncidentDetector()
    for i in range(3):
        t = float(i * 5)
        det.update_segment(_seg("seg-1", 1.5, 0.4 + i * 0.2, t), 13.9, 12, t)
    assert "seg-1" in det._active_by_segment

    cleared = None
    for t in (20.0, 40.0, 60.0, 85.0):
        res = det.update_segment(_seg("seg-1", 12.0, 0.2, t), 13.9, 12, t)
        if res is not None and res.status == IncidentStatus.CLEARED:
            cleared = res
    assert cleared is not None
    assert "seg-1" not in det._active_by_segment
