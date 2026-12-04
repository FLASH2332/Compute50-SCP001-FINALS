"""Adapter converting Person A's world.messages / Silk Board recordings into Person B contracts."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from decision_contracts.messages import (
    Action,
    ActionKind,
    ContextRestriction,
    ContextRoad,
    EvalResult,
    ExecCommand,
    ExecResult,
    JunctionInfo,
    JunctionState,
    NetInfo,
    ObsAdvisory,
    ObsEmergency,
    ObsWeather,
    OutcomeMeasure,
    PhaseInfo,
    ProposalOption,
    Provenance,
    RoadState,
    SafetyConflicts,
    SegmentInfo,
    SegmentState,
    SystemHealth,
    TwinKpi,
)


def _parse_sumo_phases(raw_phases: list[dict[str, Any]]) -> list[PhaseInfo]:
    """Group SUMO green/yellow/all-red phase sequence into PhaseInfo objects."""
    parsed: list[PhaseInfo] = []
    idx = 0
    p_num = 1
    while idx < len(raw_phases):
        ph = raw_phases[idx]
        state = str(ph.get("state", ""))
        dur = float(ph.get("duration_s", 0.0))
        if "G" in state or "g" in state:
            green_s = dur
            yellow_s = 3.0
            all_red_s = 2.0
            # Combine consecutive green sub-phases, then read yellow and all-red
            j = idx + 1
            while j < len(raw_phases):
                st2 = str(raw_phases[j].get("state", ""))
                d2 = float(raw_phases[j].get("duration_s", 0.0))
                if ("G" in st2 or "g" in st2) and "y" not in st2.lower():
                    green_s += d2
                    j += 1
                elif "y" in st2.lower() and "g" not in st2.lower():
                    yellow_s = d2
                    j += 1
                elif set(st2) <= {"r", "R"} and st2:
                    all_red_s = d2
                    j += 1
                    break
                else:
                    break
            parsed.append(
                PhaseInfo(
                    phase_id=f"p{p_num}",
                    green_s=green_s,
                    yellow_s=yellow_s,
                    all_red_s=all_red_s,
                )
            )
            p_num += 1
            idx = j if j > idx + 1 else idx + 1
        else:
            idx += 1
    return parsed


def load_person_a_net_info(path: str | Path) -> NetInfo:
    """Load Person A's `net_info.json.gz` into a contracts `NetInfo`."""
    with gzip.open(Path(path), "rt", encoding="utf-8") as f:
        raw = json.load(f)

    schools = set(raw.get("schools", []))
    segments: list[SegmentInfo] = []
    for seg_id, s in raw.get("segments", {}).items():
        segments.append(
            SegmentInfo(
                segment_id=seg_id,
                length_m=float(s.get("length_m", 100.0)),
                free_speed_mps=float(s.get("free_speed_mps", 13.89)),
                geometry=s.get("shape", []),
                lanes=int(s.get("lanes", 1)),
                width_m=float(s.get("width_m", 3.2)),
                one_way=bool(s.get("one_way", False)),
                is_school_zone=seg_id in schools,
                assumed_fields=list(s.get("assumed_fields", [])),
            )
        )

    junctions: list[JunctionInfo] = []
    for jid, j in raw.get("junctions", {}).items():
        phases = _parse_sumo_phases(j.get("phases", []))
        crossings = [float(c.get("width_m", 4.0)) for c in j.get("crossings", [])]
        cycle_s = sum(p.green_s + p.yellow_s + p.all_red_s for p in phases) or 90.0
        junctions.append(
            JunctionInfo(
                junction_id=jid,
                phases=phases,
                crossing_widths_m=crossings,
                cycle_s=cycle_s,
            )
        )

    return NetInfo(
        source="world",
        ts_sim=0.0,
        ts_wall=0.0,
        correlation_id="net-init",
        provenance=Provenance.SIM,
        segments=segments,
        junctions=junctions,
        cameras=list(raw.get("cameras", [])),
    )


def adapt_person_a_message(raw: dict[str, Any] | Any) -> list[Any]:
    """Convert one message (dict or world.messages model) from Person A into contract messages."""
    if not isinstance(raw, dict) and hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    mtype = raw.get("type")
    ts_sim = float(raw.get("ts_sim", 0.0))
    ts_wall = float(raw.get("ts_wall", 0.0))
    corr = raw.get("correlation_id") or "world"
    prov = Provenance(raw.get("provenance", "SIM"))

    if mtype == "road.state":
        segs: dict[str, SegmentState] = {}
        for sid, s in raw.get("segments", {}).items():
            if s.get("speed_mps") is None:
                continue  # No healthy source covers this segment
            segs[sid] = SegmentState(
                segment_id=sid,
                speed_mps=float(s["speed_mps"]),
                density=float(s.get("density") or 0.0),
                queue_veh=float(s.get("queue_veh") or 0.0),
                occupancy=float(s.get("occupancy") or 0.0),
                los=s.get("los") or "A",
                quality=float(s.get("quality", 0.0)),
                last_update=float(s.get("last_update", ts_sim)),
                flow_vph=float(s.get("flow_veh_h") or 0.0),
            )
        juncs: dict[str, JunctionState] = {}
        for jid, j in raw.get("junctions", {}).items():
            juncs[jid] = JunctionState(
                junction_id=jid,
                phase=str(j.get("phase", 0)),
                elapsed_s=float(j.get("elapsed_s", 0.0)),
                approach_queues={
                    k: float(v) for k, v in j.get("approach_queues", {}).items()
                },
            )
        return [
            RoadState(
                msg_id=raw["msg_id"],
                source=raw.get("source", "world"),
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr,
                provenance=prov,
                segments=segs,
                junctions=juncs,
            )
        ]

    if mtype == "system.health":
        return [
            SystemHealth(
                msg_id=raw["msg_id"],
                source=raw.get("source", "world"),
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr,
                provenance=prov,
                module=raw.get("module", "world"),
                status=raw.get("status", "ok"),
                detail=raw.get("detail", ""),
            )
        ]

    if mtype == "safety.conflicts":
        out = []
        for seg in raw.get("segments", []):
            out.append(
                SafetyConflicts(
                    source=raw.get("source", "world"),
                    ts_sim=ts_sim,
                    ts_wall=ts_wall,
                    correlation_id=corr,
                    provenance=prov,
                    segment_id=seg["segment_id"],
                    ttc_min_s=float(seg["ttc_min_s"])
                    if seg.get("ttc_min_s") is not None
                    else 99.0,
                    pet_min_s=float(seg["pet_min_s"])
                    if seg.get("pet_min_s") is not None
                    else 99.0,
                    conflict_count=int(seg.get("conflict_count", 0)),
                )
            )
        return out

    if mtype == "obs.emergency":
        pos = raw.get("position", "")
        pos_str = f"{pos[0]},{pos[1]}" if isinstance(pos, (list, tuple)) else str(pos)
        return [
            ObsEmergency(
                msg_id=raw["msg_id"],
                source=raw.get("source", "world"),
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr,
                provenance=prov,
                vehicle_id=raw["vehicle_id"],
                kind=raw["kind"],
                position=pos_str,
                destination=raw["destination"],
                priority=int(raw.get("priority", 1)),
            )
        ]

    if mtype == "obs.weather":
        return [
            ObsWeather(
                msg_id=raw["msg_id"],
                source=raw.get("source", "world"),
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr,
                provenance=prov,
                rain_mm_h=float(raw.get("rain_mm_h", 0.0)),
                visibility_m=float(raw.get("visibility_m", 10000.0)),
                condition=raw.get("condition", "clear"),
            )
        ]

    if mtype == "context.road":
        out = []
        for sid, rc in raw.get("segments", {}).items():
            out.append(
                ContextRoad(
                    source=raw.get("source", "world"),
                    ts_sim=ts_sim,
                    ts_wall=ts_wall,
                    correlation_id=corr,
                    provenance=prov,
                    segment_id=sid,
                    width_m=float(rc["width_m"]),
                    lanes=int(rc["lanes"]),
                    surface=str(rc["surface"]),
                    lit=bool(rc["lit"]),
                    one_way=bool(rc["one_way"]),
                    school_windows=[tuple(w) for w in rc.get("school_windows", [])],
                    hgv_allowed=bool(rc["hgv_allowed"]),
                    blackspot_count=int(rc.get("blackspot_count", 0)),
                    assumed_fields=list(rc.get("assumed_fields", [])),
                )
            )
        return out

    if mtype == "context.restriction":
        active = bool(raw.get("active", True))
        to_ts = float(raw.get("to_s", ts_sim)) if active else ts_sim
        return [
            ContextRestriction(
                msg_id=raw["msg_id"],
                source=raw.get("source", "world"),
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr,
                provenance=prov,
                restriction_id=f"{raw['segment_id']}:{raw['kind']}:{raw.get('from_s', 0)}",
                segment_id=raw["segment_id"],
                kind=raw["kind"],
                from_ts=float(raw.get("from_s", 0.0)),
                to_ts=to_ts,
                source_name=str(raw.get("source_text", "world")),
            )
        ]

    if mtype == "obs.advisory":
        return [
            ObsAdvisory(
                msg_id=raw["msg_id"],
                source=raw.get("source", "report_parser"),
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr,
                provenance=prov,
                segment_id=raw["segment_id"],
                restriction_kind=raw["kind"],
                from_ts=float(raw.get("from_s", 0.0)),
                to_ts=float(raw.get("to_s", ts_sim)),
                source_text=str(raw.get("source_text", "")),
            )
        ]

    if mtype == "eval.result":
        return [
            EvalResult(
                msg_id=raw["msg_id"],
                source=raw.get("source", "evaluator"),
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr or raw.get("plan_id", "eval"),
                provenance=prov,
                plan_id=raw["plan_id"],
                option_id=raw["option_id"],
                status=raw["status"],
                horizon_s=float(raw.get("horizon_s", 600.0)),
                delay_s=raw.get("delay_s"),
                queue_veh=raw.get("queue_veh"),
                conflicts=raw.get("conflicts"),
                ev_eta_s=raw.get("ev_eta_s"),
                disruption=raw.get("disruption"),
                equity=raw.get("equity"),
                detail=str(raw.get("detail", "")),
            )
        ]

    if mtype == "exec.result":
        # Person A's executor publishes as source "world" and adds decision_id, which the
        # strict contract ExecResult does not carry; map it so Person B sees applied/failed.
        kwargs: dict[str, Any] = {}
        if raw.get("msg_id"):
            kwargs["msg_id"] = raw["msg_id"]
        return [
            ExecResult(
                **kwargs,
                source="executor",
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr,
                provenance=prov,
                action_id=raw["action_id"],
                status=raw["status"],
                detail=str(raw.get("detail", "")),
            )
        ]

    if mtype == "outcome.measure":
        return [
            OutcomeMeasure(
                msg_id=raw["msg_id"],
                source=raw.get("source", "world"),
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr,
                provenance=prov,
                decision_id=raw["decision_id"],
                before={k: float(v) for k, v in raw.get("before", {}).items()},
                after={k: float(v) for k, v in raw.get("after", {}).items()},
                predicted={k: float(v) for k, v in raw.get("predicted", {}).items()},
                verdict=raw["verdict"],
                window_s=float(raw.get("window_s", 180.0)),
                confounded=bool(raw.get("confounded", False)),
            )
        ]

    if mtype == "twin.kpi":
        return [
            TwinKpi(
                msg_id=raw["msg_id"],
                source=raw.get("source", "world"),
                ts_sim=ts_sim,
                ts_wall=ts_wall,
                correlation_id=corr,
                provenance=prov,
                label=raw["label"],
                live={k: float(v) for k, v in raw.get("live", {}).items()},
                twin={k: float(v) for k, v in raw.get("twin", {}).items()},
            )
        ]

    return []


def to_person_a_exec_command_dict(cmd: ExecCommand) -> dict[str, Any]:
    """Convert Person B Guard `ExecCommand` into Person A's `world.messages.ExecCommand` dict."""
    if cmd.authorised_by == "operator" and cmd.operator_id:
        auth = f"operator:{cmd.operator_id}"
    elif cmd.authorised_by == "timeout fallback":
        auth = "timeout_fallback"
    elif cmd.authorised_by == "standing approval":
        auth = "standing:active"
    else:
        auth = "auto"

    return {
        "msg_id": cmd.msg_id,
        "type": "exec.command",
        "schema_version": cmd.schema_version,
        "source": cmd.source,  # always "guard"
        "ts_sim": cmd.ts_sim,
        "ts_wall": cmd.ts_wall,
        "correlation_id": cmd.correlation_id,
        "provenance": cmd.provenance.value,
        "decision_id": cmd.decision_id,
        "action": {
            "kind": cmd.action.kind.value,
            "action_id": cmd.action.action_id,
            "ttl_s": cmd.action.ttl_s,
            "incident_id": cmd.action.incident_id,
            "params": dict(cmd.action.params),
        },
        "authorised_by": auth,
        "op": cmd.op,
        "expires_at_sim": cmd.expires_at_sim,
    }


class PersonAEvaluatorAdapter:
    """Wraps Person A's `world.evaluator.Evaluator` to satisfy Person B's `Evaluator` + batch `evaluate_plan`."""

    def __init__(self, a_evaluator: Any) -> None:
        self._a = a_evaluator

    @staticmethod
    def _to_a_option(opt: ProposalOption) -> dict[str, Any]:
        return {
            "option_id": opt.option_id,
            "actions": [
                {
                    "kind": a.kind.value,
                    "action_id": a.action_id,
                    "ttl_s": a.ttl_s,
                    "incident_id": a.incident_id,
                    "params": dict(a.params),
                }
                for a in opt.actions
            ],
        }

    async def evaluate(
        self,
        plan_id: str,
        option: ProposalOption,
        horizon_s: int,
        timeout_s: float,
    ) -> EvalResult:
        raw = await self._a.evaluate(
            plan_id, self._to_a_option(option), horizon_s=horizon_s, timeout_s=timeout_s
        )
        converted = adapt_person_a_message(raw)
        if converted:
            return converted[0]
        raise RuntimeError("Unexpected EvalResult from Person A Evaluator")

    async def evaluate_plan(
        self,
        plan_id: str,
        options: list[ProposalOption],
        horizon_s: int,
        timeout_s: float,
    ) -> list[EvalResult]:
        raw_list = await self._a.evaluate_plan(
            plan_id,
            [self._to_a_option(o) for o in options],
            horizon_s=horizon_s,
            timeout_s=timeout_s,
        )
        results: list[EvalResult] = []
        for raw in raw_list:
            converted = adapt_person_a_message(raw)
            if converted:
                results.append(converted[0])
        return results


def whatif_guard_check(guard: Any, snapshot: Any) -> Any:
    """Return a `check(option)` callback matching `world.whatif.WhatIf`'s exact verdict shape.

    `snapshot` may be a Snapshot or a zero-argument callable returning the current one (for
    example `context.snapshot`). Pass the callable for a long-lived WhatIf, so every check
    uses the current world, not the one from when the callback was made.
    """

    def _check(option: dict[str, Any] | ProposalOption) -> list[dict[str, Any]]:
        if isinstance(option, ProposalOption):
            prop_opt = option
        else:
            actions: list[Action] = []
            for raw_a in option.get("actions", []):
                a = raw_a if isinstance(raw_a, dict) else raw_a.model_dump()
                actions.append(
                    Action(
                        action_id=str(a["action_id"]),
                        kind=ActionKind(str(a["kind"])),
                        incident_id=str(a.get("incident_id") or "whatif"),
                        ttl_s=float(a["ttl_s"]),
                        params=dict(a.get("params", {})),
                    )
                )
            prop_opt = ProposalOption(
                option_id=str(option.get("option_id", "whatif")), actions=actions
            )

        snap = snapshot() if callable(snapshot) else snapshot
        verdicts = guard.check(prop_opt, snap)
        return [
            {
                "action_id": v.action_id,
                "tier": v.tier.name,  # WhatIf expects string e.g. "BLOCKED"
                "checks": [c.model_dump() for c in v.checks],
            }
            for v in verdicts
        ]

    return _check
