from research.experiments.common.match_runner import run_match
from research.experiments.common.imports import RandomAgent


def test_truncated_match_counts_last_played_turn():
    match = run_match(RandomAgent(seed=42), RandomAgent(seed=2026), max_turns=1)

    assert match.result_status == "truncated"
    assert match.reason == "MAX_MOVES_EXCEEDED"
    assert match.turn_count == 1
    assert match.moves[-1].turn_number == match.turn_count
    assert not match.completed
    assert match.winner is None
