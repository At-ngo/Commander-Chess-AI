import random
from dataclasses import replace

import pytest

from commander_game_engine import engine, native_backend, rules
from commander_game_engine.actions import AtomicAction
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions, has_legal_action


@pytest.fixture
def native(monkeypatch):
    module = pytest.importorskip("commander_game_engine_native")
    assert hasattr(module, "apply_action"), "Build the current native engine wheel."
    monkeypatch.setattr(native_backend, "_native", module, raising=False)
    return module


def test_initial_formation_is_identical(native, monkeypatch):
    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "python")
    source = create_initial_state()
    assert native_backend.decode_state(native.initial_state()) == source
    assert [p[0] for p in native.initial_state()[0]] == list(source.pieces)


@pytest.mark.parametrize("start,end", [(None, (2, 4)), ((-1, -1), (2, 4)),
                                       ((1, 4), None), ((1, 4), (12, 4))])
def test_invalid_coordinates_keep_python_verdict(native, monkeypatch, start, end):
    from commander_game_engine.actions import ActionType

    state = create_initial_state()
    action = AtomicAction(ActionType.MOVE, "red_aircraft_1", start, end)
    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "python")
    expected = engine.apply_action(state, action)
    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")
    assert not expected.accepted
    assert engine.apply_action(state, action) == expected


@pytest.mark.parametrize("seed", [0, 7, 42, 2026])
def test_native_engine_matches_python_trace(native, monkeypatch, seed):
    rng = random.Random(seed)
    state = create_initial_state()
    for step in range(100):
        monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "python")
        expected = generate_legal_actions(state)
        has_move = has_legal_action(state)
        in_check = rules.is_commander_in_check(state, state.current_player)
        if not expected:
            break
        selected = rng.choice(expected)
        invalid = replace(selected, piece_id="missing") if isinstance(selected, AtomicAction) else selected
        source = state.copy()
        probes = [(selected, True), (selected, False), (invalid, True)]
        if step % 10 == 0:
            probes.extend((action, False) for action in rng.sample(expected, min(6, len(expected))))
        reference = [engine.apply_action(state, action, check_terminal=terminal) for action, terminal in probes]

        monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")
        assert generate_legal_actions(state) == expected, (seed, step)
        assert has_legal_action(state) == has_move
        assert rules.is_commander_in_check(state, state.current_player) == in_check
        for (action, terminal), result in zip(probes, reference):
            actual = engine.apply_action(state, action, check_terminal=terminal)
            assert actual == result, (seed, step, action, terminal)
            assert vars(actual.state) == vars(result.state)
            assert list(actual.state.pieces) == list(result.state.pieces)
        assert state == source
        state = reference[0].state
        if reference[0].terminal:
            assert not generate_legal_actions(state)
            assert not engine.apply_action(state, selected).accepted
            break
