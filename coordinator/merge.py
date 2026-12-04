"""Deterministic rule merge: proposals for one area -> one plan with a few options. Pure, no I/O."""

import json

from contracts.messages import Action, Conflict, InterventionPlan, InterventionProposal, PlanOption


def targets(a: Action) -> list[str]:
    """Resources an action claims; two proposals claiming one resource conflict (spec section 8)."""
    p, k = a.params, a.kind
    if k == "SIGNAL_RETIME":
        return [f"junction:{p['junction_id']}"] if "junction_id" in p else []
    if k == "GREEN_CORRIDOR":
        return [f"junction:{j}" for j in p.get("junction_ids", [])]
    if k == "DIVERSION":
        return [f"segment:{p['from_segment']}"] if "from_segment" in p else []
    if k in ("VMS_TEMPLATE", "VMS_FREETEXT"):
        return [f"sign:{p['sign_id']}"] if "sign_id" in p else []
    if k in ("SPEED_ADVISORY", "VSL"):
        return [f"segment:{s}" for s in p.get("segments", [])]
    if k in ("LANE_CLOSURE", "LANE_REVERSAL"):
        return [f"segment:{p['segment']}"] if "segment" in p else []
    return []  # DISPATCH_RECOMMEND and unknown kinds claim nothing


def _sig(a: Action) -> tuple:
    return a.kind, json.dumps(a.params, sort_keys=True)


def _why(w: InterventionProposal, r: InterventionProposal) -> str:
    if w.priority_class != r.priority_class:
        return f"{w.priority_class} outranks {r.priority_class}"
    if w.urgency != r.urgency:
        return f"higher urgency ({w.urgency} vs {r.urgency})"
    if len(w.actions) != len(r.actions):
        return f"fewer actions ({len(w.actions)} vs {len(r.actions)})"
    return "tie broken by proposal id"  # agent.py treats this as an unresolvable tie


def merge(proposals: list[InterventionProposal], cfg: dict, plan_id: str) -> InterventionPlan:
    c = cfg["coordinator"]
    rank = {k: i for i, k in enumerate(c["priority"])}
    first = proposals[0]

    # identical actions from different proposals are one action, not a conflict
    seen, items = set(), []  # items: (proposal, action)
    for p in proposals:
        for a in p.actions:
            if _sig(a) not in seen:
                seen.add(_sig(a))
                items.append((p, a))

    claims: dict[str, dict[str, InterventionProposal]] = {}
    for p, a in items:
        for t in targets(a):
            claims.setdefault(t, {})[p.proposal_id] = p

    lost, conflicts, swaps = set(), [], []  # swaps: (winner pair key, runner-up diversion pair)
    for t, ps in claims.items():
        if len(ps) < 2:
            continue
        ranked = sorted(ps.values(), key=lambda p: (rank.get(p.priority_class, len(rank)),
                                                    -p.urgency, len(p.actions), p.proposal_id))
        win, losers = ranked[0], ranked[1:]
        conflicts.append(Conflict(target=t, winner=win.proposal_id, losers=[p.proposal_id for p in losers],
                                  reason=_why(win, losers[0])))
        for p, a in items:
            if p in losers and t in targets(a):
                lost.add((p.proposal_id, a.action_id))
        wa = next(((p, a) for p, a in items if p is win and t in targets(a)), None)
        ra = next(((p, a) for p, a in items if p is losers[0] and t in targets(a)), None)
        if wa and ra and wa[1].kind == ra[1].kind == "DIVERSION":
            swaps.append((wa[1].action_id, ra))

    kept = [(p, a) for p, a in items if (p.proposal_id, a.action_id) not in lost]
    sets = [("full", "Full response", kept),
            ("conservative", "Conservative: advisories and signals only",
             [(p, a) for p, a in kept if a.kind in c["conservative_kinds"]])]
    if swaps:
        repl = dict(swaps)
        sets.append(("alt_route", "Alternative route",
                     [repl.get(a.action_id, (p, a)) for p, a in kept]))

    options, sigs = [], set()
    for name, label, pairs in sets:
        key = frozenset(_sig(a) for _, a in pairs)
        if not pairs or key in sigs or len(options) >= c["max_options"]:
            continue
        sigs.add(key)
        options.append(PlanOption(
            option_id=f"{plan_id}-{name}", label=label, actions=[a for _, a in pairs], origin="rules",
            source_proposals=list(dict.fromkeys(p.proposal_id for p, _ in pairs)),
            safe_subset=[a.action_id for p, a in pairs if a.action_id in p.safe_subset]))

    return InterventionPlan(
        plan_id=plan_id, source="coordinator", ts_sim=first.ts_sim, correlation_id=first.correlation_id,
        provenance=first.provenance, incident_id=next((p.incident_id for p in proposals if p.incident_id), None),
        area=first.area, options=options, conflicts_resolved=conflicts)
