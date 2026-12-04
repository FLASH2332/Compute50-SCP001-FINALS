"""Integration test: replay Person A's Silk Board SUMO recording into Person B."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

from decision_contracts.interfaces import Snapshot
from decision_contracts.messages import Action, ActionKind, ProposalOption, RoadState, Tier
from guard.guard import SafetyGuard
from brains.context import WorldContext
from brains.incident import IncidentDetector
from brains.person_a_adapter import adapt_person_a_message, load_person_a_net_info
from brains.profiles import SpeedProfileStore


def test_person_a_silk_board_recording_integrates_with_person_b() -> None:
    root = Path(__file__).resolve().parent.parent.parent
    net_path = root / "data" / "recordings" / "net_info.json.gz"
    rec_path = root / "data" / "recordings" / "am_peak_seed1.jsonl.gz"
    assert net_path.exists() and rec_path.exists()

    net_info = load_person_a_net_info(net_path)
    assert len(net_info.segments) == 3440
    assert len(net_info.junctions) == 7

    ctx = WorldContext()
    ctx.ingest(net_info)

    profiles = SpeedProfileStore()
    for seg in net_info.segments:
        # AM peak profile (8:30 AM)
        profiles.set_profile(seg.segment_id, hour=8, mean_mps=seg.free_speed_mps * 0.7, std_mps=3.0)
    det = IncidentDetector(profiles=profiles)

    road_state_ticks = 0
    confirmed_incidents = 0
    with gzip.open(rec_path, "rt", encoding="utf-8") as f:
        for line in f:
            raw = json.loads(line)
            for msg in adapt_person_a_message(raw):
                ctx.ingest(msg)
                if isinstance(msg, RoadState):
                    road_state_ticks += 1
                    snap = ctx.snapshot(now_sim=msg.ts_sim)
                    for sid, st in msg.segments.items():
                        seg_info = snap.segments.get(sid)
                        free = seg_info.free_speed_mps if seg_info else 13.89
                        ev = det.update_segment(st, free, hour=8, now_sim=msg.ts_sim)
                        if ev is not None and ev.status.value == "CONFIRMED":
                            confirmed_incidents += 1

    assert road_state_ticks == 180
    assert ctx.health_events == []  # Zero unknown segment_ids!
    assert confirmed_incidents == 0  # Normal AM peak should not raise false confirmed crashes

    # Test Guard against a real Silk Board junction and a real school segment
    snap = ctx.snapshot()
    guard = SafetyGuard()
    real_jid = net_info.junctions[0].junction_id
    retime = Action(
        action_id="a-sb-1",
        kind=ActionKind.SIGNAL_RETIME,
        incident_id="inc-sb",
        ttl_s=120.0,
        params={"junction_id": real_jid, "green_deltas": {"p1": 5.0}},
    )
    v_retime = guard.check(ProposalOption(option_id="o1", actions=[retime]), snap)[0]
    assert v_retime.tier == Tier.AUTO_NOTIFY

    # School-zone diversion during 08:30 AM window on a real Silk Board school edge
    school_seg = next(s.segment_id for s in net_info.segments if s.is_school_zone)
    snap.sim_time_of_day_hhmm = "08:35"
    div_school = Action(
        action_id="a-sb-2",
        kind=ActionKind.DIVERSION,
        incident_id="inc-sb",
        ttl_s=300.0,
        params={"from_segment": net_info.segments[0].segment_id, "via_route": [school_seg], "share": 0.3, "classes": ["hgv"]},
    )
    v_div = guard.check(ProposalOption(option_id="o2", actions=[div_school]), snap)[0]
    assert v_div.tier == Tier.BLOCKED
    assert any(c.rule_id == "R08" and not c.passed for c in v_div.checks)

    # Verify Guard ExecCommand converts cleanly to Person A A6 Executor format
    from decision_contracts.messages import DecisionChoice, InterventionPlan
    from brains.person_a_adapter import to_person_a_exec_command_dict

    plan = InterventionPlan(
        source="coordinator",
        ts_sim=snap.taken_at_sim,
        ts_wall=1000.0,
        correlation_id="corr-sb",
        provenance="SIM",
        plan_id="pl-sb",
        incident_id="inc-sb",
        options=[ProposalOption(option_id="o1", actions=[retime])],
    )
    choice = DecisionChoice(
        source="chooser",
        ts_sim=snap.taken_at_sim,
        ts_wall=1000.0,
        correlation_id="corr-sb",
        provenance="SIM",
        plan_id="pl-sb",
        chosen_option_id="o1",
        confidence=0.95,
    )
    dec = guard.review(choice, plan, snap)
    cmds = guard.auto_commands(dec, snap)
    assert len(cmds) == 1
    a6_dict = to_person_a_exec_command_dict(cmds[0])
    assert a6_dict["source"] == "guard"
    assert a6_dict["op"] == "apply"
    assert a6_dict["action"]["kind"] == "SIGNAL_RETIME"


def test_person_a_a5_context_weather_and_guard_compatibility() -> None:
    """Verify A5 ContextRoad (surface=asphalt, blackspots), ContextRestriction (active), ObsWeather, segment-as-VMS, and phase index deltas."""
    root = Path(__file__).resolve().parent.parent.parent
    net_info = load_person_a_net_info(root / "data" / "recordings" / "net_info.json.gz")
    ctx = WorldContext()
    ctx.ingest(net_info)

    # Simulate A5 ContextRoad message with surface='asphalt' & blackspot_count=4 on 464465165#0
    seg_id = "464465165#0"
    ctx_road_raw = {
        "msg_id": "m-ctx-1",
        "type": "context.road",
        "source": "world",
        "ts_sim": 0.0,
        "provenance": "SYNTHETIC",
        "segments": {
            seg_id: {
                "width_m": 7.5,
                "lanes": 2,
                "surface": "asphalt",
                "lit": True,
                "one_way": False,
                "school_windows": [],
                "hgv_allowed": True,
                "blackspot_count": 4,
                "assumed_fields": [],
            }
        },
    }
    for msg in adapt_person_a_message(ctx_road_raw):
        ctx.ingest(msg)

    # Simulate A5 ObsWeather
    wx_raw = {
        "msg_id": "m-wx-1",
        "type": "obs.weather",
        "source": "world",
        "ts_sim": 120.0,
        "provenance": "SYNTHETIC",
        "rain_mm_h": 10.0,
        "visibility_m": 1000.0,
        "condition": "heavy_rain",
    }
    for msg in adapt_person_a_message(wx_raw):
        ctx.ingest(msg)

    snap = ctx.snapshot(now_sim=120.0)
    assert snap.segments[seg_id].surface == "asphalt"
    assert snap.segments[seg_id].blackspot_count == 4
    assert snap.weather is not None and snap.weather.condition == "heavy_rain"

    guard = SafetyGuard()
    # 1. R07 should accept 'asphalt' as paved!
    div = Action(
        action_id="a-asp",
        kind=ActionKind.DIVERSION,
        incident_id="inc-1",
        ttl_s=300.0,
        params={"from_segment": net_info.segments[0].segment_id, "via_route": [seg_id], "share": 0.3, "classes": ["hgv"]},
    )
    v_div = guard.check(ProposalOption(option_id="o1", actions=[div]), snap)[0]
    assert any(c.rule_id == "R07" and c.passed for c in v_div.checks)

    # 2. R14 should accept a segment_id as VMS sign_id (A6 convention)!
    vms = Action(
        action_id="a-vms-seg",
        kind=ActionKind.VMS_TEMPLATE,
        incident_id="inc-1",
        ttl_s=120.0,
        params={"sign_id": seg_id, "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}},
    )
    v_vms = guard.check(ProposalOption(option_id="o2", actions=[vms]), snap)[0]
    assert v_vms.tier == Tier.AUTO

    # 3. SIGNAL_RETIME with numeric phase index ("0") works with R01-R06!
    jid = net_info.junctions[0].junction_id
    retime_idx = Action(
        action_id="a-idx",
        kind=ActionKind.SIGNAL_RETIME,
        incident_id="inc-1",
        ttl_s=120.0,
        params={"junction_id": jid, "green_deltas": {"0": -5.0}},
    )
    v_sig = guard.check(ProposalOption(option_id="o3", actions=[retime_idx]), snap)[0]
    assert any(c.rule_id == "R01" and c.passed for c in v_sig.checks)

    # 4. A5 ContextRestriction active=True blocks R09; active=False clears it!
    r_on = {
        "msg_id": "m-r-1",
        "type": "context.restriction",
        "source": "world",
        "ts_sim": 130.0,
        "provenance": "SYNTHETIC",
        "segment_id": seg_id,
        "kind": "waterlogging",
        "from_s": 130.0,
        "to_s": 1000.0,
        "source_text": "scenario:w1",
        "active": True,
    }
    for msg in adapt_person_a_message(r_on):
        ctx.ingest(msg)
    snap_wet = ctx.snapshot(now_sim=135.0)
    v_wet = guard.check(ProposalOption(option_id="o4", actions=[div]), snap_wet)[0]
    assert v_wet.tier == Tier.BLOCKED

    r_off = {**r_on, "msg_id": "m-r-2", "ts_sim": 200.0, "active": False}
    for msg in adapt_person_a_message(r_off):
        ctx.ingest(msg)
    snap_dry = ctx.snapshot(now_sim=205.0)
    v_dry = guard.check(ProposalOption(option_id="o5", actions=[div]), snap_dry)[0]
    assert any(c.rule_id == "R09" and c.passed for c in v_dry.checks)


def test_person_a_a7_evaluator_and_scorecard_integration() -> None:
    """Verify Person B Chooser + Scorecard + Guard handle Person A A7 EvalResult shapes (including ev_eta_s=None, int disruption, delta equity, timeout)."""
    import asyncio
    from decision_contracts.interfaces import Snapshot
    from decision_contracts.messages import JunctionInfo, PhaseInfo
    from guard.config import GuardConfig
    from brains.chooser import Chooser
    from brains.person_a_adapter import PersonAEvaluatorAdapter

    class _MockA7Evaluator:
        """Mimics world.evaluator.Evaluator.evaluate_plan exact return shapes."""

        async def evaluate_plan(self, plan_id, options, horizon_s=600, timeout_s=8.0):
            return [
                {
                    "msg_id": "e-dn",
                    "type": "eval.result",
                    "source": "world",
                    "ts_sim": 120.0,
                    "ts_wall": 1000.0,
                    "correlation_id": None,
                    "provenance": "SIM",
                    "plan_id": plan_id,
                    "option_id": "do_nothing",
                    "status": "ok",
                    "horizon_s": float(horizon_s),
                    "delay_s": 4000.0,
                    "queue_veh": 18,
                    "conflicts": 8,
                    "ev_eta_s": None,
                    "disruption": 0,
                    "equity": 0.0,
                    "detail": "",
                },
                {
                    "msg_id": "e-1",
                    "type": "eval.result",
                    "source": "world",
                    "ts_sim": 120.0,
                    "ts_wall": 1000.0,
                    "correlation_id": None,
                    "provenance": "SIM",
                    "plan_id": plan_id,
                    "option_id": "opt-good",
                    "status": "ok",
                    "horizon_s": float(horizon_s),
                    "delay_s": 2500.0,
                    "queue_veh": 10,
                    "conflicts": 4,
                    "ev_eta_s": None,
                    "disruption": 20,
                    "equity": 100.0,
                    "detail": "",
                },
                {
                    "msg_id": "e-to",
                    "type": "eval.result",
                    "source": "world",
                    "ts_sim": 120.0,
                    "ts_wall": 1000.0,
                    "correlation_id": None,
                    "provenance": "SIM",
                    "plan_id": plan_id,
                    "option_id": "opt-timeout",
                    "status": "timeout",
                    "horizon_s": float(horizon_s),
                    "delay_s": None,
                    "queue_veh": None,
                    "conflicts": None,
                    "ev_eta_s": None,
                    "disruption": None,
                    "equity": None,
                    "detail": "over 8 s",
                },
            ]

    snap = Snapshot(
        taken_at_sim=120.0,
        taken_at_wall=1000.0,
        junctions={
            "J1": JunctionInfo(
                junction_id="J1",
                phases=[PhaseInfo(phase_id="p1", green_s=30.0, yellow_s=3.0, all_red_s=2.0)],
            )
        },
        road_state=RoadState(
            source="world",
            ts_sim=120.0,
            ts_wall=1000.0,
            correlation_id="c",
            provenance="SIM",
            junctions={"J1": {"junction_id": "J1", "phase": "p1", "elapsed_s": 5.0, "current_cycle": 5}},
        ),
    )
    a_good = Action(action_id="a1", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": 5.0}})
    a_to = Action(action_id="a2", kind=ActionKind.SIGNAL_RETIME, incident_id="inc-1", ttl_s=120.0, params={"junction_id": "J1", "green_deltas": {"p1": 8.0}})

    from decision_contracts.messages import InterventionPlan

    plan = InterventionPlan(
        source="coordinator",
        ts_sim=120.0,
        ts_wall=1000.0,
        correlation_id="c-a7",
        provenance="SIM",
        plan_id="pl-a7",
        incident_id="inc-1",
        options=[
            ProposalOption(option_id="opt-good", actions=[a_good]),
            ProposalOption(option_id="opt-timeout", actions=[a_to]),
        ],
    )

    guard = SafetyGuard(config=GuardConfig(eval_required=True))
    adapter = PersonAEvaluatorAdapter(_MockA7Evaluator())
    res = asyncio.run(Chooser(guard, adapter).choose(plan, snap, confidence=0.95))

    assert res.choice.chosen_option_id == "opt-good"
    assert res.guarded.verdicts[0].tier == Tier.AUTO_NOTIFY

    # And if the timeout option is pushed into Guard.review with eval_required=True, it cannot be AUTO
    dec_to = guard.review(res.choice.model_copy(update={"chosen_option_id": "opt-timeout"}), plan, snap, option_evaluated=False)
    assert dec_to.verdicts[0].tier == Tier.APPROVE


def test_person_a_profiles_outcomes_twin_and_whatif_integration() -> None:
    """Verify A10 profiles.csv.gz, OutcomeMeasure, A11 TwinKpi, and X2 WhatIf Guard callback."""
    from decision_contracts.messages import JunctionInfo, PhaseInfo, TwinKpi
    from brains.person_a_adapter import adapt_person_a_message, whatif_guard_check
    from brains.profiles import SpeedProfileStore

    root = Path(__file__).resolve().parent.parent.parent
    profiles_path = root / "data" / "profiles.csv.gz"
    assert profiles_path.exists()

    store = SpeedProfileStore()
    count = store.load_from_person_a_csv(profiles_path)
    assert count == 3440 * 24  # 82,560 segment-hour profiles loaded

    # Guard against 0-sample / 0-std entries (z_score returns None for 0 samples, never divides by zero)
    assert store.z_score("nonexistent", 8, 5.0) is None
    for (sid, hr), prof in list(store._profiles.items())[:200]:
        z = store.z_score(sid, hr, prof.mean_mps)
        assert z is None or z == 0.0

    # OutcomeMeasure & TwinKpi message adaptation
    om_list = adapt_person_a_message(
        {
            "msg_id": "m-om-1",
            "type": "outcome.measure",
            "source": "world",
            "ts_sim": 300.0,
            "ts_wall": 1000.0,
            "provenance": "SIM",
            "decision_id": "dec-1",
            "before": {"speed_mps": 3.0},
            "after": {"speed_mps": 8.0},
            "predicted": {"delay_s": 2000.0},
            "verdict": "better",
            "window_s": 180.0,
            "confounded": False,
        }
    )
    assert len(om_list) == 1 and om_list[0].window_s == 180.0 and om_list[0].verdict == "better"

    tk_list = adapt_person_a_message(
        {
            "msg_id": "m-tk-1",
            "type": "twin.kpi",
            "source": "world",
            "ts_sim": 305.0,
            "ts_wall": 1005.0,
            "provenance": "SIM",
            "label": "live, same seed",
            "live": {"delay_s": 120.0},
            "twin": {"delay_s": 240.0},
        }
    )
    assert len(tk_list) == 1 and isinstance(tk_list[0], TwinKpi)

    # X2 WhatIf callback integration against Guard
    snap = Snapshot(
        taken_at_sim=120.0,
        taken_at_wall=1000.0,
        junctions={
            "J1": JunctionInfo(
                junction_id="J1",
                phases=[PhaseInfo(phase_id="p1", green_s=25.0, yellow_s=3.0, all_red_s=2.0)],
            )
        },
        road_state=RoadState(
            source="world",
            ts_sim=120.0,
            ts_wall=1000.0,
            correlation_id="c",
            provenance="SIM",
            junctions={"J1": {"junction_id": "J1", "phase": "p1", "elapsed_s": 5.0, "current_cycle": 5}},
        ),
    )
    guard = SafetyGuard()
    check_fn = whatif_guard_check(guard, snap)

    # Illegal action -> tier == "BLOCKED" (string expected by world.whatif.WhatIf!)
    bad_v = check_fn(
        {
            "option_id": "whatif",
            "actions": [
                {
                    "action_id": "a-bad",
                    "kind": "SIGNAL_RETIME",
                    "ttl_s": 120.0,
                    "params": {"junction_id": "J1", "green_deltas": {"p1": -20.0}},
                }
            ],
        }
    )
    assert bad_v[0]["tier"] == "BLOCKED"

    # Legal action -> tier == "AUTO_NOTIFY", all checks passed
    good_v = check_fn(
        {
            "option_id": "whatif",
            "actions": [
                {
                    "action_id": "a-ok",
                    "kind": "SIGNAL_RETIME",
                    "ttl_s": 120.0,
                    "params": {"junction_id": "J1", "green_deltas": {"p1": 5.0}},
                }
            ],
        }
    )
    assert good_v[0]["tier"] == "AUTO_NOTIFY"
    assert all(c["passed"] for c in good_v[0]["checks"])
