"""Summarize candidate results for review without promoting a configuration."""

import pandas as pd


def summarize_candidate_validation(pairs: pd.DataFrame) -> pd.DataFrame:
    """Give each opponent equal weight within a budget mode."""
    summary = []
    for (mode, candidate), rows in pairs.groupby(["budget_mode", "agent_a"], sort=False):
        completed = int(rows["games_completed"].sum())
        scheduled = int(rows["total_games"].sum())
        scored = rows["games_completed"].gt(0) & rows["score_a"].notna()
        summary.append({
            "budget_mode": mode,
            "candidate_id": candidate,
            "opponents": len(rows),
            "opponents_with_score": int(scored.sum()),
            "scheduled_games": scheduled,
            "completed_games": completed,
            "completion_rate": completed / scheduled if scheduled else None,
            "truncated_games": int(rows["truncated_games"].sum()),
            "timeout_games": int(rows["timeout_games"].sum()),
            "error_games": int(rows["error_games"].sum()),
            "mean_opponent_score": rows["score_a"].mean() if scored.all() else None,
            "max_pair_p95_ms": rows["p95_decision_ms_a"].max(),
        })
    table = pd.DataFrame(summary)
    return table.sort_values(
        ["budget_mode", "mean_opponent_score", "completion_rate", "max_pair_p95_ms"],
        ascending=[True, False, False, True], na_position="last",
    ).reset_index(drop=True)
