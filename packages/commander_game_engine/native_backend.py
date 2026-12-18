"""Data adapter between the Python public API and the standalone DEC-028 core."""

from __future__ import annotations

from copy import copy, deepcopy
import os

from .actions import ActionType, AtomicAction, TurnCommand, TurnCommandType
from .game_state import CompoundTurnState, GameState, GameStatus, Piece, PieceType, Player

ENGINE_BACKEND = os.environ.get("COMMANDER_CHESS_ENGINE", "python")
if ENGINE_BACKEND == "cpp":
    import commander_game_engine_native as _native

    if not hasattr(_native, "apply_action"):
        raise ImportError("Rebuild the commander-game-engine-native wheel to use the DEC-028 C++ engine")
elif ENGINE_BACKEND != "python":
    raise ValueError("COMMANDER_CHESS_ENGINE must be 'python' or 'cpp'")

_PIECES = tuple(PieceType)
_PLAYERS = tuple(Player)
_STATUSES = tuple(GameStatus)
_ATOMIC = tuple(ActionType)
_COMMANDS = tuple(TurnCommandType)
_PIECE_CODE = {piece: i for i, piece in enumerate(_PIECES)}
_SIDE_CODE = {side: i for i, side in enumerate(_PLAYERS)}
_STATUS_CODE = {status: i for i, status in enumerate(_STATUSES)}
_ACTION_CODE = {action: i for i, action in enumerate((*_ATOMIC, *_COMMANDS))}


def encode_state(state: GameState) -> tuple:
    if (state.board.ROWS, state.board.COLS) != (12, 11):
        raise ValueError("The C++ backend requires a 12×11 board")
    ct = state.compound_turn
    pieces = [
        (p.id, _PIECE_CODE[p.piece_type], _SIDE_CODE[p.owner], p.position,
         p.carried_by or "", p.cargo, p.is_heroic)
        for p in state.pieces.values()
    ]
    return (
        pieces, _SIDE_CODE[state.current_player], _STATUS_CODE[state.game_status],
        state.turn_number, state.action_count,
        (ct.root_transport_id, ct.origin, ct.actions_used, ct.acted_piece_ids) if ct else None,
        [state.scores.get(side, state.scores.get(side.value, 0)) for side in _PLAYERS],
        getattr(state, "_engine_terminal", False),
    )


def decode_state(data: tuple, before: GameState | None = None) -> GameState:
    pieces, player, status, turn, count, ct, scores, terminal = data
    state = GameState() if before is None else copy(before)
    if before is not None:
        state.board = deepcopy(before.board)
        state.elapsed_time = before.elapsed_time.copy()
    state.pieces = {
        pid: Piece(pid, _PIECES[kind], _PLAYERS[side], pos, parent or None, cargo, heroic)
        for pid, kind, side, pos, parent, cargo, heroic in pieces
    }
    state.current_player = _PLAYERS[player]
    state.game_status = _STATUSES[status]
    state.turn_number = turn
    state.action_count = count
    state.compound_turn = CompoundTurnState(*ct) if ct is not None else None
    if before is None:
        state.scores = dict(zip(_PLAYERS, scores))
    else:
        state.scores = before.scores.copy()
        for side, score in zip(_PLAYERS, scores):
            key = side if side in before.scores or not before.scores else side.value
            if key in before.scores or score:
                state.scores[key] = score
        _restore_annotations(before, state)
    if terminal:
        state._engine_terminal = True
        state._engine_winner = {GameStatus.RED_WIN: Player.RED, GameStatus.BLUE_WIN: Player.BLUE}.get(state.game_status)
    return state


_STATE_FIELDS = frozenset(GameState.__dataclass_fields__) | {"_engine_terminal", "_engine_winner"}
_PIECE_FIELDS = frozenset(Piece.__dataclass_fields__)


def _restore_annotations(before: GameState, after: GameState) -> None:
    extra_state = vars(before).keys() - _STATE_FIELDS
    annotated_pieces = [p for p in before.pieces.values() if len(vars(p)) > len(_PIECE_FIELDS)]
    if not extra_state and not annotated_pieces:
        return
    memo = {
        id(before): after, id(before.pieces): after.pieces, id(before.board): after.board,
        id(before.scores): after.scores, id(before.elapsed_time): after.elapsed_time,
    }
    for pid, piece in after.pieces.items():
        original = before.pieces[pid]
        memo[id(original)] = piece
        memo[id(original.cargo)] = piece.cargo
    for key in extra_state:
        setattr(after, key, deepcopy(getattr(before, key), memo))
    for original in annotated_pieces:
        if original.id in after.pieces:
            piece = after.pieces[original.id]
            for key in vars(original).keys() - _PIECE_FIELDS:
                setattr(piece, key, deepcopy(getattr(original, key), memo))


def encode_action(action: AtomicAction | TurnCommand) -> tuple:
    if isinstance(action, TurnCommand):
        return (_ACTION_CODE.get(action.command_type, 8), "", None, None, "", "", "", True)
    return (
        _ACTION_CODE.get(action.action_type, 8), action.piece_id, action.start, action.end,
        action.target_piece_id or "", action.carrier_id or "", action.passenger_id or "", action.carry_cargo,
    )


def decode_action(data: tuple) -> AtomicAction | TurnCommand:
    kind, pid, start, end, target, carrier, passenger, carry = data
    if kind >= len(_ATOMIC):
        return TurnCommand(_COMMANDS[kind - len(_ATOMIC)])
    return AtomicAction(_ATOMIC[kind], pid, start, end, target or None, carrier or None, passenger or None, carry)


def legal_actions(state: GameState, piece_id: str = "") -> list[AtomicAction | TurnCommand]:
    return [decode_action(action) for action in _native.legal_actions(encode_state(state), piece_id)]


def has_legal_action(state: GameState) -> bool:
    return _native.has_legal_action(encode_state(state))


def commander_in_check(state: GameState, player: Player) -> bool:
    return _native.commander_in_check(encode_state(state), _SIDE_CODE[player])


def square_attacked(state, target, player):
    return _native.square_attacked(encode_state(state), target, _SIDE_CODE[player])


def defense_positions(state, player, excluded, include_centers, target=None):
    return frozenset(_native.defense_positions(
        encode_state(state), _SIDE_CODE[player], excluded or "", include_centers, target,
    ))


def initial_state() -> GameState:
    return decode_state(_native.initial_state())


def _decode_verdict(data):
    from .rules import RuleCode, RuleResult

    code, detail = data
    verdict = RuleCode(code)
    return RuleResult(verdict is RuleCode.OK, verdict, detail)


def validate_action(state: GameState, action: AtomicAction, full: bool):
    return _decode_verdict(_native.validate_action(encode_state(state), encode_action(action), full))


def validate_safety(state, action):
    return _decode_verdict(_native.validate_safety(encode_state(state), encode_action(action)))


def validate_transport_plan(state, plan):
    return _decode_verdict(_native.validate_transport_plan(encode_state(state), list(plan.items())))


def validate_deployment(state, remaining, plan):
    return _decode_verdict(_native.validate_deployment(encode_state(state), remaining, list(plan.items())))


def apply_action(state: GameState, action: AtomicAction | TurnCommand, check_terminal: bool):
    from .engine import EngineEvent, EngineEventType, EngineResult
    from .rules import RuleCode, RuleResult

    if isinstance(action, TurnCommand) and action.command_type not in _COMMANDS and not (
        state.game_status is not GameStatus.ONGOING or getattr(state, "_engine_terminal", False)
    ):
        return EngineResult(False, state.copy(), RuleResult(False, RuleCode.INVALID_ACTION, "Lệnh điều khiển lượt không hợp lệ."))
    code, detail, data, events, winner, reason = _native.apply_action(
        encode_state(state), encode_action(action), check_terminal
    )
    rule = RuleCode(code)
    if rule is not RuleCode.OK:
        return EngineResult(False, state.copy(), RuleResult(False, rule, detail))
    return EngineResult(
        True, decode_state(data, state), RuleResult(True, rule, detail),
        [EngineEvent(EngineEventType(kind), piece or None, desc, points) for kind, piece, desc, points in events],
        _PLAYERS[winner] if winner >= 0 else None, bool(reason), reason or None,
    )
