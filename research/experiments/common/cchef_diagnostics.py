"""Per-position CCHEF diagnostics and comparisons with the H6 reference."""

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from agents.evaluation import CCHEFEvaluator, FEATURE_NAMES
from commander_game_engine.game_state import Player
from commander_game_engine.native_backend import encode_state


def save_component_diagnostics(logger, cases, configs):
    rows = []
    evaluators = {name: CCHEFEvaluator(config) for name, config in configs.items()}
    for case_id, family, state in cases:
        for candidate, evaluator in evaluators.items():
            report = evaluator.evaluate_breakdown(state, Player.RED)
            if report.is_terminal:
                continue
            for feature in FEATURE_NAMES:
                raw = report.raw_components[feature]
                normalized = report.normalized_components[feature]
                weight = report.weights_used[feature]
                active = feature in evaluator.enabled_features
                rows.append({
                    "case_id": case_id, "family": family, "candidate_id": candidate,
                    "phase": report.phase_info["phase_label"], "feature": feature,
                    "active": active, "raw": raw, "raw_over_scale": raw / evaluator.scales[feature],
                    "normalized": normalized, "weight": weight,
                    "clipped": active and abs(raw) > evaluator.scales[feature],
                    "contribution": weight * normalized, "abs_contribution": abs(weight * normalized),
                    "total_score": report.total_score,
                })
    details = pd.DataFrame(rows)
    summary = details.groupby(["candidate_id", "phase", "feature"], sort=False).agg(
        cases=("case_id", "count"),
        clipping_rate=("clipped", "mean"),
        mean_contribution=("contribution", "mean"),
        mean_abs_contribution=("abs_contribution", "mean"),
    ).reset_index()
    reference = details[details["candidate_id"].eq("H6")]
    corr = reference.pivot(index="case_id", columns="feature", values="normalized").corr()
    logger.save_json("cchef_diagnostic_states.json", [
        {"case_id": case_id, "family": family, "state": encode_state(state)}
        for case_id, family, state in cases
    ])
    logger.save_csv("cchef_components_by_position.csv", details)
    logger.save_csv("cchef_components_by_phase.csv", summary)
    logger.save_csv("cchef_h6_component_correlations.csv", corr.rename_axis("feature").reset_index())

    contributions = details.pivot_table(
        index="candidate_id", columns="feature", values="abs_contribution", aggfunc="mean",
    ).reindex(index=list(configs), columns=FEATURE_NAMES)
    fig_dir = logger.figures_dir
    ax = contributions.plot.barh(stacked=True, figsize=(10, max(4, 0.46 * len(configs))))
    ax.set_xlabel("Mean absolute weighted contribution across diagnostic positions")
    ax.set_ylabel("")
    ax.legend(ncol=len(FEATURE_NAMES), loc="lower right")
    ax.figure.tight_layout()
    ax.figure.savefig(fig_dir / "cchef_component_contributions.png", dpi=180)
    plt.close(ax.figure)
    return summary


def save_feature_ablation(logger, pairs):
    features = pairs[pairs["agent_a"].str.startswith("H6_no_")].copy()
    if features.empty:
        return
    keys = ["budget_mode", "agent_b"]
    reference = pairs[pairs["agent_a"].eq("H6")][keys + ["score_a", "games_completed"]]
    compared = features.merge(reference, on=keys, suffixes=("_ablation", "_h6"), validate="many_to_one")
    valid = compared["games_completed_ablation"].gt(0) & compared["games_completed_h6"].gt(0)
    compared["score_delta_without_feature"] = (
        compared["score_a_ablation"] - compared["score_a_h6"]
    ).where(valid)
    compared["feature"] = compared["agent_a"].str.removeprefix("H6_no_")
    logger.save_csv("cchef_feature_ablation_vs_h6.csv", compared)
    plot = compared.pivot(index="feature", columns=keys, values="score_delta_without_feature").reindex(FEATURE_NAMES)
    if not np.isfinite(plot.to_numpy(dtype=float)).any():
        return
    plot.columns = [" / ".join(column) for column in plot.columns]
    ax = plot.plot.barh(figsize=(11, 6))
    ax.axvline(0, color="black", lw=0.8)
    ax.set_xlabel("Score without feature minus H6, on completed games")
    ax.figure.tight_layout()
    fig_dir = logger.figures_dir
    ax.figure.savefig(fig_dir / "cchef_feature_ablation.png", dpi=180)
    plt.close(ax.figure)
