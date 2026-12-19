"""CCHEF configuration deployed for DEC-029 games.

The API tests compare this snapshot with selected_evaluator in
research/experiments/common/experiment_config.yaml. Live games do not
depend on the research workspace or on changes to an experiment in progress.
"""

from typing import Any


TEXEL_WEIGHT_ID = "H6_texel"


def texel_evaluator_config() -> dict[str, Any]:
    """Return an independent copy of the selected EXP-09 evaluator."""
    return {
        "variant": "H6",
        "weights": {
            "M": 0.13069475525785096,
            "K": 0.1124433771985592,
            "Q": 0.08493211898490954,
            "P": 0.142276491114138,
            "C": 0.09927988683133003,
            "D": 0.3154048168983709,
            "T": 0.11496855371484126,
        },
        "scales": {"M": 180.0, "K": 80.0, "Q": 60.0, "P": 80.0, "C": 60.0, "D": 50.0, "T": 80.0},
        "enabled_features": ["M", "K", "Q", "P", "C", "D", "T"],
        "weight_normalization": "sum_to_one",
        "co_weight": 0.08,
        "enable_compound_lookahead": True,
        "enable_co_synergy": True,
        "agent_config_id": TEXEL_WEIGHT_ID,
        "weight_config_id": TEXEL_WEIGHT_ID,
    }
