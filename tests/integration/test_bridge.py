"""B's pipeline and Guard behind C's bus and approval desk.

Real bus, desk, pipeline, Guard and network. Only the look-ahead is a stand-in that always finds an
option better than doing nothing, so that what is tested is what happens to a chosen option.
"""

import pytest

import contracts.messages as bus_types
import world.messages as world_types
from api.approvals import ApprovalDesk
from brains.person_a_adapter import load_person_a_net_info
from brains.pipeline import DecisionPipeline
from bus.bus import Bus
from contracts.fixtures import Foreign
from decision_contracts import messages as b
from integration.params import Translator
from integration.run import BrainBridge, raw_net_info
from world.network import ROOT

NOON = 43_200.0
FROM, VIA = "1411121774#3", "239438610#8"


class Better:
    """Every option beats doing nothing."""

    async def evaluate_plan(self, plan_id, options, horizon_s, timeout_s):
        ids = ["do_nothing"] + [o.option_id for o in options if o.option_id != "do_nothing"]
        return [await self.evaluate(plan_id, b.ProposalOption(option_id=i), horizon_s, timeout_s) for i in ids]

    async def evaluate(self, plan_id, option, horizon_s, timeout_s):
        return b.EvalResult(
            source="evaluator", ts_sim=NOON, ts_wall=1.0, correlation_id=plan_id, provenance=b.Provenance.SYNTHETIC,
            plan_id=plan_id, option_id=option.option_id, status="ok", horizon_s=horizon_s,
            delay_s=100.0 if option.option_id == "do_nothing" else 50.0)


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


class System:
    def __init__(self, net, translator):
        self.bus, self.clock, self.heard = Bus(), Clock(), []
        self.desk = ApprovalDesk(self.bus, clock=self.clock)
        self.desk.attach()
        self.pipeline = DecisionPipeline.for_silk_board(Better(), net_info=net)
        self.bridge = BrainBridge(self.bus, self.pipeline, translator, clock=self.clock)
        self.bridge.attach()
        self.bus.subscribe("*", self.heard.append, "test")
        self.junctions = [j.junction_id for j in net.junctions]

    async def say(self, message):
        assert self.bus.publish(message)
        await self.bus.drain()

    def of(self, topic):
        return [m for m in self.heard if m.type == topic]

    def commands(self):
        return [m.action.kind for m in self.of("exec.command")]

    async def answer(self, kind, **more):
        card = self.desk.cards()[0]
        status, _ = self.desk.respond(
            {"decision_id": card["decision_id"], "response": kind, "operator_id": "asha", **more})
        await self.bus.drain()
        return status

    async def time_passes(self, seconds):
        self.clock.now += seconds
        self.bridge.check_timeouts()
        await self.bus.drain()

    def diversion(self, action_id="act-div", via=VIA):
        return bus_types.Action(kind="DIVERSION", action_id=action_id, ttl_s=300.0, incident_id="inc-1",
                                params={"from_segment": FROM, "via": [via], "share": 0.3, "classes": ["car"]})

    def sign(self):
        return bus_types.Action(kind="VMS_TEMPLATE", action_id="act-vms", ttl_s=300.0, incident_id="inc-1",
                                params={"sign_id": VIA, "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}})

    def corridor(self, action_id="act-cor"):
        return bus_types.Action(kind="GREEN_CORRIDOR", action_id=action_id, ttl_s=180.0, incident_id="ev-amb",
                                params={"vehicle_id": "amb", "junction_ids": self.junctions[:2], "max_hold_s": 25.0})

    async def plan(self, *actions, safe=(), plan_id="plan-1"):
        incident = actions[0].incident_id
        option = bus_types.PlanOption(option_id=f"{plan_id}-full", label="Full response", actions=list(actions),
                                      origin="rules", source_proposals=[], safe_subset=list(safe))
        await self.say(bus_types.InterventionPlan(
            source="coordinator", ts_sim=NOON, correlation_id=incident, plan_id=plan_id, incident_id=incident,
            area="corridor", options=[option], conflicts_resolved=[]))


@pytest.fixture(scope="module")
def net():
    return load_person_a_net_info(ROOT / "data/recordings/net_info.json.gz")


@pytest.fixture
async def system(net):
    made = System(net, Translator(raw_net_info()))
    yield made
    made.bus.close()


async def test_plan_gives_a_card_and_runs_only_what_needs_no_person(system):
    await system.plan(system.diversion(), system.sign())
    assert len(system.of("decision.choice")) == 1 and len(system.of("decision.guarded")) == 1
    card = system.desk.cards()[0]
    assert [a["kind"] for a in card["actions"]] == ["DIVERSION"]
    assert card["actions"][0]["params"]["via"] == [VIA]
    assert system.commands() == ["VMS_TEMPLATE"]


async def test_approval_sends_the_command_in_the_worlds_form(system):
    await system.plan(system.diversion())
    assert system.commands() == [] and await system.answer("approve") == 200
    command = system.of("exec.command")[0]
    assert isinstance(command, world_types.ExecCommand) and command.source == "guard"
    assert command.authorised_by == "operator:asha"
    assert command.action.params["via"] == [VIA] and command.action.params["classes"] == ["passenger"]
    assert command.action.params["until"] == command.ts_sim + 300.0


async def test_rejection_runs_nothing_even_after_the_deadline(system):
    await system.plan(system.corridor(), safe=["act-cor"])
    await system.answer("reject", reason="no")
    await system.time_passes(600)
    assert system.commands() == []


async def test_nothing_runs_before_the_deadline_then_only_the_safe_part(system):
    await system.plan(system.corridor(), system.diversion().model_copy(update={"incident_id": "ev-amb"}),
                      safe=["act-cor", "act-div"])
    await system.time_passes(29)
    assert system.commands() == []
    await system.time_passes(2)
    assert system.commands() == ["GREEN_CORRIDOR"]  # a diversion is never run on a timeout
    assert system.of("exec.command")[0].authorised_by == "timeout_fallback"
    assert any(m.module == "guard.escalation" for m in system.of("system.health"))
    await system.time_passes(600)
    assert system.commands() == ["GREEN_CORRIDOR"]


async def test_a_superseded_decision_never_runs_on_timeout(system):
    await system.plan(system.corridor(), safe=["act-cor"])
    await system.plan(system.corridor("act-cor2"), plan_id="plan-2")  # nothing in it is safe
    await system.time_passes(600)
    assert system.commands() == []


async def test_diversion_through_a_road_the_world_closed_is_blocked(system):
    await system.say(world_types.ContextRestriction(
        source="world", ts_sim=NOON, segment_id=VIA, kind="closure", from_s=0.0, to_s=1e9,
        source_text="police", active=True))
    await system.plan(system.diversion())
    choice = system.of("decision.choice")[0]
    assert "R09" in choice.scores["plan-1-full"]["blocked_by"]
    assert system.desk.cards() == [] and system.commands() == []


async def test_revert_is_reported_as_not_connected(system):
    await system.plan(system.diversion())
    await system.answer("approve")
    decision = system.of("exec.command")[0].decision_id
    system.desk.respond({"decision_id": decision, "response": "revert", "operator_id": "asha",
                         "action_ids": ["act-div"]})
    await system.bus.drain()
    assert len(system.of("exec.command")) == 1
    assert any("revert" in m.detail for m in system.of("system.health") if m.module == "integration")


async def test_manual_mode_runs_nothing_by_itself(system):
    await system.say(bus_types.SystemMode(source="api", ts_sim=NOON, mode="manual", operator_id="asha", reason="x"))
    await system.plan(system.sign())
    await system.time_passes(600)
    assert system.commands() == []


async def test_an_ambulance_gets_a_proposal_from_bs_agent(system, net):
    start = next(s for s in net.segments if s.segment_id == FROM)
    goal = system.pipeline.edge_by_id[VIA]
    await system.say(world_types.ObsEmergency(
        source="world", ts_sim=NOON, vehicle_id="amb", kind="ambulance", position=tuple(start.geometry[0]),
        destination=goal.segment_id, priority=1))
    proposals = system.of("intervention.proposal")
    assert [p.source for p in proposals] == ["brains.emergency"]
    assert proposals[0].priority_class == "emergency"


async def test_an_incident_on_the_bus_sets_the_confidence_of_its_plan(system):
    await system.say(Foreign(
        type="event.incident", source="brains.test", ts_sim=NOON, correlation_id="inc-1", incident_id="inc-1",
        kind="crash", segment_id=FROM, status="CONFIRMED", confidence=0.9, evidence=[]))
    await system.plan(system.diversion())
    assert system.of("decision.guarded")[0].confidence == 0.9


async def test_a_plan_for_an_unknown_incident_has_low_confidence(system):
    await system.plan(system.diversion())
    assert system.of("decision.guarded")[0].confidence < 0.6
