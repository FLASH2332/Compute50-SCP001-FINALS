from api.approvals import ApprovalDesk
from bus.bus import Bus
from contracts.fixtures import Foreign


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def guarded(did="dec-1", inc="inc-1", tier="APPROVE", urgency=0.5, conf=0.8, timeout=120.0, ts=1.0):
    def act(aid, kind, t):
        return {"action": {"kind": kind, "action_id": aid, "ttl_s": 300.0, "incident_id": inc, "params": {}},
                "tier": t, "checks": [{"rule_id": "R01", "passed": True, "margin": 1.0, "detail": "ok"}]}

    return Foreign(type="decision.guarded", source="guard", ts_sim=ts, msg_id=f"{did}-m", correlation_id=inc,
                   decision_id=did, plan_id="p", option_id="o", incident_id=inc,
                   actions=[act(f"{did}-div", "DIVERSION", tier), act(f"{did}-vms", "VMS_TEMPLATE", "AUTO")],
                   confidence=conf, timeout_s=timeout, fallback_action_ids=[f"{did}-vms"], urgency=urgency)


def incident(status, inc="inc-1"):
    return Foreign(type="event.incident", source="brains.incident", ts_sim=5.0, correlation_id=inc,
                   incident_id=inc, kind="crash", segment_id="s1", status=status)


async def setup(*msgs):
    bus, clock = Bus(), Clock()
    desk = ApprovalDesk(bus, clock)
    desk.attach()
    for m in msgs:
        bus.publish(m)
    await bus.drain()
    return bus, desk, clock


def ask(desk, did="dec-1", response="approve", op="op1", **kw):
    return desk.respond({"decision_id": did, "response": response, "operator_id": op, **kw})


def responses(bus, cid="inc-1"):
    return [m for m in bus.history(cid) if m.type == "operator.response"]


async def test_double_click_sends_one_response():
    bus, desk, _ = await setup(guarded())
    assert ask(desk) == (200, {"status": "accepted"})
    assert ask(desk)[0] == 409
    await bus.drain()
    assert len(responses(bus)) == 1 and responses(bus)[0].action_ids == ["dec-1-div"]


async def test_late_click_shows_already_handled():
    _, desk, clock = await setup(guarded(timeout=60))
    clock.t += 61
    status, body = ask(desk)
    assert status == 409 and body["status"] == "already_handled" and body["by"] == "timeout"


async def test_card_removed_when_superseded():
    _, desk, _ = await setup(guarded("dec-1", ts=1), guarded("dec-2", ts=2))
    assert [c["decision_id"] for c in desk.cards()] == ["dec-2"]
    assert desk.get("dec-1")["status"] == "superseded"


async def test_card_withdrawn_when_incident_cleared():
    _, desk, _ = await setup(guarded(), incident("CLEARED"))
    assert desk.cards() == [] and desk.get("dec-1")["status"] == "withdrawn"


async def test_reject_requires_reason():
    bus, desk, _ = await setup(guarded())
    assert ask(desk, response="reject")[0] == 400
    assert len(desk.cards()) == 1  # still answerable
    assert ask(desk, response="reject", reason="school out")[0] == 200
    assert desk.get("dec-1")["status"] == "rejected"


async def test_two_operators_first_response_wins_second_told():
    bus, desk, _ = await setup(guarded())
    assert ask(desk, op="alice")[0] == 200
    status, body = ask(desk, op="bob", response="reject", reason="no")
    assert status == 409 and body["by"] == "alice"
    assert desk.get("dec-1")["attempts"][0]["operator_id"] == "bob"
    await bus.drain()
    assert [m.operator_id for m in responses(bus)] == ["alice"]


async def test_countdown_uses_server_time():
    _, desk, clock = await setup(guarded(timeout=90))
    assert desk.cards()[0]["deadline_ts_wall"] == 1000.0 + 90
    clock.t = 1000.0 + 91
    assert desk.cards() == [] and desk.get("dec-1")["status"] == "timed_out"


async def test_on_timeout_text():
    _, desk, _ = await setup(guarded("a", conf=0.8), guarded("b", inc="inc-2", conf=0.5))
    assert desk.get("a")["on_timeout"] == "runs safe part: VMS_TEMPLATE"
    assert desk.get("b")["on_timeout"] == "nothing runs, escalated"


async def test_revert_allowed_without_pending_card():
    bus, desk, _ = await setup(guarded(tier="AUTO"))  # nothing needs a human: no card
    assert desk.cards() == []
    assert ask(desk, response="revert", action_ids=["dec-1-vms"])[0] == 200
    assert ask(desk)[0] == 409  # approving has no card to land on
    assert ask(desk, did="nope", response="revert")[0] == 404
    await bus.drain()
    assert [m.response for m in responses(bus)] == ["revert"]


async def test_cards_sorted_urgency_then_age():
    _, desk, clock = await setup(guarded("a", "i1", urgency=0.2))
    clock.t += 1
    bus = desk.bus
    for m in (guarded("b", "i2", urgency=0.9), guarded("c", "i3", urgency=0.9), guarded("d", "i4", urgency=0.5)):
        bus.publish(m)
        clock.t += 1
        await bus.drain()
    assert [c["decision_id"] for c in desk.cards()] == ["b", "c", "d", "a"]


async def test_card_has_spec_fields():
    _, desk, _ = await setup(guarded())
    c = desk.cards()[0]
    assert [a["safe"] for a in c["actions"]] == [False]  # the safe action is AUTO, so not on the card
    assert c["rules_passed"] == 1 and c["info_lines"] and c["status"] == "pending"
    assert desk.respond({"decision_id": "dec-1", "response": "approve"})[0] == 400  # no operator
