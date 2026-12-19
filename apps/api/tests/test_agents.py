from pathlib import Path

import pytest
import yaml

from apps.api.src.services.alpha_beta import DEPTH6_AGENT_ID, alpha_beta_config, depth6_available
from apps.api.src.services.texel import texel_evaluator_config


@pytest.fixture(scope="module")
def experiment_config():
    root = Path(__file__).resolve().parents[3]
    path = root / "research/experiments/common/experiment_config.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_texel_matches_selected_dec029_evaluator(experiment_config):
    selected = experiment_config["selected_evaluator"]
    assert selected["rules_version"] == "DEC-029"
    assert selected["candidate_id"] == "H6_texel"
    assert texel_evaluator_config() == selected["evaluator"]


def test_depth6_matches_exp11_profile(experiment_config):
    exp = experiment_config["experiments"]["11_test_alphabeta_agent_research"]
    base = exp["search_agent"]
    overrides = exp["search_profile_ablations"]["lmr_compound2_depth6"].copy()
    expected = {
        **base,
        "depth": overrides.pop("depth"),
        "max_nodes": overrides.pop("max_nodes"),
        "search_profile": {**base["search_profile"], **overrides},
        "agent_config_id": "profile_lmr_compound2_depth6_d6",
        "evaluator_config": experiment_config["selected_evaluator"]["evaluator"],
        "time_budget_ms": None,
    }
    assert alpha_beta_config(DEPTH6_AGENT_ID, None) == expected


def test_depth6_availability_and_selection(client):
    ids = {a["agent_id"] for a in client.get("/api/v1/agents").json()["agents"]}
    detail = client.get(f"/api/v1/agents/{DEPTH6_AGENT_ID}")
    created = client.post("/api/v1/games", json={
        "mode": "HUMAN_VS_AI", "player_side": "BLUE", "red_agent_id": DEPTH6_AGENT_ID,
    })
    if not depth6_available():
        assert DEPTH6_AGENT_ID not in ids
        assert detail.status_code == created.status_code == 404
        game = client.post("/api/v1/games", json={"mode": "AI_VS_AI"}).json()
        result = client.post(f"/api/v1/games/{game['game_id']}/ai-step", json={"agent_id": DEPTH6_AGENT_ID})
        assert result.status_code == 404
        assert result.json()["error"]["code"] == "AGENT_NOT_FOUND"
        return

    assert DEPTH6_AGENT_ID in ids
    assert detail.json()["agent"]["config_schema"]["depth"]["default"] == 6
    assert created.status_code == 201
    url = f"/api/v1/games/{created.json()['game_id']}/ai-step"
    result = client.post(url, json={"time_budget_ms": 1000})
    assert result.status_code == 200
    telemetry = result.json()["event"]["details"]["telemetry"]
    assert_texel_decision(telemetry, "alphabeta")
    assert telemetry["agent_config_id"] == "profile_lmr_compound2_depth6_d6"
    assert telemetry["search_backend"] == telemetry["evaluator_backend"] == "cpp"
    assert telemetry["candidate_k"] is None
    assert telemetry["depth"] == 6
    assert 0 < telemetry["completed_depth"] <= 6
    assert 0 < telemetry["nodes_visited"] <= telemetry["max_nodes"] == 200000


def assert_texel_decision(telemetry, algorithm):
    assert telemetry["algorithm"] == algorithm
    assert telemetry["weight_config_id"] == "H6_texel"
    assert telemetry["weights"] == texel_evaluator_config()["weights"]
    assert telemetry["effective_weights"] == pytest.approx(telemetry["weights"])


def test_list_agents(client):
    response = client.get("/api/v1/agents")
    assert response.status_code == 200
    data = response.json()
    assert "agents" in data
    assert len(data["agents"]) >= 1
    agent_ids = [a["agent_id"] for a in data["agents"]]
    assert "random_agent" in agent_ids
    assert "ALPHA_BETA_AGENT" in agent_ids
    assert "ALPHA_BETA_D3_AGENT" in agent_ids
    for agent in data["agents"]:
        schema = agent["config_schema"]
        if agent["algorithm"] in {"HEURISTIC_CCHEF", "MINIMAX", "ALPHA_BETA"}:
            assert schema["weight_config_id"]["default"] == "H6_texel"
        else:
            assert "weight_config_id" not in schema


def test_get_agent_detail(client):
    response = client.get("/api/v1/agents/random_agent")
    assert response.status_code == 200
    data = response.json()
    assert data["agent"]["agent_id"] == "random_agent"
    assert data["agent"]["status"] == "READY"

    # Test Alpha-Beta Agent detail (depth=2 and depth=3)
    ab_res = client.get("/api/v1/agents/ALPHA_BETA_AGENT")
    assert ab_res.status_code == 200
    ab_data = ab_res.json()
    assert ab_data["agent"]["agent_id"] == "ALPHA_BETA_AGENT"
    assert ab_data["agent"]["algorithm"] == "ALPHA_BETA"
    assert ab_data["agent"]["status"] == "READY"
    assert ab_data["agent"]["config_schema"]["depth"]["default"] == 2

    ab3_res = client.get("/api/v1/agents/ALPHA_BETA_D3_AGENT")
    assert ab3_res.status_code == 200
    ab3_data = ab3_res.json()
    assert ab3_data["agent"]["agent_id"] == "ALPHA_BETA_D3_AGENT"
    assert ab3_data["agent"]["algorithm"] == "ALPHA_BETA"
    assert ab3_data["agent"]["status"] == "READY"
    assert ab3_data["agent"]["config_schema"]["depth"]["default"] == 3


@pytest.mark.parametrize("agent_id,algorithm", [
    ("HEURISTIC_AGENT", "heuristic"),
    ("H6_texel", "heuristic"),
    ("MINIMAX_AGENT", "minimax"),
])
def test_human_vs_texel_agent(client, agent_id, algorithm):
    created = client.post("/api/v1/games", json={
        "mode": "HUMAN_VS_AI", "player_side": "BLUE", "red_agent_id": agent_id,
    }).json()
    result = client.post(f"/api/v1/games/{created['game_id']}/ai-step", json={"time_budget_ms": 1000})
    assert result.status_code == 200
    assert result.json()["state_version"] == created["state_version"] + 1
    telemetry = result.json()["event"]["details"]["telemetry"]
    assert_texel_decision(telemetry, algorithm)
    if algorithm == "minimax":
        assert telemetry["depth"] == 2
    else:
        assert telemetry["agent_config_id"] == "H6_texel"


def test_texel_failure_does_not_play_a_fallback_move(client, monkeypatch):
    def fail_selection(*args, **kwargs):
        raise RuntimeError("agent failed")

    monkeypatch.setattr("agents.HeuristicAgent.select_action", fail_selection)
    created = client.post("/api/v1/games", json={
        "mode": "AI_VS_AI", "red_agent_id": "HEURISTIC_AGENT",
    }).json()
    url = f"/api/v1/games/{created['game_id']}"
    result = client.post(url + "/ai-step", json={})
    assert result.status_code == 500
    assert result.json()["error"]["code"] == "AGENT_INTERNAL_ERROR"
    assert client.get(url).json()["state_version"] == created["state_version"]


def test_alpha_beta_depth_selection_telemetry(client):
    create_res = client.post(
        "/api/v1/games",
        json={
            "mode": "AI_VS_AI",
            "red_agent_id": "ALPHA_BETA_AGENT",
            "blue_agent_id": "ALPHA_BETA_D3_AGENT",
        },
    )
    assert create_res.status_code == 201
    game_id = create_res.json()["game_id"]

    res_d2 = client.post(
        f"/api/v1/games/{game_id}/ai-step",
        json={"time_budget_ms": 5000, "agent_id": "ALPHA_BETA_AGENT"},
    )
    assert res_d2.status_code == 200
    telemetry_d2 = res_d2.json()["event"]["details"]["telemetry"]
    assert telemetry_d2["depth"] == 2
    assert_texel_decision(telemetry_d2, "alphabeta")

    res_d3 = client.post(
        f"/api/v1/games/{game_id}/ai-step",
        json={"time_budget_ms": 5000, "agent_id": "ALPHA_BETA_D3_AGENT"},
    )
    assert res_d3.status_code == 200
    telemetry_d3 = res_d3.json()["event"]["details"]["telemetry"]
    assert telemetry_d3["depth"] == 3
    assert_texel_decision(telemetry_d3, "alphabeta")


def test_get_nonexistent_agent(client):
    response = client.get("/api/v1/agents/unknown_agent_xyz")
    assert response.status_code == 404
    data = response.json()
    assert data["error"]["code"] == "AGENT_NOT_FOUND"
