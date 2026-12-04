"""The whole chain on the real simulation: an ambulance appears, B's agent proposes a corridor, C's
coordinator merges it, B's Guard asks for approval, and A's executor carries out what is allowed.

One part is a stand-in: the look-ahead (`Better`, from test_bridge). The real one does not finish
inside B's 8 s limit here, and B never chooses an option it could not evaluate.

Crash scenarios are not covered: B's detector raises no incident on the real simulation.
"""

import asyncio
import time

import pytest

from contracts.config import load_app_config
from integration.run import System, parse_args
from test_bridge import Better


async def until(found, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = found()
        if value:
            return value
        await asyncio.sleep(0.1)
    raise AssertionError(f"no {what} within {seconds} s")


@pytest.fixture
async def ambulance(tmp_path):
    """A running system with an approval card for the ambulance's corridor."""
    cfg = load_app_config("config/app.yaml")
    cfg["paths"].update(log_dir=str(tmp_path / "logs"), trace_db=str(tmp_path / "trace.sqlite"),
                        playbook_db=str(tmp_path / "playbook.sqlite"))
    args = parse_args(["--scenario", "S05", "--speed", "2", "--llm", "off", "--no-twin", "--no-ui"])
    system = System()
    heard = []
    try:
        await system.start(args, cfg, evaluator=Better())
        system.bus.subscribe("exec.*", heard.append, "test")
        system.live.trigger({"type": "ambulance", "id": "amb0", "from": "1303068639#0",
                             "to": "150510724#0", "priority": 1})
        cards = await until(system.desk.cards, 60, "approval card")
        yield system, cards[0], heard
    finally:
        await system.close()


def of(heard, topic):
    return [m for m in heard if m.type == topic]


async def test_approved_corridor_is_applied_by_the_executor(ambulance):
    system, card, heard = ambulance
    assert [a["kind"] for a in card["actions"]] == ["GREEN_CORRIDOR"]
    assert of(heard, "exec.command") == []  # nothing runs before the answer

    status, _ = system.desk.respond(
        {"decision_id": card["decision_id"], "response": "approve", "operator_id": "asha"})
    assert status == 200
    result = (await until(lambda: of(heard, "exec.result"), 60, "exec.result"))[0]

    command = of(heard, "exec.command")[0]
    assert (command.source, command.authorised_by) == ("guard", "operator:asha")
    assert (result.status, result.action_id) == ("applied", command.action.action_id), result.detail


async def test_rejected_corridor_runs_nothing(ambulance):
    system, card, heard = ambulance
    system.desk.respond(
        {"decision_id": card["decision_id"], "response": "reject", "operator_id": "asha", "reason": "no"})
    system.bridge.clock = lambda: time.time() + 3600  # long past the card's deadline
    await asyncio.sleep(3)
    assert of(heard, "exec.command") == [] and of(heard, "exec.result") == []


async def test_ignored_corridor_card_runs_the_safe_part_at_its_deadline(ambulance):
    system, card, heard = ambulance
    result = (await until(lambda: of(heard, "exec.result"), 90, "exec.result after the deadline"))[0]
    command = of(heard, "exec.command")[0]
    assert command.authorised_by == "timeout_fallback" and time.time() >= card["deadline_ts_wall"] - 1
    assert result.status == "applied", result.detail
