"""Full-system benchmark: metric maths and the noise rule on synthetic rows, plus one short real run."""

import math

import pytest

from bench import run_system as rs


def row(scenario="S02", controller="fixed_time", policy="-", seed=1, **values):
    base = {m: 10.0 for m in rs.METRICS}
    base.update(ambulance_s=0.0, cross_delay_s=0.0, llm="-" if policy == "-" else "off")
    return {"scenario": scenario, "controller": controller, "policy": policy, "seed": seed, **base, **values}


def test_time_to_detect_uses_first_incident_on_the_events_segment():
    events = [(120.0, {"type": "crash", "segment": "A"}), (130.0, {"type": "rain"})]
    incidents = [(100.0, "i0", "A"), (150.0, "i1", "A"), (140.0, "i2", "A"), (125.0, "i3", "B")]
    assert rs.time_to_detect(events, incidents) == [20.0]  # the one before the event does not count


def test_time_to_detect_is_none_when_nothing_was_raised():
    assert rs.time_to_detect([(60.0, {"type": "crash", "segment": "A"})], [(70.0, "i", "B")]) == [None]


def test_false_incidents_counts_distinct_ids_off_the_injected_segments():
    events = [(60.0, {"type": "crash", "segment": "A"})]
    incidents = [(70.0, "i1", "A"), (71.0, "i2", "B"), (90.0, "i2", "B"), (95.0, "i3", "C")]
    assert rs.false_incidents(events, incidents) == 2  # i2 counted once
    assert rs.false_incidents([], incidents) == 3


def test_command_shares():
    assert rs.command_shares([]) == (0.0, 0.0, 0.0)
    assert rs.command_shares(["auto", "auto", "operator:x", "timeout_fallback"]) == (0.5, 0.25, 0.25)


def test_noise_rule():
    # fixed-time 100 +- 1: the 4 % floor is 4, so 103 is noise and 105 is not
    assert rs.noise_verdict("delay_s", 103, 1, 100, 1) == "no difference"
    assert rs.noise_verdict("delay_s", 105, 1, 100, 1) == "worse"
    assert rs.noise_verdict("delay_s", 95, 1, 100, 1) == "better"
    # a large spread across seeds widens the band beyond the floor
    assert rs.noise_verdict("delay_s", 90, 12, 100, 1) == "no difference"
    assert rs.noise_verdict("delay_s", 90, 1, 100, 12) == "no difference"
    # throughput: more is better; the ambulance's cross delay is neither
    assert rs.noise_verdict("throughput_veh", 120, 1, 100, 1) == "better"
    assert rs.noise_verdict("cross_delay_s", 120, 1, 100, 1) == "higher"


def test_summarise_skips_nan_and_labels_policies():
    rows = [row(seed=s, delay_s=d) for s, d in [(1, 10.0), (2, 14.0)]]
    rows += [row(controller="system", policy="timeouts_only", seed=s, delay_s=d, time_to_detect_s=t)
             for s, d, t in [(1, 8.0, math.nan), (2, 9.0, 30.0)]]
    summary = rs.summarise(rows)
    mean, std, n = summary["S02", "fixed_time", "delay_s"]
    assert (mean, n) == (12.0, 2) and std == pytest.approx(2.828, abs=1e-3)
    assert summary["S02", "system [timeouts_only]", "time_to_detect_s"] == (30.0, 0.0, 1)


def test_report_marks_noise_and_header():
    rows = [row(seed=s, delay_s=100.0 + s) for s in (1, 2, 3)]
    rows += [row(controller="system_no_llm", policy="timeouts_only", seed=s, delay_s=101.0 + s, time_to_detect_s=20.0,
                 detected=1.0, false_incidents=0, decisions=1, share_auto=1.0, share_approved=0.0,
                 share_timeout=0.0, guard_blocks=0, first_command_s=25.0, approvals_sent=0) for s in (1, 2, 3)]
    text = rs.report(rows, 900, 120)
    assert "(SIM)" in text and "Seeds: 1, 2, 3" in text and "Git commit" in text and "Machine" in text
    assert "system_no_llm [timeouts_only]" in text
    assert "no difference" in text


def test_plan_runs_baselines_once_and_system_per_policy():
    jobs = rs.plan(["S02"], [1, 2], 10, 5, rs.POLICIES, ("fixed_time", "system"), None)
    assert [j["controller"] for j in jobs].count("fixed_time") == 2
    assert sorted({j["policy"] for j in jobs if j["controller"] == "system"}) == sorted(rs.POLICIES)
    assert len(jobs) == 2 + 4


def test_events_the_injector_cannot_apply_are_dropped_not_fatal():
    script = {"events": [{"at": 1, "type": "crash"}, {"at": 2, "type": "no_such_event_type"}]}
    kept, skipped = rs.runnable(script)
    assert [e["type"] for e in kept["events"]] == ["crash"] and skipped == 1


@pytest.mark.slow
def test_smoke_run_of_the_system_without_llm():
    """S02, one seed, 30 s warm-up, 120 s window. A real simulation."""
    result = rs.run_system_one("S02", "system_no_llm", "timeouts_only", 1, 120, 30)
    assert result["llm"] == "off" and result["policy"] == "timeouts_only"
    assert result["throughput_veh"] > 0 and result["travel_time_s"] > 0
    assert 0 <= result["share_auto"] <= 1
    assert "false_incidents" in result and "time_to_detect_s" in result
    assert "system_no_llm [timeouts_only]" in rs.report([result], 120, 30, ("timeouts_only",))
