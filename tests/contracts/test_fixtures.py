import gzip
import json
import subprocess
import sys
from pathlib import Path

import pytest

from contracts import messages
from contracts.config import load_app_config
from contracts.fixtures import Foreign, load
from contracts.topics import may_publish

FIX = Path("fixtures")
NAMES = ["S02", "S03", "S05", "S07", "S14", "S15", "S17", "S19", "S23"]
NET = json.load(gzip.open("data/recordings/net_info.json.gz", "rt", encoding="utf-8"))
C_CLASSES = {c.model_fields["type"].default for c in vars(messages).values()
             if isinstance(c, type) and issubclass(c, messages.Envelope) and c is not messages.Envelope}
SEG_KEYS = {"segment_id", "from_segment", "segment", "sign_id", "destination", "location"}
SEG_LIST_KEYS = {"via", "segments"}


def _walk(o, segs, juncs):
    if isinstance(o, dict):
        for k, v in o.items():
            if k in SEG_KEYS and isinstance(v, str):
                segs.add(v)
            elif k in SEG_LIST_KEYS and isinstance(v, list):
                segs.update(x for x in v if isinstance(x, str))
            elif k == "junction_id":
                juncs.add(v)
            elif k == "junction_ids":
                juncs.update(v)
            _walk(v, segs, juncs)
    elif isinstance(o, list):
        for x in o:
            _walk(x, segs, juncs)


@pytest.mark.parametrize("name", NAMES)
def test_fixtures_validate_against_schema(name):
    msgs = load(FIX / f"{name}.jsonl")
    assert msgs
    for m in msgs:
        assert (type(m) is Foreign) == (m.type not in C_CLASSES)
        assert may_publish(m.source, m.type), (m.type, m.source)


def test_fixture_ids_exist_in_net():
    for name in NAMES:
        for line in (FIX / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
            m = json.loads(line)
            segs, juncs = set(), set()
            _walk(m, segs, juncs)
            if m["type"] == "road.state":
                segs.update(m["segments"])
                juncs.update(m["junctions"])
            assert segs <= set(NET["segments"]), (name, segs - set(NET["segments"]))
            assert juncs <= set(NET["junctions"]), (name, juncs - set(NET["junctions"]))


def test_build_is_deterministic():
    before = {p.name: p.read_bytes() for p in FIX.glob("*") if p.suffix in (".jsonl", ".json")}
    subprocess.run([sys.executable, "fixtures/build.py"], check=True)
    after = {p.name: p.read_bytes() for p in FIX.glob("*") if p.suffix in (".jsonl", ".json")}
    assert before == after


def test_s02_has_full_chain():
    msgs = load(FIX / "S02.jsonl")
    types = [m.type for m in msgs]
    expected = ["road.state", "event.incident", "intervention.proposal", "eval.result",
                "decision.choice", "decision.guarded", "exec.command", "exec.result", "outcome.measure"]
    assert [types.index(t) for t in expected] == sorted(types.index(t) for t in expected)
    assert types.count("event.incident") == 2 and types.count("intervention.proposal") == 3
    assert {m.correlation_id for m in msgs if m.type != "road.state"} == {"inc-S02-1"}
    assert [m.ts_sim for m in msgs] == sorted(m.ts_sim for m in msgs)
    assert all(m.ts_wall == 1764835200 + m.ts_sim for m in msgs)


def test_no_fixture_contains_a_plan():
    # The real Coordinator publishes intervention.plan during replay (tests/c/test_fixture_plans.py).
    for path in FIX.glob("S*.jsonl"):
        assert all(m.type != "intervention.plan" for m in load(path)), path.name


def test_s15_guarded_blocked():
    g = next(m for m in load(FIX / "S15.jsonl") if m.type == "decision.guarded")
    blocked = [a for a in g.actions if a["tier"] == "BLOCKED"]
    assert any(c["rule_id"] == "R01" and not c["passed"] for a in blocked for c in a["checks"])


def test_s07_option_blocked_by_r08():
    c = next(m for m in load(FIX / "S07.jsonl") if m.type == "decision.choice")
    assert any("R08" in s["blocked_by"] for s in c.scores.values())
    assert c.scores[c.chosen_option_id]["blocked_by"] == []


def test_landmarks_point_to_fixture_segments():
    marks = load_app_config()["reports"]["landmarks"]
    assert len(marks) == 3
    used = set()
    for name in NAMES:
        _walk([json.loads(x) for x in (FIX / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()], used, set())
    assert set(marks.values()) <= used


def test_net_small_subset_of_net():
    small = json.loads((FIX / "net_small.json").read_text(encoding="utf-8"))
    assert set(small) == set(NET) and len(small["junctions"]) == 7
    assert set(small["segments"]) <= set(NET["segments"])
    assert (FIX / "net_small.json").stat().st_size < 1_500_000
