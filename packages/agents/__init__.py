# packages/agents/__init__.py
"""Gói tác tử AI cho Cờ Tư Lệnh (Commander Chess AI)."""

from .base import (
    AgentAction,
    AgentDecision,
    AgentError,
    BaseAgent,
    InvalidActionReturnedError,
    NoLegalActionsError,
    format_action_str,
)
from .random_agent import RandomAgent

__all__ = [
    "AgentAction",
    "AgentDecision",
    "AgentError",
    "BaseAgent",
    "InvalidActionReturnedError",
    "NoLegalActionsError",
    "RandomAgent",
    "format_action_str",
]

try:
    from .rule_based_agent import RuleBasedAgent, RulesAgent
except ImportError:
    pass
else:
    __all__.extend(["RuleBasedAgent", "RulesAgent"])

try:
    from .evaluation import CCHEFEvaluator, DEFAULT_CCHEF_WEIGHTS, FEATURE_NAMES
    from .heuristic_agent import HeuristicAgent
except ImportError:
    pass
else:
    __all__.extend(["CCHEFEvaluator", "DEFAULT_CCHEF_WEIGHTS", "FEATURE_NAMES", "HeuristicAgent"])

try:
    from .minimax_agent import DEFAULT_MINIMAX_EVALUATOR_CFG, MinimaxAgent
    from .alpha_beta_agent import AlphaBetaAgent
    from .tree_exporter import (
        export_minimax_tree_json,
        export_minimax_tree_to_dict,
        plot_minimax_tree_from_json,
        export_alphabeta_tree_json,
        export_alphabeta_tree_to_dict,
        plot_alphabeta_tree_from_json,
        export_mcts_tree_json,
        export_mcts_tree_to_dict,
        plot_mcts_tree_from_json,
    )
except ImportError:
    pass
else:
    __all__.extend([
        "DEFAULT_MINIMAX_EVALUATOR_CFG",
        "MinimaxAgent",
        "AlphaBetaAgent",
        "export_minimax_tree_json",
        "export_minimax_tree_to_dict",
        "plot_minimax_tree_from_json",
        "export_alphabeta_tree_json",
        "export_alphabeta_tree_to_dict",
        "plot_alphabeta_tree_from_json",
        "export_mcts_tree_json",
        "export_mcts_tree_to_dict",
        "plot_mcts_tree_from_json",
    ])

try:
    from .mcts_agent import MCTSAgent, MCTSNode, sigmoid_reward
except ImportError:
    pass
else:
    __all__.extend([
        "MCTSAgent",
        "MCTSNode",
        "sigmoid_reward",
    ])

try:
    from .mlp_model import (
        ACTION_SPACE_SIZE,
        FEATURE_DIM,
        DualMLP,
        PolicyMLP,
        ValueMLP,
        encode_action_to_index,
        encode_board_state,
        get_legal_action_mask,
        load_mlp_checkpoint,
        save_mlp_checkpoint,
    )
    from .neural_agent import DualMLPAgent, MLPPolicyAgent, MLPValueAgent
    from .reinforce_agent import ReinforceAgent
except ImportError:
    pass
else:
    __all__.extend([
        "ACTION_SPACE_SIZE",
        "FEATURE_DIM",
        "DualMLP",
        "PolicyMLP",
        "ValueMLP",
        "encode_action_to_index",
        "encode_board_state",
        "get_legal_action_mask",
        "load_mlp_checkpoint",
        "save_mlp_checkpoint",
        "DualMLPAgent",
        "MLPPolicyAgent",
        "MLPValueAgent",
        "ReinforceAgent",
    ])
