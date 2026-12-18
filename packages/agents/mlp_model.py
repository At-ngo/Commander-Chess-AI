# packages/agents/mlp_model.py
"""Mô hình Multi-Layer Perceptron (MLP) cho Cờ Tư Lệnh (Commander Chess AI).

Cung cấp:
1. Bộ mã hóa trạng thái bàn cờ (State Feature Encoder): Chuyển GameState thành vector số thực (553 chiều).
2. Bộ mã hóa không gian hành động (Action Encoder & Masking): Ánh xạ hành động sang chỉ số nguyên (17.426 chiều) kèm mặt nạ Action Masking.
3. Các kiến trúc mạng MLP bằng PyTorch:
   - ValueMLP: Dự đoán giá trị thế cờ v in [-1, 1] (Học có giám sát & Đánh giá lá).
   - PolicyMLP: Dự đoán xác suất nước đi P(a|s) với Action Masking (Học có giám sát & REINFORCE).
   - DualMLP: Mạng đa nhiệm kết hợp cả Policy Head và Value Head qua thân chung.
"""

from __future__ import annotations

import os
from typing import Any, Sequence
import numpy as np

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
except ImportError:
    torch = None
    nn = None
    F = None

from commander_game_engine.actions import ActionType, AtomicAction, TurnCommand, TurnCommandType
from commander_game_engine.board import Board, Position, Terrain
from commander_game_engine.game_state import GameState, Piece, PieceType, Player

# Kích thước không gian đặc trưng
BOARD_POSITIONS = 132  # 12 rows x 11 cols
FEATURE_DIM = 553      # 132*4 (board) + 25 (global) = 553
ACTION_SPACE_SIZE = 132 * 132 + 2  # 17.426 (0: confirm, 1: end_turn, 2..17425: from->to)

# Bảng trọng số định danh loại quân
PIECE_TYPE_IDS: dict[PieceType, float] = {
    PieceType.COMMANDER: 1.0,
    PieceType.HEADQUARTERS: 0.9,
    PieceType.AIRCRAFT: 0.8,
    PieceType.NAVY: 0.7,
    PieceType.ARTILLERY: 0.6,
    PieceType.MISSILE: 0.5,
    PieceType.TANK: 0.4,
    PieceType.ANTI_AIRCRAFT: 0.3,
    PieceType.INFANTRY: 0.2,
    PieceType.MILITIA: 0.15,
    PieceType.ENGINEER: 0.1,
}

# Điểm vật chất chuẩn theo engine.py
PIECE_POINTS: dict[PieceType, float] = {
    PieceType.COMMANDER: 100.0,
    PieceType.HEADQUARTERS: 10.0,
    PieceType.AIRCRAFT: 40.0,
    PieceType.NAVY: 80.0,
    PieceType.ARTILLERY: 30.0,
    PieceType.MISSILE: 20.0,
    PieceType.TANK: 20.0,
    PieceType.ANTI_AIRCRAFT: 10.0,
    PieceType.INFANTRY: 10.0,
    PieceType.MILITIA: 10.0,
    PieceType.ENGINEER: 10.0,
}


def canonicalize_pos(pos: Position, perspective: Player | None = None) -> Position:
    """Chuyển tọa độ (y, x) về góc nhìn chuẩn hóa (quân ta luôn xuất phát phía y=0..4).

    Bàn cờ Cờ Tư Lệnh đối xứng dọc hoàn toàn qua trục ngang (y' = 11 - y, giữ nguyên x
    để Biển luôn ở cột x=0..1 và Ngầm sông ở x=5,7).
    """
    y, x = pos
    if perspective == Player.BLUE:
        return (11 - int(y), int(x))
    return (int(y), int(x))


def pos_to_idx(pos: Position, perspective: Player | None = None) -> int:
    """Chuyển tọa độ (y, x) sang chỉ số nguyên từ 0 đến 131."""
    y, x = canonicalize_pos(pos, perspective)
    return int(y * 11 + x)


def idx_to_pos(idx: int, perspective: Player | None = None) -> Position:
    """Chuyển chỉ số nguyên sang tọa độ (y, x)."""
    y, x = int(idx // 11), int(idx % 11)
    if perspective == Player.BLUE:
        return (11 - y, x)
    return (y, x)


def encode_board_state(state: GameState, perspective: Player | None = None) -> np.ndarray:
    """Mã hóa GameState thành vector đặc trưng 553 chiều từ góc nhìn của `perspective`.
    
    Đặc tính:
    - Bất biến góc nhìn (Perspective-invariant): Quân phe ta luôn nhận dấu dương (+), phe địch dấu âm (-),
      và bàn cờ được lật dọc cho phe Xanh (y' = 11 - y) để vị trí xuất phát/tiến công đồng nhất.
    - Bao hàm đầy đủ: Quân cờ, Quân anh hùng, Phương tiện cõng quân, Địa hình, Tiến trình ván đấu, Cân bằng vật chất.
    """
    if perspective is None:
        perspective = state.current_player

    vec = np.zeros(FEATURE_DIM, dtype=np.float32)

    # 1. Kênh quân cờ (Offset 0..131)
    # 2. Kênh anh hùng (Offset 132..263)
    # 3. Kênh cõng quân (Offset 264..395)
    # 4. Kênh địa hình (Offset 396..527)
    for piece in state.pieces.values():
        if piece.position is not None and piece.carried_by is None:
            idx = pos_to_idx(piece.position, perspective=perspective)
            sign = 1.0 if piece.owner == perspective else -1.0
            p_val = PIECE_TYPE_IDS.get(piece.piece_type, 0.1)

            vec[idx] = sign * p_val
            if piece.is_heroic:
                vec[132 + idx] = sign * 1.0
            if piece.cargo:
                vec[264 + idx] = sign * (len(piece.cargo) / 2.0)

    # 4. Địa hình tĩnh (đối xứng dọc, vẫn ánh xạ qua canonicalize_pos để nhất quán)
    board = state.board
    for y in range(12):
        for x in range(11):
            idx = pos_to_idx((y, x), perspective=perspective)
            region = board.get_region(y, x)
            if region == Terrain.LAND:
                t_val = 1.0
            elif region == Terrain.RIVER_BANK:
                t_val = 0.5
            elif region == Terrain.COAST:
                t_val = -0.5
            else:  # Terrain.SEA
                t_val = -1.0
            vec[396 + idx] = t_val

    # 5. Đặc trưng toàn cục (Offset 528..552, tổng cộng 25 chiều)
    # 5.1. Lượt chơi và tiến trình
    vec[528] = 1.0 if state.current_player == perspective else -1.0
    vec[529] = min(1.0, state.turn_number / 200.0)
    vec[530] = min(1.0, state.action_count / 600.0)

    # 5.2. Thống kê số lượng từng loại quân phe ta (11 giá trị)
    my_pieces = [p for p in state.pieces.values() if p.owner == perspective]
    opp_pieces = [p for p in state.pieces.values() if p.owner != perspective]

    my_counts = {pt: 0 for pt in PieceType}
    opp_counts = {pt: 0 for pt in PieceType}
    my_mat = 0.0
    opp_mat = 0.0

    for p in my_pieces:
        my_counts[p.piece_type] += 1
        my_mat += PIECE_POINTS.get(p.piece_type, 10.0)
    for p in opp_pieces:
        opp_counts[p.piece_type] += 1
        opp_mat += PIECE_POINTS.get(p.piece_type, 10.0)

    offset = 531
    for pt in PieceType:
        vec[offset] = my_counts[pt] / 2.0  # Chuẩn hóa về [0, 1]
        vec[offset + 11] = opp_counts[pt] / 2.0
        offset += 1

    # 5.3. Chênh lệch vật chất chuẩn hóa [-1, 1]
    total_mat = max(1.0, my_mat + opp_mat)
    vec[552] = np.clip((my_mat - opp_mat) / total_mat, -1.0, 1.0)

    return vec


def encode_action_to_index(action: Any, perspective: Player | None = None) -> int:
    """Mã hóa một hành động AtomicAction hoặc TurnCommand sang chỉ số từ 0 đến 17.425."""
    if isinstance(action, TurnCommand):
        if action.command_type == TurnCommandType.CONFIRM_DEPLOYMENT:
            return 0
        return 1

    if isinstance(action, AtomicAction):
        start_idx = pos_to_idx(action.start, perspective=perspective) if action.start is not None else 0
        end_idx = pos_to_idx(action.end, perspective=perspective) if action.end is not None else start_idx
        # Chỉ số từ 2 đến 17425
        return 2 + (start_idx * 132 + end_idx)

    return 1


def get_legal_action_mask(
    legal_actions: Sequence[Any],
    perspective: Player | None = None,
) -> np.ndarray:
    """Tạo mặt nạ nhị phân (boolean mask) kích thước 17.426.
    
    True cho hành động hợp lệ, False cho hành động không hợp lệ.
    """
    mask = np.zeros(ACTION_SPACE_SIZE, dtype=bool)
    for act in legal_actions:
        idx = encode_action_to_index(act, perspective=perspective)
        if 0 <= idx < ACTION_SPACE_SIZE:
            mask[idx] = True
    return mask


if nn is not None:
    class ValueMLP(nn.Module):
        """Mạng Multi-Layer Perceptron dự đoán giá trị thế cờ v in [-1, 1]."""

        def __init__(self, input_dim: int = FEATURE_DIM, hidden_dim: int = 256):
            super().__init__()
            self.net = nn.Sequential(
                nn.Linear(input_dim, hidden_dim),
                nn.LayerNorm(hidden_dim),
                nn.ReLU(),
                nn.Dropout(0.1),
                nn.Linear(hidden_dim, hidden_dim // 2),
                nn.LayerNorm(hidden_dim // 2),
                nn.ReLU(),
                nn.Linear(hidden_dim // 2, 1),
                nn.Tanh(),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.net(x).squeeze(-1)


    class PolicyMLP(nn.Module):
        """Mạng Multi-Layer Perceptron dự đoán phân phối xác suất nước đi P(a|s)."""

        def __init__(self, input_dim: int = FEATURE_DIM, hidden_dim: int = 256, action_dim: int = ACTION_SPACE_SIZE):
            super().__init__()
            self.net = nn.Sequential(
                nn.Linear(input_dim, hidden_dim),
                nn.LayerNorm(hidden_dim),
                nn.ReLU(),
                nn.Dropout(0.1),
                nn.Linear(hidden_dim, hidden_dim),
                nn.LayerNorm(hidden_dim),
                nn.ReLU(),
                nn.Linear(hidden_dim, action_dim),
            )

        def forward(self, x: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
            logits = self.net(x)
            if mask is not None:
                logits = logits.masked_fill(~mask, -1e9)
            return logits

        def predict_probs(self, x: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
            logits = self.forward(x, mask)
            return F.softmax(logits, dim=-1)


    class DualMLP(nn.Module):
        """Mạng MLP đa nhiệm kết hợp cả Value Head và Policy Head."""

        def __init__(self, input_dim: int = FEATURE_DIM, hidden_dim: int = 256, action_dim: int = ACTION_SPACE_SIZE):
            super().__init__()
            self.backbone = nn.Sequential(
                nn.Linear(input_dim, hidden_dim),
                nn.LayerNorm(hidden_dim),
                nn.ReLU(),
                nn.Dropout(0.1),
                nn.Linear(hidden_dim, hidden_dim),
                nn.LayerNorm(hidden_dim),
                nn.ReLU(),
            )
            # Value Head
            self.value_head = nn.Sequential(
                nn.Linear(hidden_dim, 64),
                nn.ReLU(),
                nn.Linear(64, 1),
                nn.Tanh(),
            )
            # Policy Head
            self.policy_head = nn.Linear(hidden_dim, action_dim)

        def forward(self, x: torch.Tensor, mask: torch.Tensor | None = None) -> tuple[torch.Tensor, torch.Tensor]:
            feat = self.backbone(x)
            v = self.value_head(feat).squeeze(-1)
            logits = self.policy_head(feat)
            if mask is not None:
                logits = logits.masked_fill(~mask, -1e9)
            return logits, v
else:
    class ValueMLP:  # type: ignore
        pass
    class PolicyMLP:  # type: ignore
        pass
    class DualMLP:  # type: ignore
        pass


def save_mlp_checkpoint(model: Any, filepath: str | os.PathLike[str], metadata: dict[str, Any] | None = None) -> None:
    """Lưu checkpoint trọng số mô hình cùng siêu dữ liệu."""
    if torch is None:
        raise RuntimeError("PyTorch is required to save checkpoints")
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    payload = {
        "state_dict": model.state_dict(),
        "model_class": model.__class__.__name__,
        "metadata": metadata or {},
    }
    torch.save(payload, filepath)


def load_mlp_checkpoint(
    filepath: str | os.PathLike[str],
    model_type: str = "ValueMLP",
    device: str = "cpu",
    input_dim: int = FEATURE_DIM,
) -> Any:
    """Tải mô hình MLP từ checkpoint."""
    if torch is None:
        raise RuntimeError("PyTorch is required to load checkpoints")
    payload = torch.load(filepath, map_location=device, weights_only=False)
    cls_name = payload.get("model_class", model_type)
    meta = payload.get("metadata") or {}
    hidden_dim = int(meta.get("hidden_dim", 256))

    if cls_name == "ValueMLP":
        model = ValueMLP(input_dim=input_dim, hidden_dim=hidden_dim)
    elif cls_name == "PolicyMLP":
        model = PolicyMLP(input_dim=input_dim, hidden_dim=hidden_dim)
    elif cls_name == "DualMLP":
        model = DualMLP(input_dim=input_dim, hidden_dim=hidden_dim)
    else:
        raise ValueError(f"Unknown model class: {cls_name}")

    model.load_state_dict(payload["state_dict"])
    model.to(device)
    model.eval()
    return model
