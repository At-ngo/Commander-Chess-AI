"""Exercise the routes and action IDs used by the live board."""
import pytest
from fastapi.testclient import TestClient

from apps.api.src.main import app
from apps.api.src.models.game import PieceState
from apps.api.src.services import default_engine_adapter, session_store


def piece(pid, kind, y, x, side="RED", **extra):
    return PieceState(piece_id=pid, type=kind, side=side, position={"x": x, "y": y}, **extra)


@pytest.fixture
def game():
    client = TestClient(app)
    created = client.post("/api/v1/games", json={"mode": "HUMAN_VS_HUMAN"}).json()
    state = session_store.get(created["game_id"])
    url = f"/api/v1/games/{state.game_id}"

    def start(*pieces):
        state.pieces = list(pieces)
        state.legal_actions = default_engine_adapter.get_legal_actions(state)
        session_store.save(state)
        return client.get(url).json()

    def play(snapshot, pid, kind, y, x, **overrides):
        action = next(a for a in snapshot["legal_actions"] if
                      (a["piece_id"], a["action_type"], a["to_pos"]) == (pid, kind, {"x": x, "y": y}))
        payload = {k: action[k] for k in ("action_id", "action_type", "piece_id", "target_piece_id", "to_pos", "carry_cargo")}
        return client.post(url + "/actions", json={**payload, "state_version": snapshot["state_version"], **overrides})

    yield client, url, start, play
    session_store.delete(state.game_id)


@pytest.mark.parametrize("y,x,survives", [(8, 8, False), (7, 7, True), (9, 7, True)])
def test_escape_marker_matches_actual_loss(game, y, x, survives):
    _, _, start, play = game
    state = start(piece("jet", "AIRCRAFT", 8, 6), piece("missile", "MISSILE", 8, 5, "BLUE"))
    move = next(a for a in state["legal_actions"] if a["action_type"] == "MOVE" and a["to_pos"] == {"x": x, "y": y})
    assert ('@"' in move["notation"]) == (not survives)
    result = play(state, "jet", "MOVE", y, x)
    assert result.status_code == 200
    after = result.json()["game_state"]
    assert next(p for p in after["pieces"] if p["piece_id"] == "jet")["is_alive"] == survives
    assert after["scores"]["BLUE"] == (0 if survives else 40)


@pytest.mark.parametrize("weapon", ["ANTI_AIR", "MISSILE"])
def test_air_defense_carried_by_engineer_intercepts_flight(game, weapon):
    _, _, start, play = game
    state = start(piece("jet", "AIRCRAFT", 3, 5),
                  piece("engineer", "ENGINEER", 5, 4, "BLUE", carrying_piece_ids=["weapon"]),
                  piece("weapon", weapon, 5, 4, "BLUE", carried_by_id="engineer"))
    move = next(a for a in state["legal_actions"] if a["piece_id"] == "jet"
                and a["action_type"] == "MOVE" and a["to_pos"] == {"x": 5, "y": 7})
    assert '@"' in move["notation"]
    result = play(state, "jet", "MOVE", 7, 5)
    assert result.status_code == 200
    after = result.json()["game_state"]
    assert not next(p for p in after["pieces"] if p["piece_id"] == "jet")["is_alive"]
    assert next(p for p in after["pieces"] if p["piece_id"] == "weapon")["carried_by_id"] == "engineer"
    assert after["scores"]["BLUE"] == 40


@pytest.mark.parametrize("x", [1, 2])
def test_ship_sortie_round_trip(game, x):
    _, _, start, play = game
    state = start(piece("ship", "NAVY", 4, x, carrying_piece_ids=["jet"]),
                  piece("jet", "AIRCRAFT", 4, x, carried_by_id="ship"),
                  piece("target", "INFANTRY", 4, 4, "BLUE"))
    state = play(state, "jet", "CAPTURE_STAND", 4, 4).json()["game_state"]
    assert state["turn_phase"] == "STACK_ACTIVE"
    sail = [a for a in state["legal_actions"] if a["piece_id"] == "ship" and a["action_type"] == "MOVE"]
    assert bool(sail) == (x == 2)
    if x == 2:
        after = play(state, "ship", "MOVE", 3, 2).json()["game_state"]
        jet = next(p for p in after["pieces"] if p["piece_id"] == "jet")
        assert jet["carried_by_id"] is None and jet["position"] == {"x": 2, "y": 4}


def test_illegal_cargo_and_no_mock_fallback(game):
    client, url, start, play = game
    state = start(piece("jet", "AIRCRAFT", 4, 4, carrying_piece_ids=["first"]),
                  piece("first", "INFANTRY", 4, 4, carried_by_id="jet"),
                  piece("second", "INFANTRY", 4, 5), piece("gun", "ARTILLERY", 5, 4))
    assert any(a["piece_id"] == "jet" and a["target_piece_id"] == "second" for a in state["legal_actions"])
    forged = client.post(url + "/actions", json={"action_type": "BOARD", "piece_id": "jet",
                         "to_pos": {"x": 4, "y": 5}, "target_piece_id": "gun",
                         "state_version": state["state_version"], "is_compound_action": True})
    assert forged.status_code == 409
    assert client.get(url).json()["state_version"] == state["state_version"]
    after = play(state, "jet", "BOARD", 4, 5).json()["game_state"]
    jet = next(p for p in after["pieces"] if p["piece_id"] == "jet")
    assert set(jet["carrying_piece_ids"]) == {"first", "second"}


def test_end_turn_returns_deferred_aircraft_loss_and_promotions(game):
    client, url, start, play = game
    state = start(piece("tank", "TANK", 4, 4, carrying_piece_ids=["passenger"]),
                  piece("passenger", "INFANTRY", 4, 4, carried_by_id="tank"),
                  piece("jet", "AIRCRAFT", 8, 6), piece("missile", "MISSILE", 8, 5, "BLUE"))
    active = play(state, "passenger", "MOVE", 4, 3).json()["game_state"]
    assert active["can_end_turn"]
    assert client.post(url + "/end-turn", json={"state_version": state["state_version"]}).status_code == 409
    finished = client.post(url + "/end-turn", json={"state_version": active["state_version"]}).json()
    assert finished["turn_phase"] == "NORMAL" and finished["side_to_move"] == "BLUE"
    assert not next(p for p in finished["pieces"] if p["piece_id"] == "jet")["is_alive"]
    assert finished["scores"]["BLUE"] == 40
