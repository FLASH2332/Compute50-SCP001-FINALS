import copy
from pathlib import Path

from contracts.config import load_app_config
from contracts.messages import Action, InterventionProposal
from coordinator.merge import merge

CFG = load_app_config(Path(__file__).parents[2] / "config" / "app.yaml")
J1, J2, S1, S2, S3 = "junction-1", "junction-2", "seg-1", "seg-2", "seg-3"


def act(kind, aid, **params):
    return Action(kind=kind, action_id=aid, ttl_s=300, params=params)


def retime(aid, j=J1, d=10):  # distinct d keeps two retimes from being deduped as identical
    return act("SIGNAL_RETIME", aid, junction_id=j, green_deltas={"0": d}, duration_s=300)


def corridor(aid="act-corridor"):
    return act("GREEN_CORRIDOR", aid, vehicle_id="amb-1", junction_ids=[J1, J2], max_hold_s=30)


def divert(aid, via, frm=S1):
    return act("DIVERSION", aid, from_segment=frm, via=[via], share=0.3, classes=["car"], until=900.0)


def prop(pid, cls, urgency, actions, safe=(), area="corridor"):
    return InterventionProposal(
        source=f"brains.{pid}", ts_sim=100.0, correlation_id="inc-1", proposal_id=pid, incident_id="inc-1",
        agent=pid, priority_class=cls, area=area, actions=list(actions), reason_codes=["T"],
        urgency=urgency, safe_subset=list(safe))


def kinds(option):
    return [a.kind for a in option.actions]


def test_emergency_beats_diversion_at_shared_junction():
    plan = merge([prop("sig", "incident", 0.9, [retime("r1")]),
                  prop("ev", "emergency", 0.5, [corridor()], safe=["act-corridor"])], CFG, "p1")
    full = plan.options[0]
    assert kinds(full) == ["GREEN_CORRIDOR"] and full.safe_subset == ["act-corridor"]
    assert plan.plan_id == "p1" and plan.source == "coordinator" and plan.incident_id == "inc-1"


def test_conflict_recorded_with_reason():
    plan = merge([prop("sig", "incident", 0.9, [retime("r1")]), prop("ev", "emergency", 0.5, [corridor()])], CFG, "p1")
    [c] = plan.conflicts_resolved
    assert (c.target, c.winner, c.losers) == (f"junction:{J1}", "ev", ["sig"])
    assert "emergency outranks incident" in c.reason


def test_tie_broken_by_urgency_then_fewer_actions():
    a, b = prop("a", "flow", 0.4, [retime("ra")]), prop("b", "flow", 0.6, [retime("rb", d=5)])
    assert merge([a, b], CFG, "p").conflicts_resolved[0].winner == "b"
    c = prop("c", "flow", 0.5, [retime("rc"), act("VMS_FREETEXT", "v1", sign_id="sg", text="x")])
    d = prop("d", "flow", 0.5, [retime("rd", d=7)])
    plan = merge([c, d], CFG, "p")
    assert plan.conflicts_resolved[0].winner == "d" and "fewer actions" in plan.conflicts_resolved[0].reason


def test_duplicates_dropped_and_options_capped():
    same = lambda aid: act("VMS_TEMPLATE", aid, sign_id="sg", template_id="T", slots={})  # noqa: E731
    plan = merge([prop("a", "flow", 0.5, [same("x1")]), prop("b", "flow", 0.5, [same("x2")])], CFG, "p")
    assert plan.conflicts_resolved == []
    assert len(plan.options) == 1 and len(plan.options[0].actions) == 1  # conservative == full, deduped
    cfg = copy.deepcopy(CFG)
    cfg["coordinator"]["max_options"] = 2
    many = merge([prop("a", "incident", 0.5, [divert("d1", S2)]), prop("b", "incident", 0.4, [divert("d2", S3)]),
                  prop("c", "flow", 0.3, [act("VMS_TEMPLATE", "v", sign_id="sg", template_id="T", slots={})])], cfg, "p")
    assert len(many.options) == 2


def test_conservative_option_only_auto_kinds():
    plan = merge([prop("a", "incident", 0.9, [divert("d1", S2), retime("r1"),
                                              act("VMS_TEMPLATE", "v1", sign_id="sg", template_id="T", slots={})],
                       safe=["r1", "v1"])], CFG, "p")
    full, cons = plan.options
    assert set(kinds(full)) == {"DIVERSION", "SIGNAL_RETIME", "VMS_TEMPLATE"}
    assert set(kinds(cons)) == {"SIGNAL_RETIME", "VMS_TEMPLATE"} and set(cons.safe_subset) == {"r1", "v1"}
    assert all(o.origin == "rules" for o in plan.options) and cons.source_proposals == ["a"]


def test_runner_up_diversion_gives_alt_route_option():
    plan = merge([prop("a", "incident", 0.9, [divert("d1", S2)]), prop("b", "incident", 0.5, [divert("d2", S3)])],
                 CFG, "p")
    assert [o.option_id for o in plan.options] == ["p-full", "p-alt_route"]
    assert plan.options[0].actions[0].params["via"] == [S2]
    assert plan.options[1].actions[0].params["via"] == [S3]


def test_adversarial_proposal_goes_through_merge_untouched():
    bad = act("SIGNAL_RETIME", "bad", junction_id="j-free", green_deltas={"0": -55}, duration_s=300)
    plan = merge([prop("coordinator.adversarial", "flow", 0.1, [bad])], CFG, "p")
    assert plan.options[0].actions[0].action_id == "bad"  # Guard, not merge, must refuse it
