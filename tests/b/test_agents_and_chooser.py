"""Tests for B5 (Signal, Routing, Emergency, Info) and B7 (Scorecard & Chooser)."""

from __future__ import annotations

import asyncio

from decision_contracts.fakes import FakeEvaluator
from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    ContextRestriction,
    InterventionPlan,
    JunctionInfo,
    JunctionState,
    ObsEmergency,
    PhaseInfo,
    ProposalOption,
    Provenance,
    RoadState,
    SegmentInfo,
    SegmentState,
)
from guard.config import GuardConfig
from guard.guard import SafetyGuard
from brains.chooser import Chooser
from brains.emergency import EmergencyAgent
from brains.info import InfoAgent
from brains.routing import RoadEdge, RoutingAgent
from brains.signal import NeighbourSummary, SignalAgent


def _snap_with_network() -> Snapshot:
    segs = {
        s: SegmentInfo(
            segment_id=s,
            length_m=300.0,
            free_speed_mps=13.9,
            width_m=7.5,
            surface="paved",
        )
        for s in ("s1", "s2", "s3", "s4")
    }
    j1 = JunctionInfo(
        junction_id="J1",
        phases=[
            PhaseInfo(phase_id="p1", green_s=30.0, yellow_s=3.0, all_red_s=2.0, movements=["N"]),
            PhaseInfo(phase_id="p2", green_s=25.0, yellow_s=3.0, all_red_s=2.0, movements=["E"]),
        ],
    )
    rs = RoadState(
        source="world",
        ts_sim=100.0,
        ts_wall=1000.0,
        correlation_id="c0",
        provenance=Provenance.SIM,
        segments={
            s: SegmentState(
                segment_id=s,
                speed_mps=10.0,
                density=15.0,
                queue_veh=4.0,
                occupancy=0.2,
                los="B",
                quality=1.0,
                last_update=98.0,
                flow_vph=600.0,
            )
            for s in ("s1", "s2", "s3", "s4")
        },
        junctions={"J1": JunctionState(junction_id="J1", phase="p1", elapsed_s=5.0, current_cycle=4)},
    )
    return Snapshot(
        taken_at_sim=100.0,
        taken_at_wall=1000.0,
        road_state=rs,
        segments=segs,
        junctions={"J1": j1},
        vms_signs={"vms-1"},
    )


# --- B5: SignalAgent ---


def test_max_pressure_serves_largest_queue_difference() -> None:
    j1 = JunctionInfo(
        junction_id="J1",
        phases=[
            PhaseInfo(phase_id="p1", green_s=25.0, yellow_s=3.0, all_red_s=2.0),
            PhaseInfo(phase_id="p2", green_s=25.0, yellow_s=3.0, all_red_s=2.0),
        ],
    )
    agent = SignalAgent(j1, max_delta_s=10.0)
    st = JunctionState(
        junction_id="J1",
        phase="p1",
        elapsed_s=5.0,
        approach_queues={"p1": 2.0, "p2": 18.0},
    )
    prop = agent.propose(st, NeighbourSummary(), "inc-1", 100.0, "corr-1")
    assert prop is not None
    deltas = prop.actions[0].params["green_deltas"]
    assert deltas["p2"] == 10.0
    assert deltas["p1"] == 0.0


def test_no_green_to_approach_whose_exit_is_full() -> None:
    j1 = JunctionInfo(
        junction_id="J1",
        phases=[
            PhaseInfo(phase_id="p1", green_s=25.0, yellow_s=3.0, all_red_s=2.0),
            PhaseInfo(phase_id="p2", green_s=25.0, yellow_s=3.0, all_red_s=2.0),
        ],
    )
    agent = SignalAgent(j1, max_delta_s=10.0)
    st = JunctionState(
        junction_id="J1",
        phase="p1",
        elapsed_s=5.0,
        approach_queues={"p1": 6.0, "p2": 20.0},
    )
    prop = agent.propose(
        st,
        NeighbourSummary(exit_full={"exit-2": True}),
        "inc-1",
        100.0,
        "corr-1",
        phase_to_exit={"p1": "exit-1", "p2": "exit-2"},
    )
    assert prop is not None
    deltas = prop.actions[0].params["green_deltas"]
    assert deltas["p1"] == 10.0
    assert deltas["p2"] < 0.0


def test_agent_has_no_access_to_far_junction_state() -> None:
    # SignalAgent.propose signature accepts only JunctionState + NeighbourSummary, never Snapshot
    import inspect

    sig = inspect.signature(SignalAgent.propose)
    assert "snapshot" not in sig.parameters
    assert "road_state" not in sig.parameters


# --- B5: RoutingAgent ---


def test_no_route_through_closed_segment() -> None:
    snap = _snap_with_network()
    snap.restrictions.append(
        ContextRestriction(
            source="world",
            ts_sim=100.0,
            ts_wall=1000.0,
            correlation_id="c0",
            provenance=Provenance.SIM,
            restriction_id="r1",
            segment_id="s2",
            kind="closure",
            from_ts=0.0,
            to_ts=500.0,
            source_name="city",
        )
    )
    edges = [
        RoadEdge("s1", "A", "B"),
        RoadEdge("s2", "B", "D"),
        RoadEdge("s3", "B", "C"),
        RoadEdge("s4", "C", "D"),
    ]
    ra = RoutingAgent(edges)
    prop = ra.propose("inc-1", "s1", "B", "D", snap, "corr-1")
    for act in prop.actions:
        assert "s2" not in act.params.get("via_route", [])


def test_no_alternative_returns_signal_only_option_with_reason() -> None:
    snap = _snap_with_network()
    snap.restrictions.append(
        ContextRestriction(
            source="world",
            ts_sim=100.0,
            ts_wall=1000.0,
            correlation_id="c0",
            provenance=Provenance.SIM,
            restriction_id="r1",
            segment_id="s2",
            kind="closure",
            from_ts=0.0,
            to_ts=500.0,
            source_name="city",
        )
    )
    ra = RoutingAgent([RoadEdge("s2", "B", "D")])
    prop = ra.propose("inc-1", "s1", "B", "D", snap, "corr-1", fallback_junction_id="J1")
    assert "NO_LEGAL_ALTERNATIVE" in prop.reason_codes
    assert all(a.kind == ActionKind.SIGNAL_RETIME for a in prop.actions)


# --- B5: EmergencyAgent & InfoAgent ---


def test_ambulance_avoids_waterlogged_route() -> None:
    snap = _snap_with_network()
    snap.restrictions.append(
        ContextRestriction(
            source="world",
            ts_sim=100.0,
            ts_wall=1000.0,
            correlation_id="c0",
            provenance=Provenance.SIM,
            restriction_id="r1",
            segment_id="s2",
            kind="waterlogging",
            from_ts=0.0,
            to_ts=500.0,
            source_name="city",
        )
    )
    edges = [
        RoadEdge("s2", "A", "D"),
        RoadEdge("s3", "A", "C"),
        RoadEdge("s4", "C", "D"),
    ]
    ea = EmergencyAgent(edges, segment_to_junction={"s3": "J1", "s4": "J2"})
    amb = ObsEmergency(source="world", ts_sim=100.0, ts_wall=1000.0, correlation_id="c0", provenance=Provenance.SIM, vehicle_id="amb-1", kind="ambulance", position="A", destination="D")
    prop = ea.propose(amb, "A", "D", "inc-1", snap, "corr-1")
    assert prop is not None
    assert "s2" not in prop.actions[0].params["via_route"]


def test_two_ambulances_flag_shared_junction_conflict() -> None:
    snap = _snap_with_network()
    edges = [RoadEdge("s3", "A", "C"), RoadEdge("s4", "C", "D")]
    ea = EmergencyAgent(edges, segment_to_junction={"s3": "J1", "s4": "J2"})
    amb1 = ObsEmergency(source="world", ts_sim=100.0, ts_wall=1000.0, correlation_id="c1", provenance=Provenance.SIM, vehicle_id="amb-1", kind="ambulance", position="A", destination="D")
    amb2 = ObsEmergency(source="world", ts_sim=100.0, ts_wall=1000.0, correlation_id="c2", provenance=Provenance.SIM, vehicle_id="amb-2", kind="ambulance", position="A", destination="D")
    p1 = ea.propose(amb1, "A", "D", "inc-1", snap, "c1")
    p2 = ea.propose(amb2, "A", "D", "inc-2", snap, "c2")
    assert p1 is not None and p2 is not None
    conflicts = ea.detect_conflicts([p1, p2])
    assert any(c["junction_id"] == "J1" for c in conflicts)


def test_info_agent_proposes_vms_and_dispatch() -> None:
    ia = InfoAgent()
    prop = ia.propose("inc-1", "s1", "vms-1", 100.0, "c1", recommend_dispatch=True)
    kinds = {a.kind for a in prop.actions}
    assert kinds == {ActionKind.VMS_TEMPLATE, ActionKind.SPEED_ADVISORY, ActionKind.DISPATCH_RECOMMEND}


# --- B7: Scorecard & Chooser ---


def test_blocked_option_never_chosen() -> None:
    snap = _snap_with_network()
    g = SafetyGuard()
    bad_action = Action(action_id="a-bad", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J_MISSING"})
    good_action = Action(action_id="a-good", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0, params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})

    plan = InterventionPlan(
        source="coordinator",
        ts_sim=100.0,
        ts_wall=1000.0,
        correlation_id="c1",
        provenance=Provenance.SIM,
        plan_id="pl-1",
        incident_id="inc-1",
        options=[
            ProposalOption(option_id="opt-bad", actions=[bad_action]),
            ProposalOption(option_id="opt-good", actions=[good_action]),
        ],
    )
    ev = FakeEvaluator(
        table={
            "do_nothing": {"delay_s": 200.0, "conflicts": 5, "ev_eta_s": 120.0, "disruption": 0.0, "equity": 0.8},
            "opt-bad": {"delay_s": 10.0, "conflicts": 0, "ev_eta_s": 30.0, "disruption": 0.0, "equity": 1.0},
            "opt-good": {"delay_s": 120.0, "conflicts": 3, "ev_eta_s": 100.0, "disruption": 0.0, "equity": 0.8},
        }
    )
    res = asyncio.run(Chooser(g, ev).choose(plan, snap))
    assert res.choice.chosen_option_id == "opt-good"
    assert any(b.option_id == "opt-bad" for b in res.blocked_options)


def test_do_nothing_wins_when_no_gain() -> None:
    snap = _snap_with_network()
    g = SafetyGuard()
    opt = ProposalOption(
        option_id="opt-1",
        actions=[Action(action_id="a1", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0, params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})],
    )
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="c1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[opt])
    ev = FakeEvaluator(
        table={
            "do_nothing": {"delay_s": 100.0, "conflicts": 2, "ev_eta_s": 90.0, "disruption": 0.1, "equity": 0.9},
            "opt-1": {"delay_s": 99.0, "conflicts": 2, "ev_eta_s": 90.0, "disruption": 0.1, "equity": 0.9},
        }
    )
    res = asyncio.run(Chooser(g, ev).choose(plan, snap))
    assert res.choice.chosen_option_id == "do_nothing"


def test_safety_weight_beats_small_delay_gain() -> None:
    snap = _snap_with_network()
    g = SafetyGuard()
    p1 = ProposalOption(option_id="opt-safe", actions=[Action(action_id="a1", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0, params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})])
    p2 = ProposalOption(option_id="opt-fast", actions=[Action(action_id="a2", kind=ActionKind.SPEED_ADVISORY, incident_id="inc-1", ttl_s=120.0, params={"segments": ["s1"], "speed_kmh": 50})])
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="c1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[p1, p2])
    ev = FakeEvaluator(
        table={
            "do_nothing": {"delay_s": 100.0, "conflicts": 10, "ev_eta_s": 90.0, "disruption": 0.1, "equity": 0.9},
            "opt-safe": {"delay_s": 100.0, "conflicts": 2, "ev_eta_s": 90.0, "disruption": 0.1, "equity": 0.9},
            "opt-fast": {"delay_s": 85.0, "conflicts": 10, "ev_eta_s": 90.0, "disruption": 0.1, "equity": 0.9},
        }
    )
    res = asyncio.run(Chooser(g, ev).choose(plan, snap))
    assert res.choice.chosen_option_id == "opt-safe"


def test_unevaluated_option_cannot_be_auto() -> None:
    snap = _snap_with_network()
    g = SafetyGuard(config=GuardConfig(eval_required=True))
    opt = ProposalOption(
        option_id="opt-timeout",
        actions=[Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": 5.0}})],
    )
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="c1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[opt])
    ev = FakeEvaluator(timeout_options={"opt-timeout"})
    res = asyncio.run(Chooser(g, ev).choose(plan, snap))
    # Even if forced through guard.review with option_evaluated=False, tier >= APPROVE
    v = g.review(res.choice.model_copy(update={"chosen_option_id": "opt-timeout"}), plan, snap, option_evaluated=False).verdicts[0]
    from decision_contracts.messages import Tier
    assert v.tier >= Tier.APPROVE


def test_all_options_blocked_alerts_operator() -> None:
    snap = _snap_with_network()
    g = SafetyGuard()
    bad = ProposalOption(option_id="opt-bad", actions=[Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J_NOPE"})])
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="c1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[bad])
    res = asyncio.run(Chooser(g, FakeEvaluator()).choose(plan, snap))
    assert res.all_options_blocked is True
    assert res.operator_alert is not None


def test_breakdown_sums_to_total() -> None:
    snap = _snap_with_network()
    g = SafetyGuard()
    opt = ProposalOption(option_id="opt-1", actions=[Action(action_id="a1", kind=ActionKind.VMS_TEMPLATE, incident_id="inc-1", ttl_s=120.0, params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})])
    plan = InterventionPlan(source="coordinator", ts_sim=100.0, ts_wall=1000.0, correlation_id="c1", provenance=Provenance.SIM, plan_id="pl-1", incident_id="inc-1", options=[opt])
    ev = FakeEvaluator(
        table={
            "do_nothing": {"delay_s": 200.0, "conflicts": 5, "ev_eta_s": 120.0, "disruption": 0.2, "equity": 0.7},
            "opt-1": {"delay_s": 100.0, "conflicts": 2, "ev_eta_s": 90.0, "disruption": 0.1, "equity": 0.9},
        }
    )
    res = asyncio.run(Chooser(g, ev).choose(plan, snap))
    for sc in res.choice.scores:
        assert abs(sum(sc.breakdown.values()) - sc.total) < 1e-5
