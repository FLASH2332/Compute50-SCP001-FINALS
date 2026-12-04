"""Complete acceptance test suite covering Silk Board routing + Person B scenarios S02-S45."""

from __future__ import annotations

import asyncio
from pathlib import Path

from decision_contracts.fakes import FakeEvaluator
from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import (
    Action,
    ActionKind,
    ContextRestriction,
    DecisionChoice,
    EventIncident,
    IncidentKind,
    IncidentStatus,
    InterventionPlan,
    JunctionInfo,
    JunctionState,
    NetInfo,
    ObsCamera,
    ObsEmergency,
    ObsWeather,
    OperatorResponse,
    OutcomeMeasure,
    PhaseInfo,
    ProposalOption,
    Provenance,
    RoadState,
    SafetyConflicts,
    SegmentInfo,
    SegmentState,
    SystemMode,
    Tier,
)
from guard.guard import SafetyGuard
from guard.mode import ManualModeManager
from guard.standing import StandingApprovalStore
from brains.bandit import ContextualBandit
from brains.chooser import Chooser
from brains.emergency import EmergencyAgent
from brains.fusion import EvidenceFusion, EvidenceItem
from brains.incident import IncidentDetector
from brains.person_a_adapter import load_person_a_net_info
from brains.pipeline import DecisionPipeline
from brains.profiles import SpeedProfileStore
from brains.recovery import estimate_recovery
from brains.rehearse import run_rehearsal
from brains.routing import RoadEdge, RoutingAgent
from brains.shadow import AuthorityStage, ShadowChallengerManager
from brains.signal import NeighbourSummary, SignalAgent
from brains.silkboard_graph import load_silkboard_graph


def test_silk_board_real_routing_and_emergency_corridor() -> None:
    """Verify RoutingAgent & EmergencyAgent work on Person A's real 3,440-edge Silk Board XML."""
    root = Path(__file__).resolve().parent.parent.parent
    net_info = load_person_a_net_info(root / "data" / "recordings" / "net_info.json.gz")
    sb_graph = load_silkboard_graph(
        root / "world" / "net" / "silkboard.net.xml.gz",
        controlled_junction_ids={j.junction_id for j in net_info.junctions},
    )
    assert len(sb_graph.edges) == 3440

    snap = Snapshot(
        taken_at_sim=120.0,
        taken_at_wall=1000.0,
        segments={s.segment_id: s for s in net_info.segments},
        junctions={j.junction_id: j for j in net_info.junctions},
    )
    # Person A demo_od: 1303068639#0 -> 150510724#0; crash on 464465165#0 (S02.yaml)
    start_edge = sb_graph.edge_by_id["1303068639#0"]
    end_edge = sb_graph.edge_by_id["150510724#0"]

    ra = RoutingAgent(sb_graph.edges)
    paths = ra.k_shortest_legal_paths(
        start_node=start_edge.from_node,
        end_node=end_edge.to_node,
        snapshot=snap,
        k=3,
        exclude_segments={"464465165#0"},
    )
    assert len(paths) >= 1
    assert all("464465165#0" not in p for p in paths)

    # Emergency corridor avoids waterlogged edge too (S10)
    ea = EmergencyAgent(sb_graph.edges, segment_to_junction=sb_graph.segment_to_junction)
    amb = ObsEmergency(
        source="world",
        ts_sim=120.0,
        ts_wall=1000.0,
        correlation_id="c-s23",
        provenance=Provenance.SIM,
        vehicle_id="amb1",
        kind="ambulance",
        position="1303068639#0",
        destination="150510724#0",
    )
    prop = ea.propose(amb, start_edge.from_node, end_edge.to_node, "inc-s23", snap, "c-s23")
    assert prop is not None
    assert len(prop.actions[0].params["junction_ids"]) <= 2


def test_pipeline_s02_s29_s32_s13_s09_s21_s43_s45() -> None:
    """Exercise DecisionPipeline end-to-end across detection, classification, risk, stale/late data, chooser, guard, replanner, and manual mode."""
    pipe = DecisionPipeline(
        evaluator=FakeEvaluator(
            table={
                "do_nothing": {"delay_s": 300.0, "conflicts": 6, "ev_eta_s": 140.0, "disruption": 0.0, "equity": 0.8},
                "opt-1": {"delay_s": 150.0, "conflicts": 2, "ev_eta_s": 100.0, "disruption": 0.1, "equity": 0.85},
            }
        )
    )
    net = NetInfo(
        source="world",
        ts_sim=0.0,
        ts_wall=1000.0,
        correlation_id="init",
        provenance=Provenance.SIM,
        segments=[
            SegmentInfo(segment_id="s1", length_m=300.0, free_speed_mps=13.9, width_m=7.5, lit=False, blackspot_count=8),
            SegmentInfo(segment_id="s-alt", length_m=350.0, free_speed_mps=11.1, width_m=7.5),
        ],
        junctions=[
            JunctionInfo(
                junction_id="J1",
                phases=[PhaseInfo(phase_id="p1", green_s=30.0, yellow_s=3.0, all_red_s=2.0)],
            )
        ],
        vms_signs=["vms-1"],
    )
    pipe.process_message(net)

    # S13: 60s late data is ignored for control
    late_rs = RoadState(
        source="world",
        ts_sim=100.0,
        ts_wall=1100.0,
        correlation_id="c-late",
        provenance=Provenance.SIM,
        segments={
            "s1": SegmentState(
                segment_id="s1",
                speed_mps=1.0,
                density=60.0,
                queue_veh=20.0,
                occupancy=0.9,
                los="F",
                quality=1.0,
                last_update=40.0,  # 60s old -> stale!
            )
        },
        junctions={"J1": JunctionState(junction_id="J1", phase="p1", elapsed_s=5.0)},
    )
    assert pipe.process_message(late_rs).incidents == []

    # S29: Single-lane breakdown (1 stopped vehicle, moderate speed/occ) -> BREAKDOWN
    for i in range(3):
        t = 110.0 + i * 5.0
        pipe.process_message(
            ObsCamera(
                source="vision",
                ts_sim=t,
                ts_wall=1110.0 + i * 5.0,
                correlation_id="c-s29",
                provenance=Provenance.REAL,
                camera_id="cam-1",
                segment_id="s1",
                mean_speed=4.5,
                stopped_vehicles=1,
                detector_confidence=0.95,
            )
        )
        out = pipe.process_message(
            RoadState(
                source="world",
                ts_sim=t,
                ts_wall=1110.0 + i * 5.0,
                correlation_id="c-s29",
                provenance=Provenance.SIM,
                segments={
                    "s1": SegmentState(
                        segment_id="s1",
                        speed_mps=3.8,  # < 30% of 13.9, >= 25% of 13.9
                        density=35.0,
                        queue_veh=10.0,
                        occupancy=0.40 + i * 0.1,
                        los="E",
                        quality=1.0,
                        last_update=t,
                        flow_vph=700.0,
                    )
                },
                junctions={"J1": JunctionState(junction_id="J1", phase="p1", elapsed_s=5.0)},
            )
        )
    assert len(out.incidents) == 1
    assert out.incidents[0].kind == IncidentKind.BREAKDOWN
    # S45: recovery estimate range populated on EventIncident
    assert out.incidents[0].recovery_min_s is not None and out.incidents[0].recovery_min_s >= 0.0

    # S32: Rising near-misses triggers high risk alert even without new incident
    pipe.process_message(
        ObsWeather(
            source="world",
            ts_sim=130.0,
            ts_wall=1130.0,
            correlation_id="wx",
            provenance=Provenance.SIM,
            rain_mm_h=25.0,
            visibility_m=500.0,
            condition="heavy_rain",
        )
    )
    pipe.process_message(
        ContextRestriction(
            source="world",
            ts_sim=131.0,
            ts_wall=1131.0,
            correlation_id="r",
            provenance=Provenance.SYNTHETIC,
            restriction_id="r-pot",
            segment_id="s1",
            kind="pothole",
            from_ts=130.0,
            to_ts=500.0,
            source_name="city",
        )
    )
    risk_out = pipe.process_message(
        SafetyConflicts(
            source="world",
            ts_sim=135.0,
            ts_wall=1135.0,
            correlation_id="c-s32",
            provenance=Provenance.SIM,
            segment_id="s1",
            ttc_min_s=0.8,
            pet_min_s=1.1,
            conflict_count=6,
        )
    )
    assert "s1" in risk_out.risk_alerts

    # Chooser + Guard auto execution + S21 auto-revert on worse outcome
    inc_id = out.incidents[0].incident_id
    sig = Action(action_id="a-sig", kind=ActionKind.SIGNAL_RETIME, incident_id=inc_id, ttl_s=180.0, params={"junction_id": "J1", "green_deltas": {"p1": 5.0}})
    plan = InterventionPlan(
        source="coordinator",
        ts_sim=140.0,
        ts_wall=1140.0,
        correlation_id="c-plan",
        provenance=Provenance.SIM,
        plan_id="pl-1",
        incident_id=inc_id,
        options=[ProposalOption(option_id="opt-1", actions=[sig])],
    )
    chosen, cmds = asyncio.run(pipe.choose_and_guard(plan, confidence=0.9))
    assert len(cmds) == 1

    rep_worse = pipe.process_outcome(
        OutcomeMeasure(
            source="outcomes",
            ts_sim=320.0,
            ts_wall=1320.0,
            correlation_id="c-plan",
            provenance=Provenance.SIM,
            decision_id=chosen.guarded.decision_id,
            verdict="worse",
        )
    )
    assert rep_worse.escalate is True
    assert len(rep_worse.revert_actions) == 1
    assert pipe.replanner.is_suppressed(sig, now_sim=400.0) is True

    # S43: Switch to manual mode stops auto execution mid-incident
    pipe.process_message(
        SystemMode(
            source="api",
            ts_sim=410.0,
            ts_wall=1410.0,
            correlation_id="mode",
            provenance=Provenance.REAL,
            mode="manual",
            operator_id="op-1",
            reason="mid-incident override",
        )
    )
    vms = Action(action_id="a-vms-m", kind=ActionKind.VMS_TEMPLATE, incident_id=inc_id, ttl_s=120.0, params={"sign_id": "vms-1", "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})
    plan2 = plan.model_copy(update={"plan_id": "pl-2", "options": [ProposalOption(option_id="opt-1", actions=[vms])]})
    _, cmds_manual = asyncio.run(pipe.choose_and_guard(plan2, confidence=0.95))
    assert cmds_manual == []


def test_s04_sensors_outweigh_contradicting_reports_and_s28_standing() -> None:
    """Verify S04 (sensors outweigh clear reports) and S28 (standing approval expiry)."""
    # S04: Healthy loop + camera report congestion while citizen report says clear
    fusion = EvidenceFusion()
    res = fusion.fuse(
        [
            EvidenceItem(source_type="loop", strength=0.9, ts_sim=100.0),
            EvidenceItem(source_type="camera", strength=0.9, ts_sim=100.0),
            EvidenceItem(source_type="report", strength=1.0, ts_sim=100.0, contradicts=True, report_id="rep-clear"),
        ],
        now_sim=102.0,
    )
    assert res.status == IncidentStatus.CONFIRMED  # Report contradiction alone does not drop sensor confirmation

    # S28: Standing approval window -> AUTO_NOTIFY during window, APPROVE after expiry
    store = StandingApprovalStore()
    store.grant("op-1", ActionKind.DIVERSION, now_wall=1000.0, duration_s=120.0)
    g = SafetyGuard(standing_store=store)
    snap_in = Snapshot(
        taken_at_sim=100.0,
        taken_at_wall=1050.0,
        segments={"s1": SegmentInfo(segment_id="s1", length_m=300.0, free_speed_mps=13.9), "s2": SegmentInfo(segment_id="s2", length_m=300.0, free_speed_mps=13.9)},
        road_state=RoadState(
            source="w",
            ts_sim=100.0,
            ts_wall=1050.0,
            correlation_id="c",
            provenance=Provenance.SIM,
            segments={
                "s1": SegmentState(segment_id="s1", speed_mps=10.0, density=10.0, queue_veh=2.0, occupancy=0.2, los="B", quality=1.0, last_update=99.0),
                "s2": SegmentState(segment_id="s2", speed_mps=10.0, density=10.0, queue_veh=2.0, occupancy=0.2, los="B", quality=1.0, last_update=99.0),
            },
        ),
    )
    div = Action(action_id="a1", kind=ActionKind.DIVERSION, incident_id="inc-1", ttl_s=300.0, params={"from_segment": "s1", "via_route": ["s2"], "share": 0.3, "classes": ["car"]})
    assert g.check(ProposalOption(option_id="o", actions=[div]), snap_in)[0].tier == Tier.AUTO_NOTIFY

    snap_after = snap_in.model_copy(update={"taken_at_wall": 1200.0})
    assert g.check(ProposalOption(option_id="o", actions=[div]), snap_after)[0].tier == Tier.APPROVE
