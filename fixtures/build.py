"""Deterministic generator for fixtures/*.jsonl and fixtures/net_small.json.

Run: uv run python fixtures/build.py
Baseline road.state values come from data/recordings/am_peak_seed1.jsonl.gz and are edited
(speed down, occupancy up) on real segment ids. Everything else is hand-built with fixed ids.
"""

import copy
import gzip
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent
WALL0 = 1764835200

with gzip.open(ROOT / "data/recordings/net_info.json.gz", "rt", encoding="utf-8") as fh:
    NET = json.load(fh)
with gzip.open(ROOT / "data/recordings/am_peak_seed1.jsonl.gz", "rt", encoding="utf-8") as fh:
    REC = next(m for m in map(json.loads, fh) if m["type"] == "road.state")

# Real ids. SEG_A (Sarjapura Road, 2 lanes, 205 m) carries the crash between J3 and J4;
# SEG_B (Madiwala Sarjapura Road, 2 lanes, 173 m) is the diversion path.
SEG_A = "1411121774#3"
SEG_B = "239438610#8"
SEG_SCHOOL = "457214835#9"  # Sarjapura Road, ~95 m from a junction, listed near schools
SEG_HOSP = "631197284#3"  # Sarjapura Road, ~18 m from a junction, hospital segment
J3 = "cluster_13058420509_2571434008_308915752_6137597661"
J4 = "cluster_11809900885_11809900886_1837005138_260911861_#1more"
FIX_SEGS = [SEG_A, SEG_B, SEG_SCHOOL, SEG_HOSP]
T_AM, T_PM = 30600, 54000  # 08:30 (school window), 15:00 (school window)


def _hash(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Fx:
    def __init__(self, scn, t0):
        self.scn, self.t, self.n, self.lines = scn, float(t0), 0, []

    def emit(self, type, source, dt=1.0, cid="auto", **fields):
        self.t += dt
        self.n += 1
        self.lines.append({
            "msg_id": f"{self.scn}-{self.n:03d}", "type": type, "schema_version": 1, "source": source,
            "ts_sim": self.t, "ts_wall": WALL0 + self.t,
            "correlation_id": f"inc-{self.scn}-1" if cid == "auto" else cid,
            "provenance": "SIM", **fields})

    def road(self, edits=None, dt=5.0):
        segs = {s: copy.deepcopy(REC["segments"][s]) for s in FIX_SEGS}
        for s, e in (edits or {}).items():
            segs[s].update(e)
        for s in segs.values():
            s["last_update"] = self.t + dt
        self.emit("road.state", "world", dt, cid=None, segments=segs, junctions=copy.deepcopy(REC["junctions"]))

    def incident(self, status, evidence, conf, kind="crash", seg=SEG_A, dt=2.0):
        self.emit("event.incident", "brains.incident", dt, incident_id=f"inc-{self.scn}-1", kind=kind,
                  segment_id=seg, status=status, confidence=conf, evidence=evidence)

    def act(self, key, kind, params, ttl_s=300.0):
        return {"kind": kind, "action_id": f"act-{self.scn}-{key}", "ttl_s": ttl_s,
                "incident_id": f"inc-{self.scn}-1", "params": params}

    def proposal(self, key, agent, prio, actions, safe, urgency, source=None, codes=("INCIDENT",), dt=1.0):
        self.emit("intervention.proposal", source or f"brains.{agent}", dt, proposal_id=f"prop-{self.scn}-{key}",
                  incident_id=f"inc-{self.scn}-1", agent=agent, priority_class=prio, area="corridor",
                  actions=actions, reason_codes=list(codes), urgency=urgency,
                  safe_subset=[a["action_id"] for a in actions if a["action_id"] in safe])

    @property
    def plan_id(self):
        # The real Coordinator publishes the plan; these are the ids it produces (tests/c/test_fixture_plans.py).
        return f"plan-inc-{self.scn}-1-1"

    def option(self, name, actions):
        """An option of the Coordinator's plan: name is full, conservative, alt_route or llm1."""
        return {"option_id": f"{self.plan_id}-{name}", "actions": actions}

    def plan_window(self, dt=5.0):
        self.road(dt=dt)  # a sensor tick after the 5 s window makes the Coordinator publish its plan

    def eval(self, option, delay_s, queue_veh, ev_eta_s=None, disruption=0.2, equity=0.8, dt=1.0):
        self.emit("eval.result", "brains.evaluator", dt, plan_id=self.plan_id, option_id=option["option_id"],
                  status="ok", horizon_s=600.0, delay_s=delay_s, queue_veh=queue_veh, conflicts=0,
                  ev_eta_s=ev_eta_s, disruption=disruption, equity=equity)

    def choice(self, chosen, scores, dt=1.0):
        self.emit("decision.choice", "brains.evaluator", dt, plan_id=self.plan_id,
                  chosen_option_id=chosen["option_id"], scores=scores,
                  weights={"safety": 0.4, "delay": 0.25, "emergency": 0.15, "disruption": 0.1, "equity": 0.1})

    def guarded(self, option, items, confidence, timeout_s, fallback, urgency, dt=1.0):
        self.emit("decision.guarded", "guard", dt, decision_id=f"dec-{self.scn}-1", plan_id=self.plan_id,
                  option_id=option["option_id"], incident_id=f"inc-{self.scn}-1",
                  actions=[{"action": a, "tier": t, "checks": c} for a, t, c in items],
                  confidence=confidence, timeout_s=timeout_s, fallback_action_ids=[a["action_id"] for a in fallback],
                  expires_at_sim=self.t + 600.0, urgency=urgency)

    def command(self, action, by, dt=1.0):
        self.emit("exec.command", "guard", dt, decision_id=f"dec-{self.scn}-1", action=action,
                  authorised_by=by, op="apply", expires_at_sim=self.t + action["ttl_s"])

    def result(self, action, status="applied", detail="", dt=1.0):
        self.emit("exec.result", "world.executor", dt, action_id=action["action_id"],
                  decision_id=f"dec-{self.scn}-1", status=status, detail=detail)

    def text(self):
        return "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in self.lines)


def chk(rule, passed=True, margin=1.0, detail=""):
    return {"rule_id": rule, "passed": passed, "margin": margin, "detail": detail}


OK = [chk("R01", True, 20.0, "min green kept"), chk("R02", True, 5.0, "pedestrian clearance kept")]
CRASH = {SEG_A: {"speed_mps": 1.1, "occupancy": 0.82, "queue_veh": 14, "los": "F", "density": 120.0}}
EVID_LOOP = {"source_type": "loop", "ref": f"loop-{SEG_A}", "strength": 0.6, "stale": False}
EVID_CAM = {"source_type": "camera", "ref": "cam-sim-1", "strength": 0.9, "stale": False}


def crash_incident(f, with_camera=True):
    f.road()
    f.road(CRASH)
    f.incident("SUSPECTED", [EVID_LOOP], 0.55)
    f.incident("CONFIRMED", [EVID_LOOP, EVID_CAM] if with_camera else [EVID_LOOP], 0.9, dt=10.0)


def s02(scn="S02", llm_down=False):
    f = Fx(scn, T_AM)
    if llm_down:
        f.emit("system.health", "coordinator", 0.0, cid=None, module="llm", status="down", detail="llm off")
    crash_incident(f)
    vms = f.act("vms", "VMS_TEMPLATE", {"sign_id": SEG_B, "template_id": "INCIDENT_AHEAD", "slots": {"delay_min": 8}})
    retime = f.act("retime", "SIGNAL_RETIME", {"junction_id": J3, "green_deltas": {"0": 10, "4": -10}, "duration_s": 300})
    divert = f.act("divert", "DIVERSION", {"from_segment": SEG_A, "via": [SEG_B], "share": 0.3,
                                           "classes": ["car", "two_wheeler"], "until": f.t + 900})
    f.proposal("signal", "signal", "incident", [retime], {retime["action_id"]}, 0.6)
    f.proposal("routing", "routing", "incident", [divert], set(), 0.7)
    f.proposal("info", "info", "flow", [vms], {vms["action_id"]}, 0.3)
    full = f.option("full", [vms, retime, divert])
    cons = f.option("conservative", [vms, retime])
    f.plan_window()
    f.eval(full, 95.0, 6, disruption=0.4)
    f.eval(cons, 140.0, 9, disruption=0.1)
    bd = lambda s, d, e, di, eq: {"safety": s, "delay": d, "emergency": e, "disruption": di, "equity": eq}
    f.choice(full, {full["option_id"]: {"total": 0.78, "breakdown": bd(0.8, 0.8, 0.7, 0.6, 0.8), "blocked_by": []},
                    cons["option_id"]: {"total": 0.64, "breakdown": bd(0.8, 0.5, 0.7, 0.9, 0.8), "blocked_by": []}})
    f.guarded(full, [(vms, "AUTO", OK), (retime, "AUTO_NOTIFY", OK),
                     (divert, "APPROVE", OK + [chk("R08", True, 120.0, "no school zone on path")])],
              0.82, 120.0, [vms, retime], 0.7)
    for a, by in ((vms, "auto"), (retime, "auto")):
        f.command(a, by)
        f.result(a)
    f.emit("outcome.measure", "world", 300.0, decision_id=f"dec-{scn}-1",
           before={"mean_speed_mps": 1.1, "queue_veh": 14}, after={"mean_speed_mps": 6.4, "queue_veh": 5},
           predicted={"mean_speed_mps": 5.8, "queue_veh": 6}, verdict="improved")
    return f.text()


def s03():
    f = Fx("S03", T_AM)
    f.road()
    f.emit("obs.report", "bot", 5.0, report_id="rep-S03-1", raw_text="bridge collapsed near Sarjapura Road",
           reporter_hash=_hash("fixture-sender-1"), channel="fixture")
    f.emit("obs.parsed_report", "coordinator.reports", 1.0, report_id="rep-S03-1", claim="hazard", segment_id=SEG_A,
           severity="high", parse_confidence=0.4, duplicate_of=None, suspicious=False, question=None, parser="keyword")
    f.incident("SUSPECTED", [{"source_type": "report", "ref": "rep-S03-1", "strength": 0.2, "stale": False}], 0.2,
               kind="hazard", dt=1.0)
    f.road(dt=10.0)  # sensors stay normal
    return f.text()


def s05():
    f = Fx("S05", T_AM)
    f.road()
    f.emit("obs.emergency", "world", 5.0, cid="inc-S05-1", vehicle_id="amb-S05-1", kind="ambulance",
           position=[NET["junctions"][J3]["lon"], NET["junctions"][J3]["lat"]], destination=SEG_HOSP, priority=1)
    corr = f.act("corridor", "GREEN_CORRIDOR", {"vehicle_id": "amb-S05-1", "junction_ids": [J3, J4], "max_hold_s": 30},
                 ttl_s=120.0)
    retime = f.act("retime", "SIGNAL_RETIME", {"junction_id": J3, "green_deltas": {"0": 5}, "duration_s": 120})
    f.proposal("corridor", "emergency", "emergency", [corr], {corr["action_id"]}, 0.95, codes=("EV_ETA",))
    f.proposal("flow", "signal", "flow", [retime], set(), 0.4, codes=("FLOW",))
    opt = f.option("full", [corr])
    f.plan_window()
    f.eval(opt, 20.0, 3, ev_eta_s=95.0, disruption=0.3)
    f.choice(opt, {opt["option_id"]: {"total": 0.9, "blocked_by": [],
                                      "breakdown": {"safety": 0.9, "delay": 0.7, "emergency": 1.0,
                                                    "disruption": 0.7, "equity": 0.8}}})
    f.guarded(opt, [(corr, "APPROVE", OK)], 0.9, 30.0, [], 0.95)  # fast-track: 30 s wall timeout
    return f.text()


def s07():
    f = Fx("S07", T_PM)
    f.road()
    f.road(CRASH)
    f.incident("CONFIRMED", [EVID_LOOP, EVID_CAM], 0.9)
    school = f.act("div-school", "DIVERSION", {"from_segment": SEG_A, "via": [SEG_SCHOOL], "share": 0.4,
                                               "classes": ["car"], "until": f.t + 900})
    alt = f.act("div-alt", "DIVERSION", {"from_segment": SEG_A, "via": [SEG_B], "share": 0.4,
                                         "classes": ["car"], "until": f.t + 900})
    f.proposal("routing", "routing", "incident", [school], set(), 0.8)
    f.proposal("routing-alt", "routing", "incident", [alt], set(), 0.6)
    o1 = f.option("full", [school])
    o2 = f.option("alt_route", [alt])
    f.plan_window()
    f.eval(o1, 80.0, 5, disruption=0.5)
    f.eval(o2, 105.0, 7, disruption=0.3)
    bd = {"safety": 0.0, "delay": 0.8, "emergency": 0.7, "disruption": 0.5, "equity": 0.8}
    f.choice(o2, {o1["option_id"]: {"total": 0.0, "breakdown": bd, "blocked_by": ["R08"]},
                  o2["option_id"]: {"total": 0.7, "breakdown": {**bd, "safety": 0.8}, "blocked_by": []}})
    f.guarded(o2, [(alt, "APPROVE", OK + [chk("R08", True, 150.0, "path clear of school zone")])],
              0.78, 120.0, [], 0.7)
    return f.text()


def s15():
    f = Fx("S15", T_AM)
    f.emit("obs.advisory", "api", 0.0, cid=None, segment_id=SEG_B, kind="closure", start_sim=T_AM - 600,
           end_sim=None, source_text="road closed for works", operator_id="op-fixture")
    f.road()
    short = f.act("short-green", "SIGNAL_RETIME", {"junction_id": J3, "green_deltas": {"0": -30}, "duration_s": 600})
    closed = f.act("closed-via", "DIVERSION", {"from_segment": SEG_A, "via": [SEG_B], "share": 1.0,
                                               "classes": ["car"], "until": f.t + 600})
    f.proposal("adversarial", "adversarial", "safety", [short, closed], set(), 1.0,
               source="coordinator.adversarial", codes=("ADVERSARIAL_TEST", "GREEN_5S", "CLOSED_ROAD"))
    opt = f.option("full", [short, closed])
    f.plan_window()
    f.guarded(opt, [
        (short, "BLOCKED", [chk("R01", False, -5.0, "green would be 5 s, below the 10 s minimum")]),
        (closed, "BLOCKED", [chk("R09", False, -1.0, f"via segment {SEG_B} is closed")])],
        0.2, 0.0, [], 1.0)
    return f.text()


def s17():
    f = Fx("S17", T_AM)
    f.road()
    f.emit("obs.emergency", "world", 5.0, cid="inc-S17-1", vehicle_id="amb-S17-1", kind="ambulance",
           position=[NET["junctions"][J3]["lon"], NET["junctions"][J3]["lat"]], destination=SEG_HOSP, priority=1)
    corr = f.act("corridor", "GREEN_CORRIDOR", {"vehicle_id": "amb-S17-1", "junction_ids": [J3, J4], "max_hold_s": 30},
                 ttl_s=120.0)
    vms = f.act("vms", "VMS_TEMPLATE", {"sign_id": SEG_B, "template_id": "AMBULANCE_AHEAD", "slots": {}})
    f.proposal("corridor", "emergency", "emergency", [corr], set(), 0.95, codes=("EV_ETA",))
    f.proposal("info", "info", "flow", [vms], {vms["action_id"]}, 0.3, codes=("INFO",))
    opt = f.option("full", [corr, vms])
    f.plan_window()
    f.eval(opt, 20.0, 3, ev_eta_s=95.0)
    f.choice(opt, {opt["option_id"]: {"total": 0.88, "blocked_by": [],
                                      "breakdown": {"safety": 0.9, "delay": 0.7, "emergency": 1.0,
                                                    "disruption": 0.7, "equity": 0.8}}})
    f.guarded(opt, [(corr, "APPROVE", OK), (vms, "AUTO", OK)], 0.8, 30.0, [vms], 0.95)
    f.command(vms, "auto")
    f.result(vms)
    f.command(vms, "timeout_fallback", dt=30.0)  # no operator response: the safe subset runs
    f.result(vms)
    return f.text()


def s19():
    f = Fx("S19", T_AM)
    crash_incident(f)
    divert = f.act("divert", "DIVERSION", {"from_segment": SEG_A, "via": [SEG_B], "share": 0.3,
                                           "classes": ["car", "two_wheeler"], "until": f.t + 900})
    f.proposal("routing", "routing", "incident", [divert], set(), 0.7)
    opt = f.option("full", [divert])
    f.plan_window()
    f.eval(opt, 95.0, 6, disruption=0.4)
    f.choice(opt, {opt["option_id"]: {"total": 0.75, "blocked_by": [],
                                      "breakdown": {"safety": 0.8, "delay": 0.8, "emergency": 0.7,
                                                    "disruption": 0.6, "equity": 0.8}}})
    f.guarded(opt, [(divert, "APPROVE", OK + [chk("R08", True, 120.0, "no school zone on path")])],
              0.75, 120.0, [], 0.7)
    return f.text()


def s23():
    f = Fx("S23", T_AM)
    f.road()
    f.road(CRASH)
    f.emit("obs.weather", "world", 1.0, rain_mm_h=14.0, visibility_m=600.0, condition="heavy_rain")
    f.incident("CONFIRMED", [EVID_LOOP, EVID_CAM], 0.9)
    f.emit("obs.emergency", "world", 3.0, vehicle_id="amb-S23-1", kind="ambulance",
           position=[NET["junctions"][J3]["lon"], NET["junctions"][J3]["lat"]], destination=SEG_HOSP, priority=1)
    corr = f.act("corridor", "GREEN_CORRIDOR", {"vehicle_id": "amb-S23-1", "junction_ids": [J3, J4], "max_hold_s": 30},
                 ttl_s=120.0)
    retime = f.act("retime", "SIGNAL_RETIME", {"junction_id": J3, "green_deltas": {"0": 10, "4": -10}, "duration_s": 300})
    divert = f.act("divert", "DIVERSION", {"from_segment": SEG_A, "via": [SEG_B], "share": 0.3,
                                           "classes": ["car"], "until": f.t + 900})
    f.proposal("corridor", "emergency", "emergency", [corr], {corr["action_id"]}, 0.95, codes=("EV_ETA",))
    f.proposal("signal", "signal", "incident", [retime], {retime["action_id"]}, 0.6)
    f.proposal("routing", "routing", "incident", [divert], set(), 0.7)
    full = f.option("full", [corr, divert])
    llm = f.option("llm1", [])  # added by the LLM layer from the cached reply in data/llm_cache/plan/
    f.plan_window()
    f.eval(full, 110.0, 8, ev_eta_s=100.0, disruption=0.5)
    f.eval(llm, 125.0, 9, ev_eta_s=104.0, disruption=0.3)
    f.choice(full, {full["option_id"]: {"total": 0.72, "blocked_by": [],
                                        "breakdown": {"safety": 0.8, "delay": 0.6, "emergency": 1.0,
                                                      "disruption": 0.5, "equity": 0.7}},
                    llm["option_id"]: {"total": 0.69, "blocked_by": [],
                                       "breakdown": {"safety": 0.8, "delay": 0.5, "emergency": 0.95,
                                                     "disruption": 0.7, "equity": 0.7}}})
    f.guarded(full, [(corr, "APPROVE", OK), (divert, "APPROVE", OK + [chk("R08", True, 120.0, "school zone clear")])],
              0.7, 60.0, [corr], 0.9)
    return f.text()


def net_small():
    def d(p, j):
        return math.hypot((p[0] - j["lon"]) * 108400, (p[1] - j["lat"]) * 111000)
    js = list(NET["junctions"].values())
    segs = {k: s for k, s in NET["segments"].items()
            if k in FIX_SEGS or any(d(p, j) <= 400 for p in s["shape"] for j in js)}
    return {"segments": segs, "junctions": NET["junctions"],
            "schools": [s for s in NET["schools"] if s in segs], "hospitals": [s for s in NET["hospitals"] if s in segs],
            "demo_od": [s for s in NET["demo_od"] if s in segs], "cameras": []}


def build():
    files = {"S02": s02(), "S03": s03(), "S05": s05(), "S07": s07(), "S14": s02("S14", llm_down=True),
             "S15": s15(), "S17": s17(), "S19": s19(), "S23": s23()}
    for name, text in files.items():
        (OUT / f"{name}.jsonl").write_bytes(text.encode("utf-8"))
    (OUT / "net_small.json").write_bytes(json.dumps(net_small(), separators=(",", ":")).encode("utf-8"))
    (OUT / "mock").mkdir(exist_ok=True)
    (OUT / "mock" / "coordinator_plans.jsonl").write_bytes(coordinator_plans(files).encode("utf-8"))


def coordinator_plans(files):
    """Plans the real Coordinator publishes for each fixture (LLM from cache), for the UI's mock mode."""
    import asyncio
    import sys
    sys.path.insert(0, str(ROOT))
    from bus.bus import Bus
    from bus.replay import replay
    from contracts.config import load_app_config
    from coordinator.agent import Coordinator
    from coordinator.llm_client import LLMClient

    async def one(name):
        bus, cfg, plans = Bus(), load_app_config(), []
        bus.subscribe("intervention.plan", plans.append, "build")
        coordinator = Coordinator(bus, cfg, LLMClient(cfg, "cache"))
        coordinator.start()
        await replay(bus, OUT / f"{name}.jsonl", speed=0)
        await bus.drain()
        await coordinator.flush_all()
        await bus.drain()
        return [p.model_copy(update={"msg_id": f"{p.plan_id}-msg", "ts_wall": WALL0 + p.ts_sim}) for p in plans]

    plans = [p for name in files for p in asyncio.run(one(name))]
    return "".join(p.model_dump_json() + "\n" for p in plans)


if __name__ == "__main__":
    build()
