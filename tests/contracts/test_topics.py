from contracts.topics import TOPICS, may_publish


def test_only_guard_may_publish_exec_command():
    assert may_publish("guard", "exec.command")
    for src in ("brains.signal", "coordinator", "api"):
        assert not may_publish(src, "exec.command")
    assert not may_publish("guard", "no.such.topic")


def test_world_sources_allowed():
    assert may_publish("world", "road.state")
    assert may_publish("world.sensors", "safety.conflicts")


def test_proposals_from_brains_and_coordinator_and_health_from_anyone():
    assert may_publish("brains.routing", "intervention.proposal")
    assert may_publish("coordinator.adversarial", "intervention.proposal")
    assert not may_publish("api", "intervention.proposal")
    assert may_publish("anything", "system.health")


def test_state_topics():
    assert TOPICS["road.state"].kind == "state"
    assert TOPICS["decision.guarded"].kind == "event"
