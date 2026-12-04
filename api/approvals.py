"""Approval desk: the server decides who answered first; the UI only displays."""

import time

from pydantic import ValidationError

from api.snapshot import as_dict
from contracts.messages import OperatorResponse
from coordinator.views import view

NEEDS_HUMAN = ("APPROVE", "HUMAN_ONLY")
FREE = ("revert", "standing_grant", "standing_revoke")  # allowed without a pending card
APPROVING = ("approve", "approve_safe", "modify_scope")
ACCEPT = (200, {"status": "accepted"})


class ApprovalDesk:
    def __init__(self, bus, clock=time.time):
        self.bus, self.clock = bus, clock
        self.listeners: list = []  # called with no args whenever the card list changes
        self._cards: dict[str, dict] = {}
        self._known: dict[str, str | None] = {}  # decision_id -> correlation_id
        self._handled: dict[str, set] = {}  # decision_id -> action_ids already answered
        self._plans: dict[str, dict] = {}
        self._proposals: dict[str, dict] = {}
        self._evals: dict[tuple, dict] = {}
        self._incidents: dict[str, dict] = {}
        self._ts_sim = 0.0

    def attach(self) -> None:
        # one subscription so plan/eval data is always seen before the decision that uses it
        self.bus.subscribe("*", self._on_msg, "approvals")

    def reset(self) -> None:
        for d in (self._cards, self._known, self._handled, self._plans, self._proposals, self._evals,
                  self._incidents):
            d.clear()
        self._ts_sim = 0.0
        self._changed()

    # ---- reading ----
    def cards(self) -> list[dict]:
        self._expire()
        pending = [c for c in self._cards.values() if c["status"] == "pending"]
        return sorted(pending, key=lambda c: (-(c["urgency"] or 0), c["created_ts_wall"]))

    def get(self, decision_id: str) -> dict | None:
        self._expire()
        return self._cards.get(decision_id)

    # ---- answering ----
    def respond(self, req) -> tuple[int, dict]:
        self._expire()
        if not isinstance(req, dict):
            return 400, {"error": "body must be an object"}
        operator = str(req.get("operator_id") or "").strip()
        if not operator:
            return 400, {"error": "operator_id required"}
        did = req.get("decision_id")
        if did not in self._known:
            return 404, {"error": "unknown decision"}
        card, kind = self._cards.get(did), req.get("response")
        pending = card is not None and card["status"] == "pending"
        ids = req.get("action_ids")
        if not ids and pending:
            ids = [a["action_id"] for a in card["actions"] if kind != "approve_safe" or a["safe"]]
        try:
            msg = OperatorResponse(
                source="api", ts_sim=self._ts_sim, correlation_id=self._known[did], decision_id=did,
                action_ids=ids or [], response=kind, operator_id=operator, reason=req.get("reason"),
                scope=req.get("scope"), duration_s=req.get("duration_s"))
        except ValidationError as e:
            return 400, {"error": e.errors(include_url=False, include_context=False)[0]["msg"]}
        if kind in FREE:
            return self._publish(msg)
        if not pending or any(i in self._handled.get(did, ()) for i in msg.action_ids):
            return self._already(card, operator, kind)
        if not set(msg.action_ids) <= {a["action_id"] for a in card["actions"]}:
            return 400, {"error": "action_ids not on this card"}
        card.update(status="approved" if kind in APPROVING else "rejected", handled_by=operator,
                    handled_at_ts_wall=self.clock())
        self._handled[did] = set(msg.action_ids)
        out = self._publish(msg)
        self._changed()
        return out

    def _publish(self, msg):
        return ACCEPT if self.bus.publish(msg) else (500, {"error": "bus refused the response"})

    def _already(self, card, operator, kind):
        if card is not None:
            card["attempts"].append({"operator_id": operator, "response": kind, "at_ts_wall": self.clock()})
        return 409, {"status": "already_handled", "by": card and card["handled_by"],
                     "at_ts_wall": card and card["handled_at_ts_wall"]}

    # ---- bus side ----
    def _on_msg(self, msg) -> None:
        d = as_dict(msg)
        self._ts_sim = max(self._ts_sim, d.get("ts_sim") or 0)
        t = d["type"]
        if t == "decision.guarded":
            self._on_guarded(d)
        elif t == "event.incident":
            self._incidents[d["incident_id"]] = d
            if d.get("status") in ("CLEARED", "REJECTED"):
                self._close(lambda c: c["incident_id"] == d["incident_id"], "withdrawn", "system")
        elif t == "intervention.plan":
            self._plans[d["plan_id"]] = d
        elif t == "intervention.proposal":
            self._proposals[d["proposal_id"]] = d
        elif t == "eval.result":
            self._evals[(d["plan_id"], d["option_id"])] = d

    def _on_guarded(self, d) -> None:
        g = view(d)
        self._known[g.decision_id] = d.get("correlation_id") or g.incident_id
        if g.incident_id:
            self._close(lambda c: c["incident_id"] == g.incident_id and c["decision_id"] != g.decision_id,
                        "superseded", "system")
        needs = [a for a in g.actions if a.tier in NEEDS_HUMAN]
        if not needs:
            return
        now = self.clock()
        safe = set(g.fallback_action_ids)
        self._cards[g.decision_id] = {
            "decision_id": g.decision_id, "correlation_id": self._known[g.decision_id],
            "incident_id": g.incident_id, "plan_id": g.plan_id, "option_id": g.option_id,
            "actions": [{"action_id": a.action.action_id, "kind": a.action.kind, "params": a.action.params,
                         "tier": a.tier, "checks": [c.model_dump() for c in a.checks],
                         "safe": a.action.action_id in safe} for a in needs],
            "info_lines": [f"{a.action.kind} runs automatically ({a.tier})" for a in g.actions
                           if a.tier in ("AUTO", "AUTO_NOTIFY")],
            "what": ", ".join(a.action.kind for a in needs),
            "where": self._where(g.incident_id),
            "why": self._why(g),
            "impact": self._impact(g),
            "rules_passed": sum(bool(c.passed) for a in needs for c in a.checks),
            "confidence": g.confidence, "urgency": g.urgency,
            "created_ts_wall": now, "deadline_ts_wall": now + (g.timeout_s or 0),
            "on_timeout": self._on_timeout(g, safe),
            "status": "pending", "handled_by": None, "handled_at_ts_wall": None,
            "attempts": [],
        }
        self._changed()

    def _close(self, match, status, by) -> None:
        hit = [c for c in self._cards.values() if c["status"] == "pending" and match(c)]
        for c in hit:
            c.update(status=status, handled_by=by, handled_at_ts_wall=self.clock())
        if hit:
            self._changed()

    def _expire(self) -> None:
        now = self.clock()
        self._close(lambda c: now > c["deadline_ts_wall"], "timed_out", "timeout")

    def _changed(self) -> None:
        for fn in list(self.listeners):
            fn()

    # ---- card text ----
    def _where(self, incident_id):
        seg = (self._incidents.get(incident_id) or {}).get("segment_id")
        net = self.bus.latest("net.info")
        info = view(net).segments.get(seg) if net is not None and seg else None
        return (info.name if info and info.name else seg) or "unknown"

    def _why(self, g) -> str:
        opt = next((o for o in (self._plans.get(g.plan_id) or {}).get("options", [])
                    if o["option_id"] == g.option_id), None)
        if not opt:
            return ""
        codes = [c for p in opt["source_proposals"] for c in (self._proposals.get(p) or {}).get("reason_codes", [])]
        return opt["label"] + (f" ({', '.join(dict.fromkeys(codes))})" if codes else "")

    def _impact(self, g):
        ev = self._evals.get((g.plan_id, g.option_id))
        if not ev:
            return None
        keep = ("delay_s", "queue_veh", "conflicts", "ev_eta_s", "disruption", "equity")
        out = {k: ev.get(k) for k in keep}
        base = self._evals.get((g.plan_id, "do_nothing"))
        if base:
            out["vs_do_nothing"] = {k: None if ev.get(k) is None or base.get(k) is None else ev[k] - base[k]
                                    for k in keep}
        return out

    @staticmethod
    def _on_timeout(g, safe) -> str:
        kinds = [a.action.kind for a in g.actions if a.action.action_id in safe]
        if (g.confidence or 0) >= 0.6 and kinds:
            return "runs safe part: " + ", ".join(kinds)
        return "nothing runs, escalated"
