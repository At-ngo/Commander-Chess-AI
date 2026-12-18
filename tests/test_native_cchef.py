import random

import pytest

from agents import native_search
from agents.alpha_beta_agent import AlphaBetaAgent
from agents.evaluation import CCHEFEvaluator
from agents.evaluation.weights import FEATURE_NAMES
from agents.heuristic_agent import HeuristicAgent
from agents.minimax_agent import DEFAULT_MINIMAX_EVALUATOR_CFG, MinimaxAgent
from commander_game_engine import native_backend
from commander_game_engine.actions import ActionType, AtomicAction
from commander_game_engine.engine import apply_action
from commander_game_engine.game_state import GameState, GameStatus, Piece, PieceType, Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions


@pytest.fixture
def cpp(monkeypatch):
    native = pytest.importorskip("commander_game_engine_native")
    if not hasattr(native, "search_cchef"):
        if native_search.EVALUATOR_BACKEND == "cpp":
            pytest.fail("Build and install the wheel with native CCHEF.")
        pytest.skip("Requires wheel with native CCHEF.")
    monkeypatch.setattr(native_backend, "_native", native, raising=False)
    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")
    return native


def assert_breakdown(native, evaluator, state, side):
    expected = evaluator.evaluate_breakdown(state, side)
    result = native.evaluate_cchef(native_backend.encode_state(state), int(side == Player.BLUE),
                                  native_search.cchef_config(evaluator))
    score, raw, normalized, weights, terminal = result
    for actual, reference in ((raw, expected.raw_components), (normalized, expected.normalized_components),
                              (weights, expected.weights_used)):
        assert dict(zip(FEATURE_NAMES, actual)) == pytest.approx(reference, abs=1e-10, rel=1e-9)
    assert score == pytest.approx(expected.total_score, abs=1e-10, rel=1e-9)
    assert terminal == expected.is_terminal


@pytest.mark.parametrize("position", ["initial", "transport", "continuation"])
def test_heuristic_native_batch_preserves_candidates_and_compound_plans(cpp, monkeypatch, position):
    if not hasattr(cpp, "evaluate_cchef_batch"):
        pytest.skip("Requires wheel with native CCHEF batch support.")
    state = create_initial_state()
    if position != "initial":
        state = GameState(pieces={
            "rc": Piece("rc", PieceType.COMMANDER, Player.RED, (1, 5)),
            "bc": Piece("bc", PieceType.COMMANDER, Player.BLUE, (10, 6)),
            "air": Piece("air", PieceType.AIRCRAFT, Player.RED, (3, 4), cargo=["tank"]),
            "tank": Piece("tank", PieceType.TANK, Player.RED, None, carried_by="air"),
        })
        if position == "continuation":
            opening = next(
                action for action in generate_legal_actions(state)
                if isinstance(action, AtomicAction) and action.piece_id == "air"
                and action.end == (4, 4) and not action.carry_cargo
            )
            state = apply_action(state, opening).state
            assert state.compound_turn is not None

    calls = []
    native_batch = cpp.evaluate_cchef_batch

    def traced_batch(positions, side, config):
        calls.append(len(positions))
        return native_batch(positions, side, config)

    monkeypatch.setattr(cpp, "evaluate_cchef_batch", traced_batch)
    actions = generate_legal_actions(state)
    cfg = {"variant": "H6", "soft_compound_deadline_ms": 10_000}
    reference = HeuristicAgent(seed=42, config={**cfg, "evaluation_backend": "python"})
    native = HeuristicAgent(seed=42, config={**cfg, "evaluation_backend": "cpp"})
    expected = reference.score_legal_actions(state, actions)
    actual = native.score_legal_actions(state, actions)

    assert calls[0] == len(actions)
    assert len(expected) == len(actual) == len(actions)
    for python_row, cpp_row in zip(expected, actual, strict=True):
        for key in ("action", "plan", "is_terminal", "compound_actions_count", "evaluated_states_count"):
            assert cpp_row[key] == python_row[key]
        for key in ("score", "raw_components", "components", "tc", "co"):
            assert cpp_row[key] == pytest.approx(python_row[key], abs=1e-10, rel=1e-9)
    chosen = native.select_action(state, actions)
    assert chosen.action == reference.select_action(state, actions).action
    assert chosen.metadata["evaluator_backend"] == "cpp"


@pytest.mark.parametrize("seed", [0, 7, 42, 2026])
def test_cchef_breakdown_on_fixed_engine_traces(cpp, seed):
    state = create_initial_state()
    rng = random.Random(seed)
    h6 = CCHEFEvaluator(DEFAULT_MINIMAX_EVALUATOR_CFG)
    h7 = CCHEFEvaluator({"variant": "H7"})
    for step in range(100):
        for player in Player:
            assert_breakdown(cpp, h6, state, player)
            if step % 10 == 0:
                assert_breakdown(cpp, h7, state, player)
        actions = generate_legal_actions(state)
        if not actions:
            break
        result = apply_action(state, rng.choice(actions))
        assert result.accepted
        state = result.state


@pytest.mark.parametrize("variant", [f"H{i}" for i in range(1, 8)])
def test_cchef_on_cargo_active_check_and_terminal(cpp, variant):
    p, t = Player, PieceType
    state = GameState(pieces={
        "red-cmd": Piece("red-cmd", t.COMMANDER, p.RED, (4, 8)),
        "red-plane": Piece("red-plane", t.AIRCRAFT, p.RED, (3, 4), cargo=["red-tank"]),
        "red-tank": Piece("red-tank", t.TANK, p.RED, None, carried_by="red-plane", cargo=["red-inf"]),
        "red-inf": Piece("red-inf", t.INFANTRY, p.RED, None, carried_by="red-tank"),
        "blue-cmd": Piece("blue-cmd", t.COMMANDER, p.BLUE, (11, 8)),
        "blue-art": Piece("blue-art", t.ARTILLERY, p.BLUE, (4, 5), is_heroic=True),
        "blue-missile": Piece("blue-missile", t.MISSILE, p.BLUE, (6, 7), is_heroic=True),
    })
    evaluator = CCHEFEvaluator({"variant": variant})
    for status in (GameStatus.ONGOING, GameStatus.RED_WIN, GameStatus.DRAW):
        state.game_status = status
        for side in Player:
            assert_breakdown(cpp, evaluator, state, side)


@pytest.mark.parametrize("weapon,heroic,aircraft_position", [
    (PieceType.ANTI_AIRCRAFT, False, (4, 5)),
    (PieceType.ANTI_AIRCRAFT, True, (3, 5)),
    (PieceType.MISSILE, False, (3, 5)),
    (PieceType.MISSILE, True, (2, 5)),
])
def test_dec029_cchef_breakdown_with_carried_air_defense(cpp, weapon, heroic, aircraft_position):
    p, t = Player, PieceType
    start, destination = (5, 4), (5, 5)
    state = GameState(pieces={
        "red-cmd": Piece("red-cmd", t.COMMANDER, p.RED, (0, 10)),
        "red-engineer": Piece("red-engineer", t.ENGINEER, p.RED, start, cargo=["red-weapon"]),
        "red-weapon": Piece("red-weapon", weapon, p.RED, None, carried_by="red-engineer", is_heroic=heroic),
        "blue-cmd": Piece("blue-cmd", t.COMMANDER, p.BLUE, (11, 9)),
        "blue-plane": Piece("blue-plane", t.AIRCRAFT, p.BLUE, aircraft_position),
    })
    assert aircraft_position not in native_backend.defense_positions(state, p.RED, None, False)
    moved = apply_action(state, AtomicAction(ActionType.MOVE, "red-engineer", start, destination))
    assert moved.accepted and "blue-plane" in moved.state.pieces
    assert aircraft_position in native_backend.defense_positions(moved.state, p.RED, None, False)

    evaluator = CCHEFEvaluator({"variant": "H6"})
    for current in (state, moved.state):
        for side in Player:
            assert_breakdown(cpp, evaluator, current, side)


@pytest.mark.parametrize("mode", ["only", "replace_static"])
@pytest.mark.parametrize("two_phase", [False, True])
def test_native_pst_gives_same_scores_as_python(cpp, mode, two_phase):
    p, t = Player, PieceType
    state = GameState(pieces={
        "red-cmd": Piece("red-cmd", t.COMMANDER, p.RED, (0, 9)),
        "blue-cmd": Piece("blue-cmd", t.COMMANDER, p.BLUE, (11, 8)),
        "red-tank": Piece("red-tank", t.TANK, p.RED, (6, 5)),
        "blue-tank": Piece("blue-tank", t.TANK, p.BLUE, (4, 6)),
    })
    midgame = [0.0] * 132
    midgame[6 * 11 + 5], midgame[7 * 11 + 6] = 8.0, 2.0
    config = {"mode": mode, "midgame": {"tank": midgame}}
    if two_phase:
        config["endgame"] = {"tank": [value / 2 for value in midgame]}
    evaluator = CCHEFEvaluator({"variant": "H6", "pst": config})
    for side in Player:
        assert_breakdown(cpp, evaluator, state, side)
    if mode == "only":
        ratio = 40 / 880
        expected = 6.0 * ratio + 3.0 * (1.0 - ratio) if two_phase else 6.0
        assert evaluator.compute_raw_components(state, p.RED)["P"] == pytest.approx(expected)


@pytest.mark.parametrize("agent_type", [MinimaxAgent, AlphaBetaAgent])
def test_native_search_preserves_rng_and_never_calls_python_cchef(cpp, monkeypatch, agent_type):
    state = create_initial_state()
    moves = generate_legal_actions(state)
    config = {"depth": 3, "candidate_k": 2, "max_nodes": 20}
    reference = agent_type(seed=42, config=config)
    actual = agent_type(seed=42, config=config)
    for _ in range(623):
        reference.rng.getrandbits(32)
    actual.rng.setstate(reference.rng.getstate())
    monkeypatch.setattr(native_search, "SEARCH_BACKEND", "cpp")
    monkeypatch.setattr(native_search, "EVALUATOR_BACKEND", "python")
    expected, expected_stats = reference._choose_action(state, moves)

    def fail(*_):
        pytest.fail("Native search called into Python for CCHEF or tie breaking")

    monkeypatch.setattr(actual.evaluator, "evaluate_state", fail)
    monkeypatch.setattr(actual.rng, "choice", fail)
    monkeypatch.setattr(native_search, "EVALUATOR_BACKEND", "cpp")
    chosen, stats = actual._choose_action(state, moves)
    assert chosen == expected
    assert stats["heuristic_score"] == pytest.approx(expected_stats["heuristic_score"], abs=1e-10, rel=1e-9)
    for key in ("nodes_visited", "budget_exceeded", "pruning_cutoffs"):
        assert stats.get(key) == expected_stats.get(key)
    assert actual.rng.getstate() == reference.rng.getstate()
