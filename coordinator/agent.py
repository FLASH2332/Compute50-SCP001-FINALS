"""Coordinator: buffers proposals per area, merges them by rule, optionally adds LLM options, publishes one plan.
Time is driven by ts_sim of any message, so replays are deterministic."""

import logging

from contracts.messages import InterventionProposal, SystemHealth
from coordinator import llm_plan
from coordinator.merge import merge
from coordinator.views import NetInfoView, view

log = logging.getLogger("coordinator")
EV_ACTIVE_S = 600  # no "emergency over" message exists, so an ambulance counts as active this long
OPEN = {"SUSPECTED", "CONFIRMED"}


class Coordinator:
    def __init__(self, bus, cfg, llm):
        self.bus, self.llm = bus, llm
        self.cfg = cfg
        self.c = cfg["coordinator"]
        self.buf: dict[str, dict] = {}  # area -> {first: ts_sim, props: [...]}
        self.incidents: dict[str, dict] = {}
        self.rain, self.ev, self.reports = 0.0, {}, []
        self.known = None  # {"segments": set, "junctions": set} once net.info arrives
        self.n: dict[str, int] = {}
        self.last_plan: dict[str, str] = {}

    def start(self):
        # "*" because the stream's clock (ts_sim of any message) closes the collection window
        self.bus.subscribe("*", self._on, "coordinator")

    async def _on(self, msg):
        t = msg.type
        if t == "net.info":
            v = view(msg)
            self.known = {"segments": set(v.segments), "junctions": set(v.junctions)}
            return
        await self._flush_due(msg.ts_sim)
        v = view(msg) if t != "intervention.proposal" else None
        if t == "intervention.proposal":
            self._add(msg)
        elif t == "event.incident":
            self.incidents[v.incident_id] = {"incident_id": v.incident_id, "kind": v.kind,
                                             "segment_id": v.segment_id, "status": v.status}
        elif t == "obs.weather":
            self.rain = v.rain_mm_h or 0.0
        elif t == "obs.emergency":
            self.ev[v.vehicle_id] = msg.ts_sim
        elif t == "obs.report":
            self.reports = (self.reports + [msg.raw_text])[-3:]

    def reset(self):
        """Forget the run (not net.info) so a replay gives the same plan ids again."""
        self.buf.clear(), self.incidents.clear(), self.n.clear(), self.last_plan.clear(), self.ev.clear()
        self.rain, self.reports = 0.0, []

    def _add(self, msg):
        # our own plans and anything coordinator-made is ignored, except the labelled adversarial test
        if msg.source.startswith("coordinator") and msg.source != "coordinator.adversarial":
            return
        p = msg if isinstance(msg, InterventionProposal) else InterventionProposal.model_validate(msg.model_dump())
        self.buf.setdefault(p.area, {"first": p.ts_sim, "props": []})["props"].append(p)

    async def _flush_due(self, ts):
        for area in [a for a, b in self.buf.items() if ts >= b["first"] + self.c["window_sim_s"]]:
            await self._flush(area)

    async def flush_all(self):
        """Close every open window now (end of a replay / shutdown)."""
        for area in list(self.buf):
            await self._flush(area)

    def _factors(self, ts, now_ev) -> list[str]:
        f = []
        if sum(i["status"] in OPEN for i in self.incidents.values()) >= 2:
            f.append("open_incidents")
        if self.rain > 0:
            f.append("rain")
        if now_ev:
            f.append("emergency")
        if any(a <= ts % 86400 < b for a, b in self.c["school_windows"]):
            f.append("school_window")
        return f

    async def _flush(self, area):
        props = self.buf.pop(area)["props"]
        first = props[0]
        key = first.incident_id or area
        self.n[key] = self.n.get(key, 0) + 1
        plan_id = f"plan-{key}-{self.n[key]}"
        plan = merge(props, self.cfg, plan_id).model_copy(update={"supersedes": self.last_plan.get(area)})
        self.last_plan[area] = plan_id

        ev = sorted(v for v, t in self.ev.items() if first.ts_sim - t <= EV_ACTIVE_S)
        factors = self._factors(first.ts_sim, ev)
        tie = any(c.reason.startswith("tie") for c in plan.conflicts_resolved)
        mode = getattr(self.llm, "mode", "live")
        if mode != "off" and plan.options and (tie or len(factors) >= self.c["llm_trigger_min_factors"]):
            ctx = self._context(first, props, factors, ev)
            extra = await llm_plan.propose(self.llm, ctx, self.cfg["llm"]["deadline_s"], prefix=f"{plan_id}-",
                                           known=self.known)
            if extra:
                plan = plan.model_copy(update={"options": plan.options + extra})
            else:
                self.bus.publish(SystemHealth(source="coordinator", ts_sim=first.ts_sim, module="coordinator.llm",
                                              status="degraded", detail="llm gave no valid option; rules only"))
        self.bus.publish(plan)

    def _context(self, first, props, factors, ev) -> dict:
        """What the model sees. Deterministic and independent of network size (it is the cache key)."""
        acts = [a for p in props for a in p.actions]
        segs, juncs, signs = set(), set(), set()
        for a in acts:
            p = a.params
            segs.update(x for k in ("segment", "from_segment") for x in [p.get(k)] if x)
            segs.update(p.get("via", []) + p.get("segments", []))
            juncs.update(([p["junction_id"]] if "junction_id" in p else []) + p.get("junction_ids", []))
            signs.update([p["sign_id"]] if "sign_id" in p else [])
        inc = self.incidents.get(first.incident_id) or {"incident_id": first.incident_id}
        if inc.get("segment_id"):
            segs.add(inc["segment_id"])
        return {
            "incident": inc, "factors": factors,
            "proposals": [{"proposal_id": p.proposal_id, "agent": p.agent, "priority_class": p.priority_class,
                           "urgency": p.urgency, "reason_codes": p.reason_codes,
                           "actions": [{"kind": a.kind, "params": a.params} for a in p.actions]} for p in props],
            "segments": sorted(segs), "junctions": sorted(juncs), "signs": sorted(signs), "vehicles": ev,
            "action_kinds": sorted(llm_plan.KINDS),
            "reports": [llm_plan.wrap_data(t) for t in self.reports],
        }
