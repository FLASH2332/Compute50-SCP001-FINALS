from contracts.messages import SystemHealth
from coordinator.views import GuardedView, IncidentView, view


def test_views_accept_dict_and_model():
    d = {"type": "event.incident", "incident_id": "i", "kind": "crash", "segment_id": "s",
         "status": "SUSPECTED", "confidence": 0.5, "evidence": [{"source_type": "loop", "ref": "x"}],
         "unknown_extra": 1}
    v = view(d)
    assert isinstance(v, IncidentView) and v.evidence[0].source_type == "loop"
    assert view(SystemHealth(source="bus", ts_sim=0, module="m", status="ok")) is None
    assert view({"type": "nope"}) is None


def test_guarded_view_reads_nested_actions():
    v = view({"type": "decision.guarded", "decision_id": "d", "plan_id": "p", "option_id": "o",
              "actions": [{"action": {"action_id": "a", "kind": "VSL", "params": {}}, "tier": "APPROVE",
                           "checks": [{"rule_id": "R01", "passed": True}]}]})
    assert isinstance(v, GuardedView) and v.actions[0].checks[0].rule_id == "R01"
