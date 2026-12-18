import random

import pytest

from commander_game_engine.engine import apply_action
from commander_game_engine.game_state import GameStatus, PieceType
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine import move_generator


def test_native_geometry_matches_python_for_every_origin():
    native = pytest.importorskip("commander_game_engine_native")
    for piece_type in PieceType:
        for heroic in (False, True):
            for row in range(12):
                for col in range(11):
                    assert native.candidate_geometry(piece_type.value, heroic, row, col) == (
                        move_generator._python_candidate_geometry(piece_type, heroic, (row, col), 12, 11)
                    )


@pytest.mark.parametrize("seed", [42, 2026])
def test_native_geometry_preserves_legal_action_order_and_transitions(monkeypatch, seed):
    native = pytest.importorskip("commander_game_engine_native")
    monkeypatch.setattr(move_generator, "_native_candidate_geometry", native.candidate_geometry, raising=False)
    rng = random.Random(seed)
    python_state = create_initial_state()
    native_state = create_initial_state()
    for _ in range(24):
        monkeypatch.setattr(move_generator, "GEOMETRY_BACKEND", "python")
        actions = move_generator.generate_legal_actions(python_state, include_unsupported=True)
        action = rng.choice(actions.actions)
        expected = apply_action(python_state, action)

        monkeypatch.setattr(move_generator, "GEOMETRY_BACKEND", "cpp")
        native_actions = move_generator.generate_legal_actions(native_state, include_unsupported=True)
        assert native_actions == actions
        actual = apply_action(native_state, action)
        assert actual == expected
        assert vars(actual.state) == vars(expected.state)
        python_state, native_state = expected.state, actual.state
        if python_state.game_status is not GameStatus.ONGOING:
            break
