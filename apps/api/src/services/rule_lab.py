"""Run rule probes against the package engine without the gameplay mock adapter."""

from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException

from commander_game_engine import engine
from commander_game_engine.actions import ActionType, AtomicAction, TurnCommand
from commander_game_engine.game_state import GameState, Piece, PieceType, Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions

from ..models.common import Position
from ..models.enums import ActionType as ApiActionType, PieceType as ApiPieceType, Side
from ..models.game import LegalAction, PieceState
from .rule_scenarios import SCENARIOS, Scenario


ACTION_TYPES = {
    ActionType.MOVE: ApiActionType.MOVE,
    ActionType.CAPTURE: ApiActionType.CAPTURE_REPLACE,
    ActionType.BOMB: ApiActionType.CAPTURE_STAND,
    ActionType.BOMBARD: ApiActionType.CAPTURE_STAND,
    ActionType.BOARD: ApiActionType.BOARD,
    ActionType.PICKUP: ApiActionType.BOARD,
}


def api_piece_type(piece_type: PieceType) -> ApiPieceType:
    return ApiPieceType.ANTI_AIR if piece_type == PieceType.ANTI_AIRCRAFT else ApiPieceType[piece_type.name]


def api_position(square: tuple[int, int]) -> Position:
    y, x = square
    return Position(x=x, y=y)


def piece_dto(state: GameState, piece: Piece) -> PieceState:
    root = piece
    while root.carried_by is not None:
        root = state.pieces[root.carried_by]
    return PieceState(
        piece_id=piece.id, side=Side[piece.owner.name], type=api_piece_type(piece.piece_type),
        position=api_position(root.position), is_hero=piece.is_heroic,
        carrying_piece_ids=piece.cargo, carried_by_id=piece.carried_by,
    )


def action_dto(state: GameState, action_id: str, action: AtomicAction | TurnCommand) -> dict:
    if isinstance(action, TurnCommand):
        origin = api_position(state.compound_turn.origin)
        return {
            **LegalAction(action_id=action_id, action_type=ApiActionType.END_TURN,
                          piece_id="COMPOUND", from_pos=origin, to_pos=origin,
                          notation="", description="").model_dump(),
            "operation": action.command_type.value,
        }
    actor = state.pieces[action.piece_id]
    kind = ACTION_TYPES[action.action_type]
    operation = action.action_type.value
    if actor.carried_by and kind == ApiActionType.MOVE:
        kind = ApiActionType.DEPLOY
        operation = "deploy"
    elif kind == ApiActionType.MOVE and actor.cargo and action.carry_cargo:
        kind = ApiActionType.STACK_MOVE
        operation = "stack_move"
    return {
        **LegalAction(action_id=action_id, action_type=kind, piece_id=actor.id,
                      from_pos=api_position(action.start), to_pos=api_position(action.end),
                      target_piece_id=action.target_piece_id, carry_cargo=action.carry_cargo,
                      notation="", description="").model_dump(),
        "operation": operation,
    }


@lru_cache(maxsize=1)
def engine_version() -> str:
    source = sha256()
    for path in sorted(Path(engine.__file__).parent.glob("*.py")):
        source.update(path.name.encode())
        source.update(path.read_bytes())
    return f"python-{source.hexdigest()[:12]}"


def catalogue() -> dict:
    return {
        "engine_version": engine_version(),
        "scenarios": [
            {"id": case.id, "title": case.title, "piece_type": api_piece_type(case.piece_type)}
            for case in SCENARIOS.values()
        ],
    }


@dataclass
class Session:
    id: str
    scenario: Scenario | None
    side: Side
    state: GameState
    actions: dict[str, AtomicAction | TurnCommand]
    version: int = 1
    terminal: str | None = None
    winner: str | None = None
    touched: float = field(default_factory=monotonic)
    lock: Lock = field(default_factory=Lock)


SESSIONS: OrderedDict[str, Session] = OrderedDict()
SESSIONS_LOCK = Lock()
SESSION_TTL_SECONDS = 3600
MAX_SESSIONS = 128


def initial_state(scenario: Scenario | None, side: Side) -> GameState:
    if scenario:
        return scenario.state.copy()
    state = create_initial_state()
    state.current_player = Player[side.name]
    return state


def legal_actions(state: GameState) -> dict[str, AtomicAction | TurnCommand]:
    return {str(index): action for index, action in enumerate(generate_legal_actions(state))}


def snapshot(session: Session) -> dict:
    state = session.state
    case = session.scenario
    probe = None
    if case and state.action_count == 0 and not session.terminal:
        probe = action_dto(state, "probe", case.action)
    return {
        "session_id": session.id,
        "state_version": session.version,
        "side_to_move": Side[state.current_player.name],
        "turn_index": state.turn_number,
        "pieces": [piece_dto(state, piece) for piece in state.pieces.values()],
        "legal_actions": [action_dto(state, id, action) for id, action in session.actions.items()],
        "probe": probe,
        "expected": {"accepted": case.expected, "terminal": case.terminal, "event": case.event,
                     "code": case.code}
        if case else None,
        "terminal": session.terminal,
        "winner": session.winner,
    }


def open_session(scenario_id: str | None, side: Side) -> dict:
    case = SCENARIOS.get(scenario_id) if scenario_id is not None else None
    if scenario_id is not None and case is None:
        raise HTTPException(404, detail={"code": "RULE_SCENARIO_NOT_FOUND"})
    state = initial_state(case, side)
    session = Session(uuid4().hex, case, side, state, legal_actions(state))
    response = snapshot(session)
    with SESSIONS_LOCK:
        expired = monotonic() - SESSION_TTL_SECONDS
        while SESSIONS and (next(iter(SESSIONS.values())).touched < expired
                            or len(SESSIONS) >= MAX_SESSIONS):
            SESSIONS.popitem(last=False)
        SESSIONS[session.id] = session
    return response


def get_session(session_id: str) -> Session:
    with SESSIONS_LOCK:
        session = SESSIONS.get(session_id)
        if session is None or session.touched < monotonic() - SESSION_TTL_SECONDS:
            SESSIONS.pop(session_id, None)
            raise HTTPException(404, detail={"code": "RULE_SESSION_EXPIRED"})
        session.touched = monotonic()
        SESSIONS.move_to_end(session_id)
        return session


def check_version(session: Session, version: int) -> None:
    if version != session.version:
        raise HTTPException(409, detail={"code": "RULE_SESSION_CHANGED"})


def reset_session(session_id: str, version: int) -> dict:
    session = get_session(session_id)
    with session.lock:
        check_version(session, version)
        state = initial_state(session.scenario, session.side)
        actions = legal_actions(state)
        session.state, session.actions = state, actions
        session.terminal = session.winner = None
        session.version += 1
        return snapshot(session)


def try_action(session_id: str, version: int, action_id: str) -> dict:
    session = get_session(session_id)
    with session.lock:
        check_version(session, version)
        case = session.scenario if session.state.action_count == 0 and not session.terminal else None
        is_probe = action_id == "probe" and case is not None
        action = case.action if is_probe else session.actions.get(action_id)
        if action is None:
            raise HTTPException(404, detail={"code": "RULE_ACTION_NOT_FOUND"})

        result = engine.apply_action(session.state, action)
        events = [event.event_type.value for event in result.events]
        generated = action in session.actions.values()
        matches = None
        if is_probe:
            matches = (
                case.expected == result.accepted == generated
                and (case.code is None or case.code == result.verdict.code.value)
                and (case.terminal is None or case.terminal == result.terminal_reason)
                and (case.event is None or case.event in events)
            )
        removed = [piece_dto(session.state, piece) for id, piece in session.state.pieces.items()
                   if id not in result.state.pieces]
        if result.accepted:
            actions = {} if result.terminal else legal_actions(result.state)
            session.state, session.actions = result.state, actions
            session.terminal = result.terminal_reason
            session.winner = result.winner.name if result.winner else None
            session.version += 1
        return {
            "session": snapshot(session),
            "verdict": {
                "accepted": result.accepted,
                "code": result.verdict.code.value,
                "reason": result.verdict.reason,
                "generated": generated,
                "matches": matches,
                "terminal": result.terminal_reason,
                "events": events,
                "removed": removed,
            },
        }
