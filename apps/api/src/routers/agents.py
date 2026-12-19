"""
Commander Chess AI — Agent Catalog Routes
Aligned with docs/API_CONTRACT.md Section 3.2
"""

from typing import Dict
from fastapi import APIRouter, HTTPException

from ..models.agent import AgentDTO, AgentListResponse, AgentDetailResponse
from ..models.enums import Side
from ..services.alpha_beta import DEPTH6_AGENT_ID, DEPTH6_MAX_NODES, depth6_available
from ..services.texel import TEXEL_WEIGHT_ID

router = APIRouter(prefix="/agents", tags=["Agents"])

TEXEL_SCHEMA = {"weight_config_id": {"type": "string", "default": TEXEL_WEIGHT_ID}}

REGISTERED_AGENTS: Dict[str, AgentDTO] = {
    "RULE_BASED_AGENT": AgentDTO(
        agent_id="RULE_BASED_AGENT",
        name="RULE-BASE AGENT",
        algorithm="RULE_BASED",
        version="1.0.0",
        description="Hệ luật chuyên gia Ruleset A: Ưu tiên bắt Tư lệnh, giải chiếu, ăn quân giá trị cao có lợi và bảo toàn lực lượng.",
        status="READY",
        supported_sides=[Side.RED, Side.BLUE],
        config_schema={"ruleset": {"type": "string", "default": "Ruleset_A"}},
    ),
    "HEURISTIC_AGENT": AgentDTO(
        agent_id="HEURISTIC_AGENT",
        name="HEURISTIC_AGENT",
        algorithm="HEURISTIC_CCHEF",
        version="2.0.0",
        description="CCHEF H6 dùng trọng số Texel cho 7 đặc trưng và xét các hành động phối hợp.",
        status="READY",
        supported_sides=[Side.RED, Side.BLUE],
        config_schema={**TEXEL_SCHEMA, "variant": {"type": "string", "default": "H6"}},
    ),
    "RANDOM_AGENT": AgentDTO(
        agent_id="RANDOM_AGENT",
        name="RANDOM AGENT",
        algorithm="RANDOM",
        version="1.0.0",
        description="Lựa chọn ngẫu nhiên đồng đều trong tập hợp các nước đi hợp lệ.",
        status="READY",
        supported_sides=[Side.RED, Side.BLUE],
        config_schema={"seed": {"type": "integer", "default": 2026}},
    ),
    "MINIMAX_AGENT": AgentDTO(
        agent_id="MINIMAX_AGENT",
        name="MINIMAX AGENT",
        algorithm="MINIMAX",
        version="1.0.0",
        description="Minimax độ sâu 2 xét tối đa 20 ứng viên và đánh giá nút lá bằng CCHEF H6 Texel.",
        status="READY",
        supported_sides=[Side.RED, Side.BLUE],
        config_schema={**TEXEL_SCHEMA, "depth": {"type": "integer", "default": 2}},
    ),
    "ALPHA_BETA_AGENT": AgentDTO(
        agent_id="ALPHA_BETA_AGENT",
        name="ALPHA-BETA AGENT (depth=2)",
        algorithm="ALPHA_BETA",
        version="1.0.0",
        description="Alpha-Beta độ sâu 2 sắp xếp nước đi và đánh giá nút lá bằng CCHEF H6 Texel.",
        status="READY",
        supported_sides=[Side.RED, Side.BLUE],
        config_schema={
            **TEXEL_SCHEMA,
            "depth": {"type": "integer", "default": 2},
            "max_nodes": {"type": "integer", "default": 5000},
            "move_ordering": {"type": "boolean", "default": True},
        },
    ),
    "ALPHA_BETA_D3_AGENT": AgentDTO(
        agent_id="ALPHA_BETA_D3_AGENT",
        name="ALPHA-BETA AGENT (depth=3)",
        algorithm="ALPHA_BETA",
        version="1.0.0",
        description="Alpha-Beta độ sâu 3 sắp xếp nước đi và đánh giá nút lá bằng CCHEF H6 Texel.",
        status="READY",
        supported_sides=[Side.RED, Side.BLUE],
        config_schema={
            **TEXEL_SCHEMA,
            "depth": {"type": "integer", "default": 3},
            "max_nodes": {"type": "integer", "default": 10000},
            "move_ordering": {"type": "boolean", "default": True},
        },
    ),
    # Backwards-compatible aliases for legacy API clients and existing unit tests
    "random_agent": AgentDTO(
        agent_id="random_agent",
        name="Random Tactical Agent",
        algorithm="RANDOM",
        version="1.0.0",
        description="Lựa chọn ngẫu nhiên đồng đều trong tập hợp các nước đi hợp lệ.",
        status="READY",
        supported_sides=[Side.RED, Side.BLUE],
        config_schema={"seed": {"type": "integer", "default": 42}},
    ),
}

if depth6_available():
    REGISTERED_AGENTS[DEPTH6_AGENT_ID] = AgentDTO(
        agent_id=DEPTH6_AGENT_ID,
        name="ALPHA-BETA AGENT (depth=6)",
        algorithm="ALPHA_BETA",
        version="1.0.0",
        description="Alpha-Beta H6 Texel tìm sâu dần đến 6, dùng PVS, LMR và giới hạn 200.000 nút.",
        config_schema={
            **TEXEL_SCHEMA,
            "depth": {"type": "integer", "default": 6},
            "max_nodes": {"type": "integer", "default": DEPTH6_MAX_NODES},
            "move_ordering": {"type": "boolean", "default": True},
        },
    )

REGISTERED_AGENTS["heuristic_agent"] = REGISTERED_AGENTS["HEURISTIC_AGENT"].model_copy(
    update={"agent_id": "heuristic_agent"}
)
REGISTERED_AGENTS["minimax_agent"] = REGISTERED_AGENTS["MINIMAX_AGENT"].model_copy(
    update={
        "agent_id": "minimax_agent",
        "config_schema": {**TEXEL_SCHEMA, "max_depth": {"type": "integer", "default": 2}},
    }
)
REGISTERED_AGENTS["alphabeta_agent"] = REGISTERED_AGENTS["ALPHA_BETA_AGENT"].model_copy(
    update={"agent_id": "alphabeta_agent", "name": "Alpha-Beta Pruning Agent"}
)


@router.get("", response_model=AgentListResponse)
def list_agents() -> AgentListResponse:
    """Liệt kê danh sách tất cả các tác tử AI được đăng ký trong hệ thống"""
    return AgentListResponse(agents=list(REGISTERED_AGENTS.values()))


@router.get("/{agent_id}", response_model=AgentDetailResponse)
def get_agent(agent_id: str) -> AgentDetailResponse:
    """Truy vấn thông tin chi tiết của một tác tử AI cụ thể"""
    agent = REGISTERED_AGENTS.get(agent_id)
    if not agent:
        # Case-insensitive lookup
        for k, v in REGISTERED_AGENTS.items():
            if k.lower() == agent_id.lower() or v.name.lower() == agent_id.lower():
                agent = v
                break
    if not agent:
        raise HTTPException(
            status_code=404,
            detail={"code": "AGENT_NOT_FOUND", "message": f"Không tìm thấy tác tử với mã '{agent_id}'"},
        )
    return AgentDetailResponse(agent=agent)
