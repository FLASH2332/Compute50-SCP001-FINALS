import pytest
from pydantic import ValidationError

from contracts.messages import (
    Action, Conflict, InterventionPlan, InterventionProposal, ObsAdvisory,
    ObsParsedReport, ObsReport, OperatorResponse, PlanOption, SystemHealth, SystemMode,
)

ACT = Action(kind="VMS_FREETEXT", action_id="a1", ttl_s=60, params={"sign_id": "s", "text": "x"})


def _all():
    return [
        SystemHealth(source="bus", ts_sim=1, module="m", status="ok"),
        SystemMode(source="api", ts_sim=1, mode="manual", operator_id="op", reason="r"),
        ObsReport(source="api", ts_sim=1, report_id="r1", raw_text="t", reporter_hash="h", channel="ui"),
        ObsParsedReport(source="coordinator.reports", ts_sim=1, report_id="r1", claim="crash",
                        segment_id="s", severity="high", parse_confidence=0.9, parser="keyword"),
        ObsAdvisory(source="api", ts_sim=1, segment_id="s", kind="roadworks", start_sim=0,
                    end_sim=None, source_text="t", operator_id="op"),
        InterventionProposal(source="brains.signal", ts_sim=1, proposal_id="p", incident_id=None, agent="a",
                             priority_class="flow", area="x", actions=[ACT], reason_codes=["r"],
                             urgency=0.5, safe_subset=["a1"]),
        InterventionPlan(source="coordinator", ts_sim=1, plan_id="pl", incident_id=None, area="x",
                         options=[PlanOption(option_id="o", label="l", actions=[ACT], origin="rules",
                                             source_proposals=["p"], safe_subset=[])],
                         conflicts_resolved=[Conflict(target="junction:j", winner="p", losers=["q"], reason="r")]),
        OperatorResponse(source="api", ts_sim=1, decision_id="d", action_ids=["a1"],
                         response="approve", operator_id="op"),
    ]


def test_every_message_round_trips_json():
    for m in _all():
        assert type(m).model_validate_json(m.model_dump_json()) == m


def test_unknown_field_rejected():
    with pytest.raises(ValidationError):
        ObsReport(source="api", ts_sim=1, report_id="r", raw_text="t", reporter_hash="h",
                  channel="ui", extra_field=1)


def _resp(**kw):
    base = dict(source="api", ts_sim=1, decision_id="d", action_ids=[], operator_id="op")
    return OperatorResponse(**{**base, **kw})


def test_reject_requires_reason():
    with pytest.raises(ValidationError):
        _resp(response="reject", reason=None)
    assert _resp(response="reject", reason="no").reason == "no"


def test_standing_grant_max_2h():
    ok = _resp(response="standing_grant", scope={"kinds": ["VMS_TEMPLATE"]}, duration_s=7200)
    assert ok.duration_s == 7200
    with pytest.raises(ValidationError):
        _resp(response="standing_grant", scope={"kinds": []}, duration_s=7201)
    with pytest.raises(ValidationError):
        _resp(response="standing_grant", scope=None, duration_s=60)


def test_operator_id_required():
    with pytest.raises(ValidationError):
        _resp(response="approve", operator_id="")
