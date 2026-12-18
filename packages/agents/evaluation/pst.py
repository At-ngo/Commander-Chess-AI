"""Optional piece-square tables for CCHEF position experiments."""

from math import isfinite

from commander_game_engine.game_state import PieceType, Player

from .material_table import CCHEF_BASE_POINTS


def resolve_pst(config):
    if config is None:
        return None
    if config["mode"] not in ("only", "replace_static"):
        raise ValueError("PST mode must be only or replace_static.")

    def table(source):
        resolved = {PieceType(key): tuple(float(value) for value in row) for key, row in source.items()}
        if not resolved or any(len(row) != 132 or not all(map(isfinite, row)) for row in resolved.values()):
            raise ValueError("Each PST row must contain 132 finite values.")
        return resolved

    midgame = table(config["midgame"])
    endgame = table(config["endgame"]) if config.get("endgame") is not None else midgame
    if midgame.keys() != endgame.keys():
        raise ValueError("PST phases must cover the same piece types.")
    return config["mode"], midgame, endgame


def pst_phase(state):
    """Share phase across both sides. Count carried combat material at base value."""
    return min(1.0, sum(
        CCHEF_BASE_POINTS[p.piece_type]
        for p in state.pieces.values()
        if p.piece_type not in (PieceType.COMMANDER, PieceType.HEADQUARTERS)
    ) / 880.0)


def pst_bonus(p, side, pst, phase):
    _, midgame, endgame = pst
    if p.carried_by is not None or p.position is None or p.piece_type not in midgame:
        return None
    y, x = p.position
    index = (y if side == Player.RED else 11 - y) * 11 + x
    return phase * midgame[p.piece_type][index] + (1.0 - phase) * endgame[p.piece_type][index]
