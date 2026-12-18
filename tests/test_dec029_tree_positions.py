"""Validate the four trace inputs independently of search and the evaluator."""

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages"))
from agents.dec029_tree_tracer import build_dec029_signature_tree_cases, replay_dec029_setup
from commander_game_engine import rules
from commander_game_engine.game_state import Player


def test_dec029_rejects_illegal_engineer_cargo():
    first = build_dec029_signature_tree_cases()[0]
    # Put the infantry one orthogonal step from the empty engineer on the bank.
    setup = first.setup_actions[:2] + ("MOVE:red_infantry_1@(4,2)->(5,2)", first.setup_actions[3])
    loaded = replay_dec029_setup(setup + (first.setup_actions[2],))
    assert loaded.pieces["red_engineer_1"].cargo == ["red_artillery_1"]
    with pytest.raises(ValueError, match="not uniquely legal"):
        replay_dec029_setup(setup + (
            "BOARD:red_infantry_1@(5,2)->(5,3)#target=red_engineer_1#carrier=red_engineer_1",
        ))


def test_dec029_reachable_tree_positions_and_mechanics():
    cases = build_dec029_signature_tree_cases()
    assert [len(c.setup_actions) for c in cases] == [4, 8, 2, 14]
    for case in cases:
        assert len(case.state.pieces) == 38
        assert not rules.state_commanders_face(case.state)
        assert case.state.current_player == Player.RED
        assert case.state.compound_turn is None
        assert not any(rules.is_commander_in_check(case.state, p) for p in (Player.RED, Player.BLUE))
    a, b, c, d = (case.state for case in cases)
    split, mobile, bomb, captured = (
        replay_dec029_setup(case.setup_actions + (case.witness_action,)) for case in cases
    )
    assert a.pieces["red_engineer_1"].cargo == ["red_artillery_1"]
    assert split.current_player == Player.RED and split.compound_turn is not None
    assert split.pieces["red_artillery_1"].position == (5, 3)
    assert split.pieces["red_engineer_1"].position == (6, 3)
    assert b.pieces["red_engineer_1"].cargo == ["red_anti_aircraft_1"]
    assert mobile.pieces["red_engineer_1"].cargo == ["red_anti_aircraft_1"]
    assert mobile.pieces["red_engineer_1"].position == (5, 4)
    plane = b.pieces["blue_aircraft_1"].position
    assert plane == (6, 4) and plane not in rules.defended_positions(b, Player.RED)
    assert plane in rules.defended_positions(mobile, Player.RED)
    assert bomb.pieces["red_navy_1"].position == c.pieces["red_navy_1"].position == (5, 1)
    assert "blue_anti_aircraft_1" not in bomb.pieces
    assert d.pieces["blue_navy_2"].cargo == ["blue_tank_1"]
    assert d.pieces["blue_tank_1"].cargo == ["blue_infantry_1"]
    assert {"blue_navy_2", "blue_tank_1", "blue_infantry_1"}.isdisjoint(captured.pieces)
