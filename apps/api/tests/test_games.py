def test_create_game_session(client):
    payload = {
        "mode": "HUMAN_VS_AI",
        "player_side": "RED",
        "time_limit_seconds": 1800,
    }
    response = client.post("/api/v1/games", json=payload)
    assert response.status_code == 201
    data = response.json()
    assert "game_id" in data
    assert data["status"] == "IN_PROGRESS"
    assert data["side_to_move"] == "RED"
    assert len(data["pieces"]) == 38
    assert len(data["legal_actions"]) > 0


def test_get_game_state(client):
    # Create game first
    create_res = client.post("/api/v1/games", json={"mode": "HUMAN_VS_HUMAN"})
    game_id = create_res.json()["game_id"]

    # Query game
    get_res = client.get(f"/api/v1/games/{game_id}")
    assert get_res.status_code == 200
    assert get_res.json()["game_id"] == game_id


def test_execute_legal_action(client):
    create_res = client.post("/api/v1/games", json={"mode": "HUMAN_VS_HUMAN"})
    game_data = create_res.json()
    game_id = game_data["game_id"]

    # Pick first legal action
    first_action = game_data["legal_actions"][0]
    action_payload = {
        "action_type": first_action["action_type"],
        "piece_id": first_action["piece_id"],
        "to_pos": first_action["to_pos"],
        "state_version": game_data["state_version"],
    }

    action_res = client.post(f"/api/v1/games/{game_id}/actions", json=action_payload)
    assert action_res.status_code == 200
    res_data = action_res.json()
    assert res_data["state_version"] == 2
    assert "event" in res_data
    assert res_data["game_state"]["side_to_move"] == "BLUE"


def test_resign_game(client):
    create_res = client.post("/api/v1/games", json={"mode": "HUMAN_VS_AI"})
    game_id = create_res.json()["game_id"]

    resign_res = client.post(f"/api/v1/games/{game_id}/resign", json={"side": "RED"})
    assert resign_res.status_code == 200
    data = resign_res.json()
    assert data["status"] == "GAME_OVER"
    assert data["result"]["winner"] == "BLUE"
    assert data["result"]["reason"] == "RESIGNATION"


def test_draw_game(client):
    create_res = client.post("/api/v1/games", json={"mode": "HUMAN_VS_AI"})
    game_id = create_res.json()["game_id"]

    draw_res = client.post(f"/api/v1/games/{game_id}/draw", json={"side": "RED", "action": "OFFER"})
    assert draw_res.status_code == 200
    data = draw_res.json()
    assert data["status"] == "GAME_OVER"
    assert data["result"]["winner"] == "DRAW"
    assert data["result"]["reason"] == "MUTUAL_DRAW"


def test_compound_action_turn_management(client):
    create_res = client.post("/api/v1/games", json={"mode": "HUMAN_VS_AI"})
    game_data = create_res.json()
    game_id = game_data["game_id"]

    first_action = game_data["legal_actions"][0]
    action_payload = {
        "action_type": first_action["action_type"],
        "piece_id": first_action["piece_id"],
        "to_pos": first_action["to_pos"],
        "state_version": game_data["state_version"],
        "is_compound_action": True,
    }

    action_res = client.post(f"/api/v1/games/{game_id}/actions", json=action_payload)
    assert action_res.status_code == 200
    res_data = action_res.json()
    # Khi is_compound_action=True, side_to_move vẫn là RED và turn_phase là STACK_ACTIVE
    assert res_data["game_state"]["side_to_move"] == "RED"
    assert res_data["game_state"]["turn_phase"] == "STACK_ACTIVE"
    assert res_data["game_state"]["can_end_turn"] is True

    # Kết thúc lượt tổ hợp bằng end-turn
    end_res = client.post(f"/api/v1/games/{game_id}/end-turn", json={"state_version": res_data["state_version"]})
    assert end_res.status_code == 200
    end_data = end_res.json()
    assert end_data["side_to_move"] == "BLUE"
    assert end_data["turn_phase"] == "NORMAL"

    # AI thực hiện bước đi: quân được chọn bắt buộc phải thuộc phe BLUE
    ai_res = client.post(f"/api/v1/games/{game_id}/ai-step", json={"time_budget_ms": 500})
    assert ai_res.status_code == 200
    ai_data = ai_res.json()
    actor_id = ai_data["event"]["actor_id"]
    actor_piece = next((p for p in end_data["pieces"] if p["piece_id"] == actor_id), None)
    assert actor_piece is not None
    assert actor_piece["side"] == "BLUE"


def test_human_vs_ai_player_side_blue(client):
    create_res = client.post(
        "/api/v1/games",
        json={
            "mode": "HUMAN_VS_AI",
            "player_side": "BLUE",
            "red_agent_id": "RANDOM_AGENT",
        },
    )
    assert create_res.status_code == 201
    game_data = create_res.json()
    game_id = game_data["game_id"]
    assert game_data["player_side"] == "BLUE"
    assert game_data["red_agent_id"] == "RANDOM_AGENT"
    assert game_data["side_to_move"] == "RED"

    # end-turn không được lật lượt của AI (RED) sang người chơi (BLUE) khi đang chờ AI đi
    end_res = client.post(
        f"/api/v1/games/{game_id}/end-turn",
        json={"state_version": game_data["state_version"]},
    )
    assert end_res.status_code == 200
    assert end_res.json()["side_to_move"] == "RED"

    # AI (RED) đi nước mở màn
    ai_res = client.post(f"/api/v1/games/{game_id}/ai-step", json={"time_budget_ms": 500})
    assert ai_res.status_code == 200
    ai_data = ai_res.json()
    actor_id = ai_data["event"]["actor_id"]
    actor_piece = next((p for p in game_data["pieces"] if p["piece_id"] == actor_id), None)
    assert actor_piece is not None
    assert actor_piece["side"] == "RED"
    assert ai_data["game_state"]["player_side"] == "BLUE"
    assert ai_data["game_state"]["red_agent_id"] == "RANDOM_AGENT"

    # Nếu AI kết thúc lượt (không phải STACK_ACTIVE), người chơi (BLUE) đi nước thứ 2, rồi AI (RED) đi nước thứ 3
    gs_after_ai1 = ai_data["game_state"]
    if gs_after_ai1["side_to_move"] == "BLUE":
        blue_action = gs_after_ai1["legal_actions"][0]
        human_res = client.post(
            f"/api/v1/games/{game_id}/actions",
            json={
                "action_type": blue_action["action_type"],
                "piece_id": blue_action["piece_id"],
                "to_pos": blue_action["to_pos"],
                "target_piece_id": blue_action.get("target_piece_id"),
                "state_version": gs_after_ai1["state_version"],
                "carry_cargo": blue_action.get("carry_cargo", True),
            },
        )
        assert human_res.status_code == 200
        gs_after_human = human_res.json()["game_state"]
        assert gs_after_human["player_side"] == "BLUE"
        assert gs_after_human["red_agent_id"] == "RANDOM_AGENT"
        assert gs_after_human["side_to_move"] == "RED"

        ai_res2 = client.post(f"/api/v1/games/{game_id}/ai-step", json={"time_budget_ms": 500})
        assert ai_res2.status_code == 200
        ai2_actor_id = ai_res2.json()["event"]["actor_id"]
        ai2_piece = next((p for p in gs_after_human["pieces"] if p["piece_id"] == ai2_actor_id), None)
        assert ai2_piece is not None
        assert ai2_piece["side"] == "RED"
        assert ai_res2.json()["game_state"]["player_side"] == "BLUE"


