import copy

import pytest

from coordinator.explainer import Explainer
from coordinator.llm_client import LLMFailure

DIVERT = {"kind": "DIVERSION", "action_id": "act-S07-divert", "ttl_s": 300.0, "incident_id": "inc-S07-1",
          "params": {"from_segment": "1411121774#3", "via": ["239438610#8"], "share": 0.3}}
VMS = {"kind": "VMS_TEMPLATE", "action_id": "act-S07-vms", "ttl_s": 300.0, "incident_id": "inc-S07-1",
       "params": {"sign_id": "239438610#8", "template_id": "INCIDENT_AHEAD"}}
CHECK_OK = {"rule_id": "R01", "passed": True, "margin": 20.0, "detail": "min green kept"}
CHECK_R08 = {"rule_id": "R08", "passed": False, "margin": -50.0, "detail": "school zone on path at 15:00"}


def base():
    return {
        "correlation_id": "inc-S07-1",
        "incident": {"incident_id": "inc-S07-1", "kind": "crash", "segment_id": "1411121774#3",
                     "status": "CONFIRMED", "confidence": 0.9},
        "trigger": None, "evidence": [], "reports": [], "forecast": None, "plan": {"plan_id": "plan-S07-1"},
        "options": [
            {"option_id": "opt-divert", "label": "Divert past the school", "origin": "rules", "actions": [DIVERT],
             "eval": None, "score": {"total": 0.4, "breakdown": {}}, "blocked_by": ["R08"]},
            {"option_id": "opt-vms", "label": "Message signs only", "origin": "rules", "actions": [VMS],
             "eval": {"delay_s": 110.0, "queue_veh": 8}, "score": {"total": 0.72, "breakdown": {}}, "blocked_by": []}],
        "conflicts_resolved": [],
        "choice": {"plan_id": "plan-S07-1", "chosen_option_id": "opt-vms",
                   "scores": {"opt-divert": {"total": 0.4, "blocked_by": ["R08"]}, "opt-vms": {"total": 0.72, "blocked_by": []}}},
        "guarded": {"decision_id": "dec-S07-1", "confidence": 0.82, "timeout_s": 120.0,
                    "actions": [{"action": VMS, "tier": "AUTO", "checks": [CHECK_OK]},
                                {"action": DIVERT, "tier": "BLOCKED", "checks": [CHECK_OK, CHECK_R08]}]},
        "responses": [], "commands": [], "results": [], "outcome": None, "overrides": [], "timeline": []}


class FakeLLM:
    mode = "live"

    def __init__(self, text=None, exc=None):
        self.text, self.exc, self.calls = text, exc, []

    async def structured(self, task, input, schema, timeout_s):
        self.calls.append((task, input))
        if self.exc:
            raise self.exc
        return schema.model_validate({"text": self.text})


def tpl(trace):
    return Explainer(FakeLLM(exc=LLMFailure("off"))).template(trace)


def test_template_covers_blocked_and_rejected():
    t = base()
    text = tpl(t)
    assert "Message signs only" in text and "0.72" in text and "Divert past the school" in text
    assert "R08" in text and "school zone on path at 15:00" in text
    t["guarded"]["actions"][1]["tier"] = "APPROVE"
    t["responses"] = [{"response": "reject", "operator_id": "op-7", "reason": "road works already there"}]
    text = tpl(t)
    assert "op-7" in text and "rejected" in text and "road works already there" in text


def test_explanation_names_failed_rule():
    text = tpl(base())
    assert "R08" in text and "R01" not in text  # passed checks are not blamed


def test_template_other_states():
    t = base()
    t["guarded"]["actions"][1]["tier"] = "APPROVE"
    assert "waiting" in tpl(t).lower() and "120" in tpl(t)
    t["commands"] = [{"decision_id": "dec-S07-1", "authorised_by": "guard.timeout", "action": VMS}]
    assert "timed out" in tpl(t).lower()
    t["responses"] = [{"response": "approve", "operator_id": "op-2", "reason": None}]
    t["commands"] = [{"decision_id": "dec-S07-1", "authorised_by": "op-2", "action": VMS}]
    t["outcome"] = {"decision_id": "dec-S07-1", "verdict": "improved"}
    text = tpl(t)
    assert "approved" in text and "op-2" in text and "improved" in text
    none = {"correlation_id": "inc-9", "incident": None, "options": [], "choice": None, "guarded": None, "responses": []}
    assert "no action" in tpl(none).lower()
    nochoice = base() | {"choice": {"plan_id": "p", "chosen_option_id": None, "scores": {}}, "guarded": None}
    assert "no action" in tpl(nochoice).lower()


async def test_valid_paraphrase_accepted():
    llm = FakeLLM("The crash on 1411121774#3 was handled with Message signs only (score 0.72). R08 blocked the diversion.")
    out = await Explainer(llm).explain(base())
    assert out["source"] == "llm" and out["text"].startswith("The crash")
    task, inp = llm.calls[0]
    assert task == "explain" and inp == {"draft": Explainer(llm).template(base())}


async def test_extra_number_discards_llm_text():
    out = await Explainer(FakeLLM("Message signs only saved 45 minutes of delay.")).explain(base())
    assert out["source"] == "template" and "45" not in out["text"]


async def test_wrong_segment_discards_llm_text():
    for bad in ("The crash on 999999#2 was handled.", "Rule R12 blocked the diversion.", "Action act-S07-fake ran."):
        out = await Explainer(FakeLLM(bad)).explain(base())
        assert out["source"] == "template", bad


async def test_llm_failure_returns_template():
    ex = Explainer(FakeLLM(exc=LLMFailure("timeout")))
    out = await ex.explain(base())
    assert out == {"text": ex.template(base()), "source": "template"}
    out = await Explainer(FakeLLM(exc=RuntimeError("boom"))).explain(base())
    assert out["source"] == "template"


async def test_template_text_itself_passes_the_check():
    t = base()
    t["responses"] = [{"response": "reject", "operator_id": "op-7", "reason": "road works"}]
    ex = Explainer(FakeLLM(None))
    ex.llm.text = ex.template(t)
    assert (await ex.explain(t))["source"] == "llm"


@pytest.mark.parametrize("junk", ["", "   "])
async def test_empty_llm_text_falls_back(junk):
    assert (await Explainer(FakeLLM(junk)).explain(copy.deepcopy(base())))["source"] == "template"
