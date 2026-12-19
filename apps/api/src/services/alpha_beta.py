"""EXP-11 search settings for live Alpha-Beta games."""

from typing import Any

from .texel import texel_evaluator_config


DEPTH6_AGENT_ID = "ALPHA_BETA_D6_AGENT"
DEPTH6_MAX_NODES = 200_000


def depth6_available() -> bool:
    try:
        from agents import AlphaBetaAgent, native_search
        if native_search.SEARCH_BACKEND != "cpp" or native_search.EVALUATOR_BACKEND != "cpp":
            return False
        import commander_game_engine_native as native
    except (ImportError, OSError):
        return False
    return bool(getattr(native, "supports_profiled_search", False) and hasattr(native, "search_cchef"))


def alpha_beta_config(agent_id: str, time_budget_ms: int | None) -> dict[str, Any]:
    if agent_id == DEPTH6_AGENT_ID:
        # EXP-11 uses the complete root move list with selective reductions below it.
        return {
            "agent_config_id": "profile_lmr_compound2_depth6_d6",
            "depth": 6,
            "max_nodes": DEPTH6_MAX_NODES,
            "candidate_k": None,
            "move_ordering": True,
            "tie_breaking": "random",
            "time_budget_ms": time_budget_ms,
            "evaluator_config": texel_evaluator_config(),
            "search_profile": {
                "iterative_deepening": True,
                "transposition_table": True,
                "killer_history": True,
                "pvs": True,
                "late_move_reduction": True,
                "compound_width": 2,
            },
        }

    depth = 3 if any(marker in agent_id for marker in ("D3", "DEPTH_3", "DEPTH3")) else 2
    return {
        "depth": depth,
        "max_nodes": 10000 if depth == 3 else 5000,
        "candidate_k": 20,
        "move_ordering": True,
        "time_budget_ms": time_budget_ms if time_budget_ms is not None else 60000,
        "evaluator_config": texel_evaluator_config(),
    }
