"""E2E API tests against the FastAPI Person B server."""

from __future__ import annotations

from fastapi.testclient import TestClient

from demo_b.server import app


def test_e2e_scenarios_and_double_approve_refusal() -> None:
    client = TestClient(app)

    r = client.post("/api/scenario/RESET")
    assert r.status_code == 200

    # S02 Crash
    s02 = client.post("/api/scenario/S02").json()
    assert len(s02["incidents"]) == 1
    assert len(s02["executed_commands"]) >= 2  # VMS + advisory/retime auto
    assert len(s02["pending_decisions"]) == 1  # Diversion awaits approval

    # Approve diversion
    dec = s02["pending_decisions"][0]
    action_ids = [v["action_id"] for v in dec["verdicts"] if v["tier"] in (2, 3)]
    ap1 = client.post(
        "/api/approve",
        json={"decision_id": dec["decision_id"], "action_ids": action_ids, "decision": "approve", "operator_id": "op-1"},
    ).json()
    assert any(c["action"]["action_id"] == action_ids[0] for c in ap1["executed_commands"])

    # Double approve -> refused as already handled
    ap2 = client.post(
        "/api/approve",
        json={"decision_id": dec["decision_id"], "action_ids": action_ids, "decision": "approve", "operator_id": "op-1"},
    ).json()
    assert any(ref["reason"] == "already handled" for ref in ap2["refusals"])

    # S07 School zone HGV blocked
    s07 = client.post("/api/scenario/S07").json()
    assert any(b["scenario"] == "S07" and "R08" in b["rules"] for b in s07["blocked_records"])

    # S15 Illegal LLM blocked
    s15 = client.post("/api/scenario/S15").json()
    assert any(b["scenario"] == "S15" for b in s15["blocked_records"])

    # S03 Fake report refused (no new incident)
    s03 = client.post("/api/scenario/S03").json()
    assert len(s03["incidents"]) == 1

    # S09 Heavy rain -> risk alert + replan
    s09 = client.post("/api/scenario/S09").json()
    assert len(s09["risk_events"]) >= 1
    assert s09["risk_events"][0]["alert"] is True
    assert any("replan=True" in t["detail"] for t in s09["trace_log"])

    # S22 Clear incident -> reverse-order revert
    s22 = client.post("/api/scenario/S22").json()
    assert len(s22["incidents"]) == 0
    assert len(s22["reverted_actions"]) >= 1

    # SILKBOARD Person A AM-peak replay
    sb = client.post("/api/scenario/SILKBOARD").json()
    assert sb["silkboard_summary"]["segments"] == 3440
    assert sb["silkboard_summary"]["junctions"] == 7
    assert sb["silkboard_summary"]["ticks_replayed"] == 180
    assert sb["silkboard_summary"]["false_crash_alarms"] == 0

    # B10 30-episode bandit
    b10 = client.post("/api/scenario/B10").json()
    assert len(b10["learning_curve"]) == 30
