from collections import defaultdict

from fastapi import APIRouter, HTTPException

from coordinator.views import view

_OUTCOME = {"approve": "approved", "approve_safe": "approved", "reject": "rejected", "revert": "rejected"}


def router(playbook, bus) -> APIRouter:
    r = APIRouter(prefix="/api")
    guarded: dict = {}  # decision_id -> (ts_sim, {action_id: kind})
    stats = defaultdict(lambda: {"approved": 0, "rejected": 0, "timed_out": 0, "times": []})
    proposals: list = []
    total = [0]

    def on(msg) -> None:
        if msg.type == "decision.guarded":
            g = view(msg)
            guarded[g.decision_id] = (msg.ts_sim, {a.action.action_id: a.action.kind for a in g.actions})
        elif msg.type == "policy.proposal":
            proposals.append(msg.model_dump(mode="json"))
        elif msg.type == "operator.response" and msg.response in _OUTCOME and msg.decision_id in guarded:
            ts, kinds = guarded[msg.decision_id]
            total[0] += 1
            for kind in {kinds[a] for a in msg.action_ids if a in kinds} or set(kinds.values()):
                stats[kind][_OUTCOME[msg.response]] += 1
                stats[kind]["times"].append(msg.ts_sim - ts)

    for t in ("decision.guarded", "operator.response", "policy.proposal"):
        bus.subscribe(t, on, f"playbook-api-{t}")  # shortcut: timed_out stays 0, the desk (not the bus) knows it

    @r.get("/playbook/similar/{incident_id}")
    async def similar(incident_id: str):
        incs = [m for m in bus.history(incident_id) if m.type == "event.incident"]
        if not incs:
            raise HTTPException(404, "unknown incident")
        return playbook.similar(incs[-1].model_dump(mode="json"))

    @r.get("/learning")
    async def learning():
        verdicts = [e["verdict"] == "improved" for e in playbook.episodes()]
        curve = [{"n": n, "improved_share": round(sum(verdicts[:n]) / n, 3), "provenance": "SIM"}
                 for n in range(1, len(verdicts) + 1)]
        by_kind = {k: {"approved": s["approved"], "rejected": s["rejected"], "timed_out": s["timed_out"],
                       "mean_response_s": round(sum(s["times"]) / len(s["times"]), 3)}
                   for k, s in stats.items()}
        return {"curve": curve, "approvals": {"by_kind": by_kind, "total": total[0]}, "proposals": proposals}

    return r
