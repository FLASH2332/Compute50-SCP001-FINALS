"""Messages between B's contracts (`decision_contracts`), the ones on C's bus and the world's.

Actions travel on the bus in the world's form and reach the Guard in its own (integration/params).
"""

import logging

from pydantic import ValidationError

import contracts.messages as bus_types
import world.messages as world_types
from brains.person_a_adapter import to_person_a_exec_command_dict
from contracts.fixtures import Foreign
from decision_contracts import messages as b
from integration.params import Refused

log = logging.getLogger("integration")
AREA = "corridor"  # one corridor: every proposal is merged with the others
SEVERITY = {"low": 0.3, "medium": 0.6, "high": 0.9, None: 0.3}  # demo values
PRIORITY = {"emergency": "emergency", "info": "safety"}
NO_END_S = 1e9


def to_bus(message):
    """One of B's messages as the bus carries it, published under a brains.* name."""
    data = message.model_dump(mode="json")
    if not data["source"].startswith(("brains.", "guard")):
        data["source"] = f"brains.{data['source']}"
    return Foreign(**data)


def proposal_to_bus(proposal, translator):
    actions = []
    for action in proposal.actions:
        try:
            params = translator.to_world(action.kind.value, action.params)
        except Refused as why:
            log.warning("proposal %s: action %s left out: %s", proposal.proposal_id, action.action_id, why)
            continue
        actions.append(bus_types.Action(kind=action.kind.value, action_id=action.action_id, ttl_s=action.ttl_s,
                                        incident_id=action.incident_id, params=params))
    agent = proposal.agent.split(":")[0]
    kept = {a.action_id for a in actions}
    return bus_types.InterventionProposal(
        source=f"brains.{agent}", ts_sim=proposal.ts_sim, correlation_id=proposal.correlation_id,
        provenance=proposal.provenance.value, proposal_id=proposal.proposal_id, incident_id=proposal.incident_id,
        agent=proposal.agent, priority_class=PRIORITY.get(agent, "incident" if proposal.incident_id else "flow"),
        area=AREA, actions=actions, reason_codes=proposal.reason_codes, urgency=proposal.urgency,
        safe_subset=[i for i in proposal.safe_subset if i in kept])


def plan_to_b(plan, translator):
    """(B's plan, {action_id: why}). An option holding an action B cannot represent is dropped whole."""
    incident = plan.incident_id or f"area-{plan.area}"
    options, refusals, safe = [], {}, []
    for option in plan.options:
        actions = []
        for action in option.actions:
            try:
                actions.append(b.Action(
                    action_id=action.action_id, kind=b.ActionKind(action.kind), ttl_s=action.ttl_s,
                    incident_id=action.incident_id or incident,
                    params=translator.to_guard(action.kind, action.params)))
            except (ValueError, ValidationError) as why:
                refusals[action.action_id] = f"{action.kind}: {why}"
        if len(actions) == len(option.actions):
            options.append(b.ProposalOption(option_id=option.option_id, actions=actions, origin=option.origin))
            safe += [i for i in option.safe_subset if i not in safe]
    return b.InterventionPlan(
        source=plan.source, ts_sim=plan.ts_sim, ts_wall=plan.ts_wall,
        correlation_id=plan.correlation_id or plan.plan_id, provenance=b.Provenance(plan.provenance),
        plan_id=plan.plan_id, incident_id=incident, options=options, safe_subset=safe,
        conflicts_resolved=[c.model_dump() for c in plan.conflicts_resolved], supersedes=plan.supersedes), refusals


def report_to_b(report):
    """None when the report says nothing for an incident: all clear, or suspicious."""
    if report.claim == "clear" or report.suspicious:
        return None
    return b.ObsParsedReport(
        msg_id=report.msg_id, source=report.source, ts_sim=report.ts_sim, ts_wall=report.ts_wall,
        correlation_id=report.correlation_id or report.report_id, provenance=b.Provenance(report.provenance),
        report_id=report.report_id, claim_kind=report.claim, segment_id=report.segment_id,
        severity=SEVERITY[report.severity], parse_confidence=report.parse_confidence,
        duplicate_of=report.duplicate_of)


def response_to_b(response):
    """None for responses the Guard has no input for (standing approvals)."""
    decision = {"approve": "approve", "approve_safe": "approve", "reject": "reject",
                "revert": "revert", "modify_scope": "modify-scope"}.get(response.response)
    if decision is None:
        return None
    return b.OperatorResponse(
        msg_id=response.msg_id, source=response.source, ts_sim=response.ts_sim, ts_wall=response.ts_wall,
        correlation_id=response.correlation_id or response.decision_id,
        provenance=b.Provenance(response.provenance), decision_id=response.decision_id,
        action_ids=response.action_ids, decision=decision, operator_id=response.operator_id,
        reason=response.reason or "")


def advisory_to_world(advisory):
    return world_types.ObsAdvisory(
        msg_id=advisory.msg_id, source=advisory.source, ts_sim=advisory.ts_sim, ts_wall=advisory.ts_wall,
        correlation_id=advisory.correlation_id, provenance=advisory.provenance, segment_id=advisory.segment_id,
        kind=advisory.kind, from_s=advisory.start_sim,
        to_s=NO_END_S if advisory.end_sim is None else advisory.end_sim, source_text=advisory.source_text)


def choice_to_bus(result):
    """`result` is B's ChooseResult. Blocked options are listed with the rules that blocked them."""
    data = to_bus(result.choice).model_dump()
    scores = {s.option_id: {"total": s.total, "breakdown": s.breakdown, "blocked_by": []}
              for s in result.choice.scores}
    for blocked in result.blocked_options:
        scores[blocked.option_id] = {"total": None, "breakdown": {}, "blocked_by": blocked.failed_rules}
    return Foreign(**{**data, "scores": scores})


def guarded_to_bus(decision, originals, urgency=None):
    """`originals` maps action id -> the bus Action of the plan the decision is about."""
    data = decision.model_dump(mode="json")
    data["actions"] = [
        {"action": originals[v.action_id].model_dump(), "tier": v.tier.name,
         "checks": [c.model_dump(mode="json") for c in v.checks]}
        for v in decision.verdicts]
    del data["verdicts"]
    return Foreign(**data, urgency=urgency)


def command_to_world(command, originals, translator):
    """What the executor consumes. Raises Refused if the params cannot be put in its form."""
    data = to_person_a_exec_command_dict(command)
    original = originals.get(command.action.action_id)
    params = original.params if original else command.action.params
    data["action"]["params"] = translator.to_world(command.action.kind.value, params, command.ts_sim,
                                                   command.action.ttl_s)
    return world_types.ExecCommand.model_validate(data)
