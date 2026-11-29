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

    res_d3 = client.post(
        f"/api/v1/games/{game_id}/ai-step",
        json={"time_budget_ms": 5000, "agent_id": "ALPHA_BETA_D3_AGENT"},
    )
    assert res_d3.status_code == 200
    telemetry_d3 = res_d3.json()["event"]["details"]["telemetry"]
    assert telemetry_d3["depth"] == 3


def test_get_nonexistent_agent(client):
    response = client.get("/api/v1/agents/unknown_agent_xyz")
    assert response.status_code == 404
    data = response.json()
    assert data["error"]["code"] == "AGENT_NOT_FOUND"
