"""Option (a) of the camera design 2.5: a fresh strong camera crash report starts an incident."""

from __future__ import annotations

from decision_contracts.messages import IncidentStatus, SegmentState
from brains.fusion import EvidenceItem
from brains.incident import IncidentDetector
from brains.profiles import SpeedProfileStore


def _normal(t: float) -> SegmentState:
    """A healthy segment: fast, quiet. No loop alarm."""
    return SegmentState(segment_id="s1", speed_mps=12.0, density=10.0, queue_veh=0.0, occupancy=0.2,
                        los="A", quality=1.0, last_update=t)


def _detector() -> IncidentDetector:
    profiles = SpeedProfileStore()
    profiles.set_profile("s1", hour=12, mean_mps=12.0, std_mps=1.0)
    return IncidentDetector(profiles=profiles)


def _run(confidence: float, samples: int = 4, loop_slow: bool = False):
    det, out = _detector(), []
    for i in range(samples):
        t = float(i * 5)
        seg = _normal(t)
        if loop_slow:
            seg = seg.model_copy(update={"speed_mps": 1.0, "occupancy": 0.4 + 0.1 * i})
        cam = [EvidenceItem(source_type="camera", strength=confidence, ts_sim=t)]
        res = det.update_segment(seg, 13.9, 12, t, extra_evidence=cam)
        if res is not None:
            out.append(res)
    return out


def test_strong_camera_alone_suspects() -> None:
    out = _run(0.9)
    assert out and out[0].status == IncidentStatus.SUSPECTED
    assert out[0].evidence[0]["sources"] == ["camera"]  # no loop evidence was invented


def test_camera_alone_never_confirms() -> None:
    assert all(i.status != IncidentStatus.CONFIRMED for i in _run(1.0, samples=12))


def test_weak_camera_does_not_start_an_incident() -> None:
    assert _run(0.79) == []


def test_camera_at_threshold_counts() -> None:
    assert _run(0.8)


def test_stale_camera_does_not_count() -> None:
    det = _detector()
    old = [EvidenceItem(source_type="camera", strength=0.95, ts_sim=0.0)]
    outs = [det.update_segment(_normal(t), 13.9, 12, t, extra_evidence=old) for t in (20.0, 25.0, 30.0, 35.0)]
    assert all(o is None for o in outs)


def test_camera_plus_slow_loop_confirms() -> None:
    out = _run(0.95, loop_slow=True)
    assert any(i.status == IncidentStatus.CONFIRMED for i in out)
    assert set(out[-1].evidence[0]["sources"]) == {"camera", "loop"}
