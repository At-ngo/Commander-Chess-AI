"""
Commander Chess AI — Game Session Routes
Aligned with docs/API_CONTRACT.md Section 3.3
"""

import uuid
import random
from fastapi import APIRouter, HTTPException, status

from ..models.enums import Side
from ..models.game import (
    GameState,
    CreateGameRequest,
    ActionRequest,
    ActionResponse,
    EndTurnRequest,
    AiStepRequest,
    ResignRequest,
    DrawRequest,
)
from .agents import REGISTERED_AGENTS
from ..services.alpha_beta import DEPTH6_AGENT_ID
from ..services.engine_adapter import (
    AgentSelectionError,
    default_engine_adapter,
    select_agent_action_with_telemetry,
)
from ..services.game_session_store import session_store

router = APIRouter(prefix="/games", tags=["Games"])


def _check_depth6_available(agent_id: str | None) -> None:
    if (agent_id or "").strip().upper().replace("-", "_") == DEPTH6_AGENT_ID and DEPTH6_AGENT_ID not in REGISTERED_AGENTS:
        raise HTTPException(
            status_code=404,
            detail={"code": "AGENT_NOT_FOUND", "message": "Alpha-Beta độ sâu 6 cần tìm kiếm và lượng giá C++."},
        )


@router.post("", response_model=GameState, status_code=status.HTTP_201_CREATED)
def create_game(request: CreateGameRequest) -> GameState:
    """Khởi tạo một ván cờ mới (Người vs AI, AI vs AI, hoặc Người vs Người)"""
    _check_depth6_available(request.red_agent_id)
    _check_depth6_available(request.blue_agent_id)
    game_id = f"game_{uuid.uuid4().hex[:12]}"
    state = default_engine_adapter.create_initial_state(game_id=game_id, mode=request.mode)
    state = state.model_copy(
        update={
            "red_agent_id": request.red_agent_id or "RULE_BASED_AGENT",
            "blue_agent_id": request.blue_agent_id or "HEURISTIC_AGENT",
            "player_side": request.player_side or Side.RED,
        }
    )
    session_store.save(state)
    return state


@router.get("/{game_id}", response_model=GameState)
def get_game(game_id: str) -> GameState:
    """Truy vấn trạng thái hiện tại của phiên chơi"""
    state = session_store.get(game_id)
    if not state:
        raise HTTPException(
            status_code=404,
            detail={"code": "GAME_NOT_FOUND", "message": f"Không tìm thấy ván đấu '{game_id}'"},
        )
    return state


@router.post("/{game_id}/actions", response_model=ActionResponse)
def execute_action(game_id: str, request: ActionRequest) -> ActionResponse:
    """Gửi và thực thi một hành động (di chuyển, ăn quân, cõng quân)"""
    state = session_store.get(game_id)
    if not state:
        raise HTTPException(
            status_code=404,
            detail={"code": "GAME_NOT_FOUND", "message": f"Không tìm thấy ván đấu '{game_id}'"},
        )

    if state.status.value == "GAME_OVER":
        raise HTTPException(
            status_code=409,
            detail={"code": "GAME_ALREADY_OVER", "message": "Ván đấu đã kết thúc, không thể thực hiện thêm nước đi."},
        )

    try:
        if request.action_id is not None:
            match = next((a for a in state.legal_actions if a.action_id == request.action_id), None)
            if not match or (match.piece_id, match.action_type, match.to_pos, match.target_piece_id, match.carry_cargo) != (
                request.piece_id, request.action_type, request.to_pos, request.target_piece_id, request.carry_cargo
            ):
                raise ValueError("Hành động không khớp danh sách nước hợp lệ của ván.")
        next_state, event = default_engine_adapter.apply_action(state, request)
        session_store.save(next_state)
        return ActionResponse(
            state_version=next_state.state_version,
            event=event,
            game_state=next_state,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=409,
            detail={"code": "ILLEGAL_ACTION", "message": str(e)},
        )


@router.post("/{game_id}/end-turn", response_model=GameState)
def end_turn(game_id: str, request: EndTurnRequest) -> GameState:
    """Chủ động kết thúc sớm lượt tổ hợp cõng quân"""
    state = session_store.get(game_id)
    if not state:
        raise HTTPException(
            status_code=404,
            detail={"code": "GAME_NOT_FOUND", "message": f"Không tìm thấy ván đấu '{game_id}'"},
        )

    from ..models.common import Position
    from ..models.enums import ActionType, TurnPhase

    if request.state_version != state.state_version:
        raise HTTPException(status_code=409, detail={"code": "STATE_VERSION_MISMATCH", "message": "Phiên bản ván đã thay đổi."})
    if state.turn_phase != TurnPhase.STACK_ACTIVE:
        return state
    try:
        next_state, _ = default_engine_adapter.apply_action(state, ActionRequest(
            action_type=ActionType.END_TURN, piece_id="COMPOUND",
            to_pos=state.compound_origin or Position(x=0, y=0), state_version=request.state_version,
        ))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"code": "ILLEGAL_ACTION", "message": str(exc)}) from exc
    session_store.save(next_state)
    return next_state


@router.post("/{game_id}/ai-step", response_model=ActionResponse)
def ai_step(game_id: str, request: AiStepRequest) -> ActionResponse:
    """Kích hoạt một bước đi của AI từ các nước hợp lệ (gồm cả tổ hợp cõng quân)"""
    state = session_store.get(game_id)
    if not state:
        raise HTTPException(
            status_code=404,
            detail={"code": "GAME_NOT_FOUND", "message": f"Không tìm thấy ván đấu '{game_id}'"},
        )

    if state.status.value == "GAME_OVER":
        raise HTTPException(
            status_code=409,
            detail={"code": "GAME_ALREADY_OVER", "message": "Ván đấu đã kết thúc, AI không thể đi."},
        )

    from ..models.enums import ActionType, Side, TurnPhase

    # Trong chế độ HUMAN_VS_AI: AI điều khiển phe đối diện người chơi
    if state.mode.value == "HUMAN_VS_AI":
        player_side = state.player_side or Side.RED
        ai_side = Side.BLUE if player_side == Side.RED else Side.RED
        if state.side_to_move != ai_side:
            raise HTTPException(status_code=409, detail={"code": "WRONG_TURN", "message": "Chưa đến lượt AI."})
    else:
        # AI_VS_AI hoặc khán giả
        ai_side = state.side_to_move

    # Xác định tác tử xử lý nước đi
    target_agent_id = request.agent_id
    if not target_agent_id:
        if ai_side == Side.RED:
            target_agent_id = state.red_agent_id or "RULE_BASED_AGENT"
        else:
            target_agent_id = state.blue_agent_id or "HEURISTIC_AGENT"

    _check_depth6_available(target_agent_id)
    try:
        chosen_action, telemetry = select_agent_action_with_telemetry(
            state,
            target_agent_id,
            ai_side,
            time_budget_ms=request.time_budget_ms,
        )
    except AgentSelectionError as exc:
        raise HTTPException(
            status_code=500,
            detail={"code": "AGENT_INTERNAL_ERROR", "message": "Tác tử đã chọn không thể tính nước đi."},
        ) from exc

    if not chosen_action:
        raise HTTPException(
            status_code=409,
            detail={"code": "NO_LEGAL_ACTIONS", "message": f"Không còn nước đi hợp lệ cho phe {ai_side.value}."},
        )

    if chosen_action.action_type == ActionType.END_TURN:
        action_req = ActionRequest(
            action_type=ActionType.END_TURN,
            piece_id="COMPOUND",
            to_pos=chosen_action.to_pos,
            target_piece_id=None,
            state_version=state.state_version,
            carry_cargo=True,
            is_compound_action=False,
        )
    else:
        action_req = ActionRequest(
            action_type=chosen_action.action_type,
            piece_id=chosen_action.piece_id,
            to_pos=chosen_action.to_pos,
            target_piece_id=chosen_action.target_piece_id,
            state_version=state.state_version,
            carry_cargo=chosen_action.carry_cargo,
            is_compound_action=(state.turn_phase == TurnPhase.STACK_ACTIVE),
        )
    next_state, event = default_engine_adapter.apply_action(state, action_req)
    if telemetry:
        if event.details is None:
            event.details = {}
        event.details["telemetry"] = telemetry
    session_store.save(next_state)
    return ActionResponse(
        state_version=next_state.state_version,
        event=event,
        game_state=next_state,
    )


@router.post("/{game_id}/resign", response_model=GameState)
def resign_game(game_id: str, request: ResignRequest) -> GameState:
    """Người chơi hoặc tác tử đầu hàng"""
    state = session_store.get(game_id)
    if not state:
        raise HTTPException(
            status_code=404,
            detail={"code": "GAME_NOT_FOUND", "message": f"Không tìm thấy ván đấu '{game_id}'"},
        )

    next_state = default_engine_adapter.resign(state, request.side)
    session_store.save(next_state)
    return next_state


@router.post("/{game_id}/draw", response_model=GameState)
def draw_game(game_id: str, request: DrawRequest) -> GameState:
    """Đề nghị hoặc chấp thuận hòa ván đấu"""
    state = session_store.get(game_id)
    if not state:
        raise HTTPException(
            status_code=404,
            detail={"code": "GAME_NOT_FOUND", "message": f"Không tìm thấy ván đấu '{game_id}'"},
        )

    next_state = default_engine_adapter.draw(state)
    session_store.save(next_state)
    return next_state
