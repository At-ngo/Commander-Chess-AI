from commander_game_engine.engine import preview_action
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions


def test_state_copy_rebinds_piece_and_cargo_aliases():
    origin = create_initial_state()
    piece = next(iter(origin.pieces.values()))
    origin.snapshot_probe = {"piece": piece, "cargo": piece.cargo}
    piece.snapshot_probe = origin

    cloned = origin.copy()

    assert cloned.snapshot_probe["piece"] is cloned.pieces[piece.id]
    assert cloned.snapshot_probe["cargo"] is cloned.pieces[piece.id].cargo
    assert cloned.pieces[piece.id].snapshot_probe is cloned
    cloned.snapshot_probe["cargo"].append("probe")
    assert "probe" not in piece.cargo


def test_preview_state_is_independent_from_origin():
    origin = create_initial_state()
    snapshot = origin.copy()
    move = generate_legal_actions(origin)[0]

    result = preview_action(origin, move)

    assert result.accepted
    assert origin == snapshot
    for piece_id, piece in result.state.pieces.items():
        assert piece is not origin.pieces[piece_id]
        assert piece.cargo is not origin.pieces[piece_id].cargo
