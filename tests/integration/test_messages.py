"""Messages between B's contracts and the ones on C's bus, and the world's."""

import gzip
import json

import pytest

import contracts.messages as bus_types
import world.messages as world_types
from brains.chooser import ChooseResult
from brains.scorecard import BlockedOptionRecord
from contracts.topics import may_publish
from coordinator.views import view
from decision_contracts import messages as b
from integration import messages
from integration.params import Translator
from world.network import ROOT

JUNCTION = "cluster_13058420509_2571434008_308915752_6137597661"
FROM, VIA = "1411121774#3", "239438610#8"
SAID = dict(ts_sim=1000.0, ts_wall=1.0, correlation_id="inc-1", provenance=b.Provenance.SIM)


@pytest.fixture(scope="module")
def translator():
    with gzip.open(ROOT / "data/recordings/net_info.json.gz", "rt", encoding="utf-8") as handle:
        return Translator(json.load(handle))


def b_action(action_id="a1", kind="DIVERSION", params=None):
    return b.Action(action_id=action_id, kind=kind, incident_id="inc-1", ttl_s=300.0,
                    params=params or {"from_segment": FROM, "via_route": [VIA], "share": 0.3, "classes": ["car"]})


def b_proposal(agent="routing", actions=None):
    return b.InterventionProposal(
        source=agent.split(":")[0], proposal_id="p1", incident_id="inc-1", agent=agent,
        actions=[b_action()] if actions is None else actions, reason_codes=["R"], urgency=0.7,
        safe_subset=[], **SAID)


def c_plan(*actions, safe=()):
    option = bus_types.PlanOption(option_id="o1", label="Full response", actions=list(actions), origin="rules",
                                  source_proposals=["p1"], safe_subset=list(safe))
    return bus_types.InterventionPlan(source="coordinator", ts_sim=1000.0, correlation_id="inc-1", plan_id="plan-1",
                                      incident_id="inc-1", area="corridor", options=[option], conflicts_resolved=[])


def c_action(action_id="a1", kind="DIVERSION", params=None, ttl_s=300.0):
    return bus_types.Action(action_id=action_id, kind=kind, ttl_s=ttl_s, incident_id="inc-1",
                            params=params if params is not None else
                            {"from_segment": FROM, "via": [VIA], "share": 0.3, "classes": ["car"]})


# --- B to C: proposals ---


@pytest.mark.parametrize("agent, priority", [
    ("emergency", "emergency"), ("info", "safety"), ("routing", "incident"), (f"signal:{JUNCTION}", "incident"),
])
def test_proposal_gets_a_priority_class_and_may_be_published(translator, agent, priority):
    out = messages.proposal_to_bus(b_proposal(agent), translator)
    assert isinstance(out, bus_types.InterventionProposal)
    assert out.priority_class == priority and out.area == "corridor" and out.incident_id == "inc-1"
    assert may_publish(out.source, out.type)


def test_proposal_actions_are_in_the_worlds_form(translator):
    params = messages.proposal_to_bus(b_proposal(), translator).actions[0].params
    assert params["via"] == [VIA] and params["classes"] == ["passenger"] and "until" not in params


def test_a_proposal_action_that_cannot_be_translated_is_left_out(translator):
    bad = b_action("a2", "DIVERSION", {"from_segment": FROM, "share": 0.1})
    out = messages.proposal_to_bus(b_proposal(actions=[b_action(), bad]), translator)
    assert [a.action_id for a in out.actions] == ["a1"]


# --- C to B: plans, reports, responses ---


def test_plan_reaches_the_guard_in_its_form(translator):
    plan, refusals = messages.plan_to_b(c_plan(c_action(), safe=["a1"]), translator)
    assert refusals == {} and plan.safe_subset == ["a1"]
    assert plan.options[0].actions[0].params["via_route"] == [VIA]
    assert (plan.plan_id, plan.incident_id, plan.correlation_id) == ("plan-1", "inc-1", "inc-1")


@pytest.mark.parametrize("bad", [c_action("a2", "OPEN_ALL_SIGNALS", {}), c_action("a2", ttl_s=0)])
def test_an_option_with_an_action_the_guard_cannot_hold_is_dropped(translator, bad):
    plan, refusals = messages.plan_to_b(c_plan(c_action(), bad), translator)
    assert plan.options == [] and "a2" in refusals


def report(claim="crash", severity="high", suspicious=False):
    return bus_types.ObsParsedReport(source="coordinator", ts_sim=10.0, report_id="r1", claim=claim,
                                     segment_id=VIA, severity=severity, parse_confidence=0.8,
                                     suspicious=suspicious, parser="keyword")


@pytest.mark.parametrize("severity, value", [("low", 0.3), ("medium", 0.6), ("high", 0.9), (None, 0.3)])
def test_report_severity_becomes_a_number(translator, severity, value):
    out = messages.report_to_b(report(severity=severity))
    assert (out.claim_kind, out.severity, out.segment_id) == ("crash", value, VIA)


@pytest.mark.parametrize("not_evidence", [report(claim="clear"), report(suspicious=True)])
def test_all_clear_and_suspicious_reports_are_not_incident_evidence(not_evidence):
    assert messages.report_to_b(not_evidence) is None


def response(kind, **more):
    return bus_types.OperatorResponse(source="api", ts_sim=5.0, decision_id="d1", action_ids=["a1"],
                                      response=kind, operator_id="op", **more)


@pytest.mark.parametrize("kind, decision", [
    ("approve", "approve"), ("approve_safe", "approve"), ("revert", "revert"), ("modify_scope", "modify-scope"),
])
def test_operator_response(kind, decision):
    out = messages.response_to_b(response(kind))
    assert (out.decision, out.decision_id, out.action_ids, out.operator_id) == (decision, "d1", ["a1"], "op")


def test_rejection_keeps_its_reason():
    assert messages.response_to_b(response("reject", reason="school")).reason == "school"


def test_standing_approvals_are_not_passed_on_as_approvals():
    granted = response("standing_grant", scope={"kind": "DIVERSION"}, duration_s=60)
    assert messages.response_to_b(granted) is None
    assert messages.response_to_b(response("standing_revoke")) is None


def test_advisory_reaches_the_world_with_its_times():
    advisory = bus_types.ObsAdvisory(source="api", ts_sim=5.0, segment_id=VIA, kind="closure", start_sim=10.0,
                                     end_sim=None, source_text="police", operator_id="op")
    out = messages.advisory_to_world(advisory)
    assert isinstance(out, world_types.ObsAdvisory)
    assert (out.segment_id, out.kind, out.from_s, out.source_text) == (VIA, "closure", 10.0, "police")
    assert out.to_s >= 1e9  # no end given: until further notice


# --- B to C and the world: choice, guarded decision, command ---


def decision(tier=b.Tier.APPROVE):
    return b.DecisionGuarded(
        source="guard", decision_id="d1", plan_id="plan-1", incident_id="inc-1", option_id="o1",
        verdicts=[b.ActionVerdict(action_id="a1", tier=tier,
                                  checks=[b.RuleCheck(rule_id="R09", passed=True)])],
        confidence=0.9, timeout_s=120.0, fallback_action_ids=[], expires_at_sim=1120.0, **SAID)


def test_choice_shows_scores_and_blocked_rules():
    choice = b.DecisionChoice(source="chooser", plan_id="plan-1", chosen_option_id="o1",
                              scores=[b.OptionScore(option_id="o1", total=0.4, breakdown={"delay": 0.4})],
                              weights={"delay": 1.0}, **SAID)
    out = messages.choice_to_bus(ChooseResult(choice, decision(), [BlockedOptionRecord("o2", ["R09"])]))
    seen = view(out)
    assert may_publish(out.source, out.type)
    assert seen.chosen_option_id == "o1" and seen.scores["o1"].total == 0.4
    assert seen.scores["o2"].blocked_by == ["R09"]


def test_guarded_decision_carries_what_the_approval_card_needs():
    originals = {"a1": c_action()}
    out = messages.guarded_to_bus(decision(), originals, urgency=0.7)
    seen = view(out)
    assert out.source == "guard" and may_publish(out.source, out.type)
    first = seen.actions[0]
    assert (first.tier, first.action.kind, first.action.params["via"]) == ("APPROVE", "DIVERSION", [VIA])
    assert first.checks[0].rule_id == "R09" and seen.urgency == 0.7 and seen.timeout_s == 120.0


def test_command_is_the_worlds_message_in_the_worlds_form(translator):
    command = b.ExecCommand(source="guard", decision_id="d1", action=b_action(), authorised_by="operator",
                            operator_id="asha", **SAID)
    out = messages.command_to_world(command, {"a1": c_action()}, translator)
    assert isinstance(out, world_types.ExecCommand) and out.source == "guard"
    assert out.authorised_by == "operator:asha" and out.decision_id == "d1"
    assert out.action.params["via"] == [VIA] and out.action.params["classes"] == ["passenger"]
    assert out.action.params["until"] == 1300.0


def test_command_without_a_bus_original_is_translated_from_the_guards_form(translator):
    command = b.ExecCommand(source="guard", decision_id="d1", action=b_action(), authorised_by="auto", **SAID)
    assert messages.command_to_world(command, {}, translator).action.params["via"] == [VIA]


def test_bs_events_may_be_published_under_a_brains_name():
    incident = b.EventIncident(source="incident", incident_id="inc-1", kind="crash", segment_id=VIA,
                               status="CONFIRMED", confidence=0.9, **SAID)
    out = messages.to_bus(incident)
    assert out.source == "brains.incident" and may_publish(out.source, out.type)
    assert view(out).status == "CONFIRMED" and out.msg_id == incident.msg_id
    assert json.loads(out.model_dump_json())["provenance"] == "SIM"


@pytest.mark.parametrize("topic", ["context.road", "context.restriction", "twin.kpi"])
def test_the_world_may_publish_its_context_and_twin(topic):
    assert may_publish("world", topic) and not may_publish("brains.x", topic)


@pytest.mark.parametrize("source", ["brains.routing", "coordinator", "api", "world", "bot"])
def test_nobody_but_the_guard_may_publish_commands(source):
    assert not may_publish(source, "exec.command")
