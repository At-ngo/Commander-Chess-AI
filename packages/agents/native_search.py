"""Pybind11 adapter for native search and CCHEF."""

from __future__ import annotations

import os
from random import Random
from time import perf_counter

from commander_game_engine.game_state import GameState, Player
from commander_game_engine.native_backend import ENGINE_BACKEND, decode_action, decode_state, encode_state

from .evaluation import CCHEFEvaluator
from .evaluation.weights import FEATURE_NAMES

SEARCH_BACKEND = os.environ.get("COMMANDER_CHESS_SEARCH", "python")
if SEARCH_BACKEND not in {"python", "cpp"}:
    raise ValueError("COMMANDER_CHESS_SEARCH must be 'python' or 'cpp'")
if SEARCH_BACKEND == "cpp" and ENGINE_BACKEND != "cpp":
    raise ValueError("COMMANDER_CHESS_SEARCH=cpp requires COMMANDER_CHESS_ENGINE=cpp")
EVALUATOR_BACKEND = os.environ.get("COMMANDER_CHESS_EVALUATOR", SEARCH_BACKEND)
if EVALUATOR_BACKEND not in {"python", "cpp"}:
    raise ValueError("COMMANDER_CHESS_EVALUATOR must be 'python' or 'cpp'")
if EVALUATOR_BACKEND == "cpp" and SEARCH_BACKEND != "cpp":
    raise ValueError("COMMANDER_CHESS_EVALUATOR=cpp requires COMMANDER_CHESS_SEARCH=cpp")

_PLAYERS = tuple(Player)


def cchef_config(evaluator: CCHEFEvaluator) -> tuple:
    phase = None
    if evaluator.variant == "H7":
        phase = (
            [[evaluator.phase_modifiers[name][feature] for feature in FEATURE_NAMES]
             for name in ("opening", "middlegame", "endgame")],
            evaluator.opening_material_threshold,
            evaluator.endgame_material_threshold,
            evaluator.weight_normalization != "none",
        )
    config = (
        [FEATURE_NAMES.index(feature) for feature in evaluator.enabled_features],
        [evaluator.effective_weights[feature] for feature in FEATURE_NAMES],
        [evaluator.scales[feature] for feature in FEATURE_NAMES],
        phase,
    )
    if evaluator.pst is None:
        return config
    import commander_game_engine_native as native

    if not getattr(native, "supports_cchef_pst", False):
        raise ImportError("Rebuild the native wheel to use PST in C++ CCHEF.")
    mode, midgame, endgame = evaluator.pst
    tables = (
        mode == "only",
        {kind.value: row for kind, row in midgame.items()},
        {kind.value: row for kind, row in endgame.items()},
    )
    return (*config, tables)


def search(
    state: GameState,
    evaluator: CCHEFEvaluator,
    *,
    depth: int,
    max_nodes: int,
    candidate_k: int | None,
    deadline: float | None,
    random_ties: Random | None,
    alpha_beta: bool = False,
    move_ordering: bool = False,
    search_profile: dict | None = None,
    telemetry: dict | None = None,
):
    import commander_game_engine_native as native

    if not hasattr(native, "search"):
        raise ImportError("Rebuild the commander-game-engine-native wheel to use C++ search")

    if search_profile is not None and (
        EVALUATOR_BACKEND != "cpp" or not getattr(native, "supports_profiled_search", False)
    ):
        raise RuntimeError("Cài lại wheel native để chạy tìm kiếm tối ưu với CCHEF C++.")

    if EVALUATOR_BACKEND == "cpp":
        if not hasattr(native, "search_cchef"):
            raise ImportError("Rebuild the commander-game-engine-native wheel to use C++ CCHEF")
        state_data, config = encode_state(state), cchef_config(evaluator)
        rng = random_ties.getstate() if random_ties is not None else None
        result = native.search_cchef(
            state_data, depth, max_nodes, candidate_k, alpha_beta, move_ordering,
            deadline - perf_counter() if deadline is not None else None,
            config, rng[1] if rng is not None else None,
            *([search_profile] if search_profile is not None else []),
        )
        score, action, nodes, cutoffs, exceeded, new_rng = result[:6]
        if search_profile is not None and telemetry is not None:
            telemetry.update(result[6])
        if rng is not None:
            random_ties.setstate((rng[0], tuple(new_rng), rng[2]))
        return score, decode_action(action) if action is not None else None, nodes, cutoffs, exceeded

    def score(data: tuple, side: int) -> float:
        return evaluator.evaluate_state(decode_state(data), _PLAYERS[side])[0]

    def pick(count: int) -> int:
        return random_ties.choice(range(count))

    data = encode_state(state)
    score_at_root, action, nodes, cutoffs, exceeded = native.search(
        data, depth, max_nodes, candidate_k, alpha_beta, move_ordering,
        deadline - perf_counter() if deadline is not None else None,
        score, pick if random_ties is not None else None,
    )
    return score_at_root, decode_action(action) if action is not None else None, nodes, cutoffs, exceeded
