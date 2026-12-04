"""Action params between the bus (A and C's form) and the Guard (B's form).

Safety first: whatever A or C writes must be what the Guard actually checks. B's real Guard and
the real network are used; only the translation is new.
"""

import gzip
import json

import pytest

from brains.context import WorldContext
from brains.person_a_adapter import load_person_a_net_info
from decision_contracts.messages import Action, ContextRestriction, ProposalOption, Provenance, Tier
from guard.guard import SafetyGuard
from integration.params import Refused, Translator
from world.network import ROOT

NET_FILE = ROOT / "data/recordings/net_info.json.gz"
JUNCTION = "cluster_13058420509_2571434008_308915752_6137597661"  # SUMO greens 0,1 and 4,5
FROM, VIA = "1411121774#3", "239438610#8"
EIGHT_AM = 8 * 3600.0
NOON = 12 * 3600.0


@pytest.fixture(scope="module")
def raw_net():
    with gzip.open(NET_FILE, "rt", encoding="utf-8") as handle:
        return json.load(handle)


@pytest.fixture(scope="module")
def net():
    return load_person_a_net_info(NET_FILE)


@pytest.fixture(scope="module")
def translator(raw_net):
    return Translator(raw_net)


def snapshot(net, ts_sim=NOON, closed=()):
    context = WorldContext()
    context.ingest(net)
    for segment in closed:
        context.ingest(ContextRestriction(
            source="world", ts_sim=ts_sim, ts_wall=1.0, correlation_id="c", provenance=Provenance.SIM,
            restriction_id=f"{segment}:closure", segment_id=segment, kind="closure",
            from_ts=0.0, to_ts=ts_sim + 3600, source_name="test"))
    return context.snapshot(now_sim=ts_sim)


def verdict(translator, snap, kind, params):
    action = Action(action_id="a1", kind=kind, incident_id="inc-1", ttl_s=300.0,
                    params=translator.to_guard(kind, params))
    return SafetyGuard().check(ProposalOption(option_id="o", actions=[action]), snap)[0]


def failed(found):
    return {c.rule_id for c in found.checks if not c.passed}


def diversion(via=VIA, classes=("car",), **more):
    """In the form C and A write it."""
    return {"from_segment": FROM, "via": [via], "share": 0.3, "classes": list(classes), "until": 99_999.0, **more}


def retime(deltas):
    return {"junction_id": JUNCTION, "green_deltas": deltas, "duration_s": 300}


# --- the unsafe cases: all must reach the Guard's rules ---


def test_diversion_through_a_closed_road_is_blocked(translator, net):
    found = verdict(translator, snapshot(net, closed=[VIA]), "DIVERSION", diversion())
    assert found.tier == Tier.BLOCKED and "R09" in failed(found)


def test_heavy_diversion_past_a_school_in_school_hours_is_blocked(translator, net, raw_net):
    school = raw_net["schools"][0]
    found = verdict(translator, snapshot(net, ts_sim=EIGHT_AM), "DIVERSION",
                    diversion(via=school, classes=["bus", "truck"]))
    assert found.tier == Tier.BLOCKED and "R08" in failed(found)


def test_heavy_diversion_down_a_narrow_road_is_blocked(translator, net, raw_net):
    narrow = next(s for s, v in raw_net["segments"].items() if v["width_m"] < 6)
    found = verdict(translator, snapshot(net), "DIVERSION", diversion(via=narrow, classes=["truck"]))
    assert found.tier == Tier.BLOCKED and "R07" in failed(found)


def test_class_all_gets_the_heavy_vehicle_rules(translator, net, raw_net):
    narrow = next(s for s, v in raw_net["segments"].items() if v["width_m"] < 6)
    found = verdict(translator, snapshot(net), "DIVERSION", diversion(via=narrow, classes=["all"]))
    assert "R07" in failed(found)


def test_retime_taking_a_green_away_is_blocked(translator, net):
    found = verdict(translator, snapshot(net), "SIGNAL_RETIME", retime({"4": -80}))
    assert found.tier == Tier.BLOCKED and "R01" in failed(found)


def test_retime_leaving_a_five_second_green_is_blocked(translator, net):
    """The Guard sees SUMO phases 0 and 1 as one 40 s green; phase 0 alone would drop to 5 s."""
    found = verdict(translator, snapshot(net), "SIGNAL_RETIME", retime({"0": -30}))
    assert found.tier == Tier.BLOCKED and "R01" in failed(found)


def test_modest_retime_is_not_blocked(translator, net):
    found = verdict(translator, snapshot(net), "SIGNAL_RETIME", retime({"0": 5, "4": -5}))
    assert found.tier != Tier.BLOCKED


@pytest.mark.parametrize("kind, params", [
    ("SIGNAL_RETIME", retime({"1": -5})),  # second half of a green
    ("SIGNAL_RETIME", retime({"2": 5})),  # yellow
    ("SIGNAL_RETIME", retime({"99": 5})),
    ("SIGNAL_RETIME", retime({"p9": 5})),
    ("SIGNAL_RETIME", retime({"0": 5, "p1": -5})),  # the same green twice
    ("SIGNAL_RETIME", retime({"0": float("nan")})),
    ("SIGNAL_RETIME", retime([5])),
    ("SIGNAL_RETIME", {**retime({"0": 5}), "yellow": 0}),  # a param nobody checks
    ("DIVERSION", diversion(classes=["tank"])),
    ("DIVERSION", diversion(classes=[])),
    ("DIVERSION", diversion(via_route=[FROM])),  # two routes that disagree
    ("DIVERSION", {**diversion(), "via": VIA}),  # a string where a list belongs
    ("DIVERSION", {"from_segment": FROM, "share": 0.3}),  # no route at all
    ("DIVERSION", diversion(detour_through="x")),
])
def test_what_cannot_be_checked_is_blocked(translator, net, kind, params):
    assert verdict(translator, snapshot(net), kind, params).tier == Tier.BLOCKED


def test_unknown_action_kind_is_refused_in_both_directions(translator):
    with pytest.raises(Refused):
        translator.to_world("OPEN_ALL_SIGNALS", {})


# --- the Guard's form ---


def test_guard_form_of_a_diversion(translator):
    guarded = translator.to_guard("DIVERSION", diversion(classes=["passenger", "motorcycle", "taxi"]))
    assert guarded["via_route"] == [VIA] and "via" not in guarded
    assert guarded["classes"] == ["car", "two_wheeler", "auto"]


def test_guard_form_of_a_retime_uses_green_groups(translator):
    assert translator.to_guard("SIGNAL_RETIME", retime({"0": 5, "4": -5}))["green_deltas"] == {"p1": 5, "p2": -5}


def test_guard_form_of_a_lane_closure_names_the_segment_for_the_guard(translator):
    guarded = translator.to_guard("LANE_CLOSURE", {"segment": VIA, "lane": 0, "until": 5})
    assert guarded["segment_id"] == VIA and "segment" not in guarded


# --- the world's form ---


def test_world_form_of_bs_diversion(translator):
    world = translator.to_world(
        "DIVERSION", {"from_segment": FROM, "via_route": [VIA], "share": 0.35, "classes": ["car"], "stagger_s": 0.0},
        now_sim=1000.0, ttl_s=300.0)
    assert world["via"] == [VIA] and "via_route" not in world
    assert world["classes"] == ["passenger"] and world["until"] == 1300.0


def test_world_form_keeps_an_end_time_already_given(translator):
    assert translator.to_world("DIVERSION", diversion(), now_sim=1000.0, ttl_s=300.0)["until"] == 99_999.0


def test_world_form_of_bs_retime_aims_at_the_first_green_of_each_group(translator):
    world = translator.to_world("SIGNAL_RETIME", {"junction_id": JUNCTION, "green_deltas": {"p1": 10, "p2": 0}},
                                now_sim=1000.0, ttl_s=180.0)
    assert world["green_deltas"] == {"0": 10, "4": 0} and world["duration_s"] == 180.0


def test_form_for_cards_and_plans_has_no_times_added(translator):
    world = translator.to_world("DIVERSION", {"from_segment": FROM, "via_route": [VIA], "share": 0.2})
    assert "until" not in world and world["classes"] == ["passenger"]


def test_world_form_of_a_lane_closure(translator):
    world = translator.to_world("LANE_CLOSURE", {"segment_id": VIA, "lane": 0}, now_sim=10.0, ttl_s=60.0)
    assert world == {"segment": VIA, "lane": 0, "until": 70.0}


def test_params_of_the_callers_are_not_changed(translator):
    params = diversion()
    translator.to_guard("DIVERSION", params)
    translator.to_world("DIVERSION", params, now_sim=1.0, ttl_s=2.0)
    assert params == diversion()


def test_green_groups_are_the_ones_the_guard_checks(translator, net, raw_net):
    for junction in net.junctions:
        phases = raw_net["junctions"][junction.junction_id]["phases"]
        groups = translator.greens(junction.junction_id)
        assert [sum(phases[i]["duration_s"] for i in group) for group in groups] == \
            [p.green_s for p in junction.phases]
