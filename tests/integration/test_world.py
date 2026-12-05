"""All of A's modules running in one thread, spoken to from outside it."""

import time

import pytest

from integration.world import LiveWorld
from world.messages import Action, ExecCommand, ObsAdvisory

SEGMENT = "239438610#8"


class Heard(list):
    def __call__(self, message):
        self.append(message)

    def wait(self, wanted, seconds=60):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for message in list(self):
                if wanted(message):
                    return message
            time.sleep(0.05)
        raise AssertionError(f"not heard; got {sorted({m.type for m in self})}")


@pytest.fixture
def running():
    heard = Heard()
    live = LiveWorld(heard, scenario="offpeak", seed=1, paced=False, twin=False)
    live.start()
    yield live, heard
    live.stop()


def command(source="guard", action_id="a1"):
    return ExecCommand(
        source=source, ts_sim=0.0, correlation_id="c1", decision_id="d1", authorised_by="auto",
        action=Action(kind="VMS_TEMPLATE", action_id=action_id, ttl_s=300.0,
                      params={"sign_id": SEGMENT, "template_id": "RAIN_SLOW", "slots": {"speed_kmh": "40"}}))


def test_every_world_module_speaks(running):
    _, heard = running
    for topic in ("road.state", "context.road", "obs.weather", "system.health"):
        heard.wait(lambda m: m.type == topic)


def test_command_from_another_thread_is_applied(running):
    live, heard = running
    live.deliver(command())
    assert heard.wait(lambda m: m.type == "exec.result").status == "applied"


def test_command_not_from_the_guard_is_refused(running):
    live, heard = running
    live.deliver(command(source="brains.routing"))
    assert heard.wait(lambda m: m.type == "exec.result").status == "refused"


def test_advisory_becomes_a_restriction(running):
    live, heard = running
    live.deliver(ObsAdvisory(source="api", ts_sim=live.now, segment_id=SEGMENT, kind="closure", from_s=0.0,
                             to_s=1e9, source_text="police"))
    found = heard.wait(lambda m: m.type == "context.restriction" and m.segment_id == SEGMENT)
    assert found.kind == "closure" and found.active


async def test_look_ahead_runs_from_outside_the_world_thread(running):
    live, heard = running
    results = await live.evaluate_plan("plan-1", [{"option_id": "o1", "actions": []}], horizon_s=30, timeout_s=60)
    assert [(r.option_id, r.status) for r in results] == [("do_nothing", "ok"), ("o1", "ok")]
    heard.wait(lambda m: m.type == "eval.result" and m.option_id == "o1")


def test_a_failed_start_is_raised_to_the_caller():
    with pytest.raises(Exception):
        LiveWorld(lambda m: None, scenario="no_such_profile", paced=False, twin=False).start()


def test_twin_runs_beside_the_live_world():
    heard = Heard()
    live = LiveWorld(heard, scenario="offpeak", seed=1, paced=False, twin=True)
    live.start()
    try:
        heard.wait(lambda m: m.type == "twin.kpi", seconds=120)
    finally:
        live.stop()


def test_scenario_report_and_advisory_events_work_through_trigger(running):
    live, heard = running
    live.trigger({"type": "report", "id": "rep-t1", "text": "water on the road", "sender": "t"})
    live.trigger({"type": "advisory", "id": "adv-t1", "segment": SEGMENT, "kind": "closure", "text": "police"})
    report = heard.wait(lambda m: m.type == "obs.report")
    assert (report.report_id, report.source, report.channel) == ("rep-t1", "world", "scenario")
    found = heard.wait(lambda m: m.type == "context.restriction" and m.segment_id == SEGMENT)
    assert found.kind == "closure" and found.active
