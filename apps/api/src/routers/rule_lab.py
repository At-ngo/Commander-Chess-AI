"""Isolated, server-owned sessions for trying Commander Chess rules."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..models.enums import Side

router = APIRouter(prefix="/rule-lab", tags=["rule-lab"])


def engine_service():
    try:
        from ..services import rule_lab
    except ImportError as exc:
        raise HTTPException(503, detail={"code": "RULE_ENGINE_UNAVAILABLE"}) from exc
    return rule_lab


class OpenSession(BaseModel):
    scenario_id: str | None = Field(default=None, max_length=80)
    side: Side = Side.RED


class TryAction(BaseModel):
    action_id: str = Field(min_length=1, max_length=80)
    state_version: int = Field(ge=1)


class ResetSession(BaseModel):
    state_version: int = Field(ge=1)


@router.get("/scenarios")
def list_scenarios():
    return engine_service().catalogue()


@router.post("/sessions", status_code=201)
def open_session(request: OpenSession):
    return engine_service().open_session(request.scenario_id, request.side)


@router.post("/sessions/{session_id}/actions")
def try_action(session_id: str, request: TryAction):
    return engine_service().try_action(session_id, request.state_version, request.action_id)


@router.post("/sessions/{session_id}/reset")
def reset_session(session_id: str, request: ResetSession):
    return engine_service().reset_session(session_id, request.state_version)
