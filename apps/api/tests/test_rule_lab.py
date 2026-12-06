from dataclasses import replace
import sys

import pytest

from apps.api.src import services
from apps.api.src.services.rule_scenarios import SCENARIOS


BASE = "/api/v1/rule-lab"


def open_session(client, **payload):
    response = client.post(f"{BASE}/sessions", json=payload)
    assert response.status_code == 201
    return response.json()


def try_action(client, session, action_id="probe"):
    return client.post(f"{BASE}/sessions/{session['session_id']}/actions", json={
        "action_id": action_id,
        "state_version": session["state_version"],
    })


def test_catalogue_and_standard_position(client):
    response = client.get(f"{BASE}/scenarios")
    assert response.status_code == 200
    data = response.json()
    assert data["engine_version"].startswith("python-")
    assert len({scenario["piece_type"] for scenario in data["scenarios"]}) == 11
    assert all(case["title"]["vi"] and case["title"]["en"] for case in data["scenarios"])
    for side in ("RED", "BLUE"):
        session = open_session(client, side=side)
        assert session["side_to_move"] == side
        assert len({piece["piece_id"] for piece in session["pieces"] if piece["side"] == side}) == 19
        assert len(session["pieces"]) == 38
        assert session["legal_actions"]
        assert session["probe"] is None


@pytest.mark.parametrize("scenario", SCENARIOS.values(), ids=lambda scenario: scenario.id)
def test_probe_runs_real_engine(client, scenario):
    session = open_session(client, scenario_id=scenario.id)
    response = try_action(client, session)
    assert response.status_code == 200
    result = response.json()
    verdict = result["verdict"]
    assert verdict["accepted"] == verdict["generated"] == scenario.expected
    assert verdict["matches"] is True
    if scenario.code is not None:
        assert verdict["code"] == scenario.code
    if scenario.terminal is not None:
        assert result["session"]["terminal"] == scenario.terminal
        assert not result["session"]["legal_actions"]
    if scenario.event is not None:
        assert scenario.event in verdict["events"]
    if not scenario.expected:
        assert verdict["reason"]
        assert result["session"] == session


def test_reset_restores_transport_and_invalidates_old_action_ids(client):
    session = open_session(client, scenario_id="carrier-split")
    result = try_action(client, session).json()
    assert result["verdict"]["accepted"]
    assert next(piece for piece in result["session"]["pieces"] if piece["piece_id"] == "red_cmd")["carried_by_id"] is None
    assert try_action(client, session).status_code == 409
    reset = client.post(f"{BASE}/sessions/{session['session_id']}/reset", json={
        "state_version": result["session"]["state_version"],
    }).json()
    assert reset["state_version"] > result["session"]["state_version"]
    assert reset["pieces"] == session["pieces"]
    assert reset["side_to_move"] == session["side_to_move"]
    assert reset["legal_actions"] == session["legal_actions"]
    assert reset["probe"] == session["probe"]


def test_rule_difference_preserves_actual_engine_result(client, monkeypatch):
    case = SCENARIOS["commander-horizontal"]
    monkeypatch.setitem(SCENARIOS, case.id, replace(case, expected=False))
    session = open_session(client, scenario_id=case.id)
    result = try_action(client, session).json()
    assert result["verdict"]["matches"] is False
    assert result["verdict"]["accepted"] is True
    assert result["session"]["pieces"] != session["pieces"]


def test_reject_unknown_scenario_action_and_session(client):
    assert client.post(f"{BASE}/sessions", json={"scenario_id": "unknown"}).status_code == 404
    session = open_session(client)
    assert try_action(client, session, action_id="unknown").status_code == 404
    assert try_action(client, session, action_id="probe").status_code == 404
    response = try_action(client, {**session, "session_id": "unknown"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "RULE_SESSION_EXPIRED"


def test_engine_unavailable_does_not_fall_back_to_mock(client, monkeypatch):
    monkeypatch.delattr(services, "rule_lab", raising=False)
    monkeypatch.setitem(sys.modules, "apps.api.src.services.rule_lab", None)
    response = client.post(f"{BASE}/sessions", json={})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "RULE_ENGINE_UNAVAILABLE"
