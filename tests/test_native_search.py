import pytest

from agents import native_search
from agents.alpha_beta_agent import AlphaBetaAgent
from agents.minimax_agent import MinimaxAgent
from commander_game_engine import native_backend
from commander_game_engine.actions import ActionType
from commander_game_engine.engine import preview_action
from commander_game_engine.game_state import GameState, Piece, PieceType, Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions


@pytest.fixture
def enable_cpp_engine(monkeypatch):
    native = pytest.importorskip("commander_game_engine_native")
    if not hasattr(native, "search"):
        if native_search.SEARCH_BACKEND == "cpp":
            pytest.fail("Build and install the wheel with C++ search.")
        pytest.skip("Requires wheel with C++ search")
    monkeypatch.setattr(native_backend, "_native", native, raising=False)
    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")


def compare_agents(agent_type, config, states, monkeypatch):
    reference = agent_type(seed=42, config=config)
    actual = agent_type(seed=42, config=config)
    for state in states:
        moves = generate_legal_actions(state)
        monkeypatch.setattr(native_search, "SEARCH_BACKEND", "python")
        action, stats = reference._choose_action(state, moves)
        monkeypatch.setattr(native_search, "SEARCH_BACKEND", "cpp")
        native_action, native_stats = actual._choose_action(state, moves)
        assert native_action == action
        for key in ("heuristic_score", "nodes_visited", "budget_exceeded", "pruning_cutoffs"):
            assert native_stats.get(key) == stats.get(key), key
        assert actual.rng.getstate() == reference.rng.getstate()


@pytest.mark.parametrize("agent_type", [MinimaxAgent, AlphaBetaAgent])
def test_fixed_position_scores_and_rng(enable_cpp_engine, monkeypatch, agent_type):
    state = create_initial_state()
    compare_agents(agent_type, {"depth": 2, "candidate_k": 3, "max_nodes": 5000},
                   [state, state], monkeypatch)


@pytest.mark.parametrize("agent_type", [MinimaxAgent, AlphaBetaAgent])
def test_depth_and_node_limit_in_compound_turn(enable_cpp_engine, monkeypatch, agent_type):
    state = GameState(pieces={
        "red": Piece("red", PieceType.COMMANDER, Player.RED, (0, 6)),
        "tank": Piece("tank", PieceType.TANK, Player.RED, (4, 4), cargo=["inf"]),
        "inf": Piece("inf", PieceType.INFANTRY, Player.RED, None, carried_by="tank"),
        "blue": Piece("blue", PieceType.COMMANDER, Player.BLUE, (11, 8)),
        "blue_inf": Piece("blue_inf", PieceType.INFANTRY, Player.BLUE, (8, 8)),
    })
    deployed = next(a for a in generate_legal_actions(state)
                    if a.piece_id == "inf" and a.action_type is ActionType.MOVE)
    compound_state = preview_action(state, deployed).state
    assert compound_state.compound_turn is not None
    compare_agents(agent_type, {
        "depth": 4, "candidate_k": None, "max_nodes": 7,
        "tie_breaking": "first", "move_ordering": False,
    }, [compound_state], monkeypatch)


def test_profiled_search_flat_tt_and_pvs_preserve_exact_root_score(enable_cpp_engine, monkeypatch):
    monkeypatch.setattr(native_search, "SEARCH_BACKEND", "cpp")
    monkeypatch.setattr(native_search, "EVALUATOR_BACKEND", "cpp")

    # Tactical position + forced mate-in-2 check
    tactical = GameState(pieces={
        "red_cmd": Piece("red_cmd", PieceType.COMMANDER, Player.RED, (0, 6)),
        "red_air": Piece("red_air", PieceType.AIRCRAFT, Player.RED, (4, 5)),
        "red_art": Piece("red_art", PieceType.ARTILLERY, Player.RED, (5, 4)),
        "red_eng": Piece("red_eng", PieceType.ENGINEER, Player.RED, (5, 5), cargo=["red_aa"]),
        "red_aa": Piece("red_aa", PieceType.ANTI_AIRCRAFT, Player.RED, None, carried_by="red_eng"),
        "blue_cmd": Piece("blue_cmd", PieceType.COMMANDER, Player.BLUE, (11, 6)),
        "blue_air": Piece("blue_air", PieceType.AIRCRAFT, Player.BLUE, (7, 5)),
        "blue_tank": Piece("blue_tank", PieceType.TANK, Player.BLUE, (6, 4)),
    })
    mate_state = GameState(pieces={
        "red_cmd": Piece("red_cmd", PieceType.COMMANDER, Player.RED, (0, 10)),
        "red_air_1": Piece("red_air_1", PieceType.AIRCRAFT, Player.RED, (8, 5)),
        "red_air_2": Piece("red_air_2", PieceType.AIRCRAFT, Player.RED, (8, 6)),
        "blue_cmd": Piece("blue_cmd", PieceType.COMMANDER, Player.BLUE, (11, 5)),
    })

    for pos in (tactical, mate_state):
        moves = generate_legal_actions(pos)
        plain = AlphaBetaAgent(seed=42, config={
            "depth": 3,
            "max_nodes": 200000,
            "candidate_k": None,
            "tie_breaking": "first",
            "search_profile": {
                "iterative_deepening": False,
                "transposition_table": False,
                "killer_history": False,
                "pvs": False,
            },
        })
        optimized = AlphaBetaAgent(seed=42, config={
            "depth": 3,
            "max_nodes": 200000,
            "candidate_k": None,
            "tie_breaking": "first",
            "search_profile": {
                "iterative_deepening": True,
                "transposition_table": True,
                "killer_history": True,
                "pvs": True,
                "static_exchange": True,
            },
        })
        act_plain, stats_plain = plain._choose_action(pos, moves)
        act_opt, stats_opt = optimized._choose_action(pos, moves)
        assert act_plain in moves and act_opt in moves
        assert stats_opt["heuristic_score"] == pytest.approx(stats_plain["heuristic_score"], abs=1e-10, rel=1e-9)


def test_fast_state_exact_parity_against_python_alpha_beta_and_selective_lmr(enable_cpp_engine, monkeypatch):
    import random
    from commander_game_engine.engine import apply_action

    rng = random.Random(2026)
    state = create_initial_state()
    sampled_states = [state]
    for _ in range(24):
        legal = generate_legal_actions(state)
        if not legal:
            break
        res = apply_action(state, rng.choice(legal))
        if not res.accepted or res.terminal:
            break
        state = res.state
        if len(sampled_states) < 4:
            sampled_states.append(state)

    # 1. Exact depth-2 root score parity: FastState search_profiled_cchef vs baseline C++ search.cpp
    monkeypatch.setattr(native_search, "SEARCH_BACKEND", "cpp")
    monkeypatch.setattr(native_search, "EVALUATOR_BACKEND", "cpp")
    for st in sampled_states:
        moves = generate_legal_actions(st)
        ref_agent = AlphaBetaAgent(seed=7, config={
            "depth": 2,
            "max_nodes": 50000,
            "candidate_k": None,
            "tie_breaking": "first",
        })
        fast_exact = AlphaBetaAgent(seed=7, config={
            "depth": 2,
            "max_nodes": 50000,
            "candidate_k": None,
            "tie_breaking": "first",
            "search_profile": {
                "iterative_deepening": True,
                "transposition_table": True,
                "killer_history": True,
                "pvs": True,
                "compound_width": 0,
                "late_move_reduction": False,
            },
        })
        _, ref_stats = ref_agent._choose_action(st, moves)
        fast_act, fast_stats = fast_exact._choose_action(st, moves)
        assert fast_act in moves
        assert fast_stats["heuristic_score"] == pytest.approx(ref_stats["heuristic_score"], abs=1e-10, rel=1e-9)

    # 2. Selective LMR + compound_width=2 reaches deeper plies cleanly and returns legal action
    selective = AlphaBetaAgent(seed=7, config={
        "depth": 4,
        "max_nodes": 100000,
        "candidate_k": None,
        "tie_breaking": "first",
        "search_profile": {
            "iterative_deepening": True,
            "transposition_table": True,
            "killer_history": True,
            "pvs": True,
            "late_move_reduction": True,
            "compound_width": 2,
        },
    })
    init_state = create_initial_state()
    init_moves = generate_legal_actions(init_state)
    sel_act, sel_stats = selective._choose_action(init_state, init_moves)
    assert sel_act in init_moves
    assert sel_stats["completed_depth"] == 4
    assert not sel_stats["budget_exceeded"]
    assert sel_stats["nodes_visited"] < 80000
