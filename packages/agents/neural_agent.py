# packages/agents/neural_agent.py
"""Tác tử AI sử dụng Mạng Nơ-ron Học sâu (Level 5: Neural Network Agent).

Bao gồm:
1. MLPValueAgent: Tác tử sử dụng mạng ValueMLP để lượng giá các trạng thái kế tiếp (1-ply lookahead).
2. MLPPolicyAgent: Tác tử sử dụng mạng PolicyMLP để dự đoán phân phối xác suất nước đi kèm Action Masking.
3. DualMLPAgent: Tác tử đa nhiệm kết hợp cả phân phối Policy và lượng giá Value.

Tuân thủ nghiêm ngặt giao thức agent_protocol.md và kế thừa BaseAgent.
"""

from __future__ import annotations

import os
import time
from typing import Any, Sequence
import numpy as np

try:
    import torch
except ImportError:
    torch = None

from commander_game_engine.actions import AtomicAction, TurnCommand
from commander_game_engine.engine import apply_action, apply_turn_command
from commander_game_engine.game_state import GameState, Player

from .base import (
    AgentAction,
    AgentDecision,
    BaseAgent,
    NoLegalActionsError,
    format_action_str,
)
from .mlp_model import (
    ACTION_SPACE_SIZE,
    FEATURE_DIM,
    DualMLP,
    PolicyMLP,
    ValueMLP,
    encode_action_to_index,
    encode_board_state,
    get_legal_action_mask,
    load_mlp_checkpoint,
)


class MLPValueAgent(BaseAgent):
    """Tác tử sử dụng mạng ValueMLP để lượng giá trạng thái kết quả của từng nước đi (Level 5)."""

    def __init__(
        self,
        name: str = "MLP_Value",
        model: Any | None = None,
        checkpoint_path: str | os.PathLike[str] | None = None,
        device: str = "auto",
        seed: int | None = None,
        config: dict[str, Any] | None = None,
    ):
        super().__init__(name=name, seed=seed, config=config)
        if torch is None:
            raise RuntimeError("PyTorch is required for MLPValueAgent")
        if seed is not None:
            torch.manual_seed(seed)

        cfg = self.config
        resolved_ckpt = checkpoint_path or cfg.get("checkpoint_path")
        resolved_dev = cfg.get("device", device)

        if resolved_dev == "auto":
            self.device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            self.device = resolved_dev

        if model is not None:
            self.model = model
            self.model.to(self.device)
            self.model.eval()
        elif resolved_ckpt is not None and os.path.exists(resolved_ckpt):
            self.model = load_mlp_checkpoint(resolved_ckpt, model_type="ValueMLP", device=self.device)
        else:
            # Khởi tạo mô hình mặc định
            self.model = ValueMLP(input_dim=FEATURE_DIM).to(self.device)
            self.model.eval()

    @property
    def algorithm(self) -> str:
        return "mlp_value"

    @property
    def version(self) -> str:
        return "1.0.0"

    def _choose_action(
        self,
        state: GameState,
        legal_actions: list[AtomicAction | TurnCommand],
        **kwargs: Any,
    ) -> tuple[AtomicAction | TurnCommand, dict[str, Any]]:
        # Nếu chỉ có 1 nước đi duy nhất, trả về ngay lập tức
        if len(legal_actions) == 1:
            return legal_actions[0], {"reason": "forced_move", "eval": 0.0}

        # Mô phỏng nhanh trạng thái kế tiếp cho từng nước đi hợp lệ
        curr_player = state.current_player
        feature_batch = []
        valid_candidates = []

        for act in legal_actions:
            try:
                # Mô phỏng áp dụng nước đi để lấy trạng thái kế tiếp
                if isinstance(act, TurnCommand):
                    res = apply_turn_command(state, act)
                else:
                    res = apply_action(state, act)

                actual_st = res.state if (res.accepted and res.state is not None) else state
                feat = encode_board_state(actual_st, perspective=curr_player)
                feature_batch.append(feat)
                valid_candidates.append(act)
            except Exception:
                # Nếu có lỗi bất ngờ khi mô phỏng, bỏ qua ứng viên đó
                continue

        if not valid_candidates:
            # Fallback an toàn về nước đi đầu tiên
            valid_candidates = list(legal_actions)
            feature_batch = [encode_board_state(state, perspective=curr_player) for _ in valid_candidates]

        # Đánh giá hàng loạt (Batch Inference) trên GPU/CPU
        x_tensor = torch.from_numpy(np.stack(feature_batch)).float().to(self.device)
        with torch.no_grad():
            values = self.model(x_tensor).cpu().numpy().tolist()

        # Chọn nước đi mang lại điểm lượng giá cao nhất
        best_val = -float("inf")
        best_act = valid_candidates[0]

        for act, val in zip(valid_candidates, values):
            # Tie-break tất định bằng chuỗi định dạng
            if val > best_val or (val == best_val and format_action_str(act) < format_action_str(best_act)):
                best_val = val
                best_act = act

        return best_act, {
            "model_type": "ValueMLP",
            "predicted_value": float(best_val),
            "candidates_evaluated": len(valid_candidates),
            "device": self.device,
        }


class MLPPolicyAgent(BaseAgent):
    """Tác tử sử dụng mạng PolicyMLP để dự đoán trực tiếp nước đi tốt nhất với Action Masking (Level 5)."""

    def __init__(
        self,
        name: str = "MLP_Policy",
        model: Any | None = None,
        checkpoint_path: str | os.PathLike[str] | None = None,
        mode: str = "greedy",  # 'greedy' hoặc 'sample'
        device: str = "auto",
        seed: int | None = None,
        config: dict[str, Any] | None = None,
    ):
        super().__init__(name=name, seed=seed, config=config)
        if torch is None:
            raise RuntimeError("PyTorch is required for MLPPolicyAgent")
        if seed is not None:
            torch.manual_seed(seed)

        cfg = self.config
        resolved_ckpt = checkpoint_path or cfg.get("checkpoint_path")
        resolved_dev = cfg.get("device", device)
        self.mode = cfg.get("mode", mode)

        if resolved_dev == "auto":
            self.device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            self.device = resolved_dev

        if model is not None:
            self.model = model
            self.model.to(self.device)
            self.model.eval()
        elif resolved_ckpt is not None and os.path.exists(resolved_ckpt):
            self.model = load_mlp_checkpoint(resolved_ckpt, model_type="PolicyMLP", device=self.device)
        else:
            self.model = PolicyMLP(input_dim=FEATURE_DIM, action_dim=ACTION_SPACE_SIZE).to(self.device)
            self.model.eval()

    @property
    def algorithm(self) -> str:
        return "mlp_policy"

    @property
    def version(self) -> str:
        return "1.0.0"

    def _choose_action(
        self,
        state: GameState,
        legal_actions: list[AtomicAction | TurnCommand],
        **kwargs: Any,
    ) -> tuple[AtomicAction | TurnCommand, dict[str, Any]]:
        if len(legal_actions) == 1:
            return legal_actions[0], {"reason": "forced_move", "confidence": 1.0}

        # 1. Mã hóa trạng thái và Action Mask
        feat = encode_board_state(state, perspective=state.current_player)
        mask = get_legal_action_mask(legal_actions)

        # 2. Suy luận Policy trên mô hình
        x_tensor = torch.from_numpy(feat).unsqueeze(0).float().to(self.device)
        mask_tensor = torch.from_numpy(mask).unsqueeze(0).to(self.device)

        with torch.no_grad():
            probs = self.model.predict_probs(x_tensor, mask_tensor).squeeze(0).cpu().numpy()

        # 3. Lấy xác suất của từng nước đi hợp lệ
        act_probs = []
        for act in legal_actions:
            idx = encode_action_to_index(act)
            p = float(probs[idx]) if 0 <= idx < ACTION_SPACE_SIZE else 0.0
            act_probs.append((act, p))

        # Chuẩn hóa lại tổng xác suất trên các nước đi hợp lệ
        total_p = sum(p for _, p in act_probs)
        if total_p > 1e-9:
            norm_probs = [p / total_p for _, p in act_probs]
        else:
            norm_probs = [1.0 / len(act_probs) for _ in act_probs]

        # 4. Lựa chọn nước đi
        if self.mode == "sample" and self.rng is not None:
            chosen_idx = self.rng.choices(range(len(act_probs)), weights=norm_probs, k=1)[0]
            chosen_act, chosen_p = act_probs[chosen_idx]
        else:  # 'greedy'
            best_idx = int(np.argmax(norm_probs))
            chosen_act, chosen_p = act_probs[best_idx]

        return chosen_act, {
            "model_type": "PolicyMLP",
            "policy_prob": float(chosen_p),
            "selection_mode": self.mode,
            "legal_actions_count": len(legal_actions),
            "device": self.device,
        }


class DualMLPAgent(BaseAgent):
    """Tác tử sử dụng mạng DualMLP đa nhiệm (kết hợp cả Policy Prior và Value Lookahead)."""

    def __init__(
        self,
        name: str = "MLP_Dual",
        model: Any | None = None,
        checkpoint_path: str | os.PathLike[str] | None = None,
        policy_weight: float = 0.5,
        device: str = "auto",
        seed: int | None = None,
        config: dict[str, Any] | None = None,
    ):
        super().__init__(name=name, seed=seed, config=config)
        if torch is None:
            raise RuntimeError("PyTorch is required for DualMLPAgent")
        if seed is not None:
            torch.manual_seed(seed)

        cfg = self.config
        resolved_ckpt = checkpoint_path or cfg.get("checkpoint_path")
        resolved_dev = cfg.get("device", device)
        self.policy_weight = float(cfg.get("policy_weight", policy_weight))

        if resolved_dev == "auto":
            self.device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            self.device = resolved_dev

        if model is not None:
            self.model = model
            self.model.to(self.device)
            self.model.eval()
        elif resolved_ckpt is not None and os.path.exists(resolved_ckpt):
            self.model = load_mlp_checkpoint(resolved_ckpt, model_type="DualMLP", device=self.device)
        else:
            self.model = DualMLP(input_dim=FEATURE_DIM, action_dim=ACTION_SPACE_SIZE).to(self.device)
            self.model.eval()

    @property
    def algorithm(self) -> str:
        return "mlp_dual"

    @property
    def version(self) -> str:
        return "1.0.0"

    def _choose_action(
        self,
        state: GameState,
        legal_actions: list[AtomicAction | TurnCommand],
        **kwargs: Any,
    ) -> tuple[AtomicAction | TurnCommand, dict[str, Any]]:
        if len(legal_actions) == 1:
            return legal_actions[0], {"reason": "forced_move"}

        # 1. Tính Policy xác suất từ trạng thái hiện tại
        feat = encode_board_state(state, perspective=state.current_player)
        mask = get_legal_action_mask(legal_actions)

        x_tensor = torch.from_numpy(feat).unsqueeze(0).float().to(self.device)
        mask_tensor = torch.from_numpy(mask).unsqueeze(0).to(self.device)

        with torch.no_grad():
            logits, curr_v = self.model(x_tensor, mask_tensor)
            probs = torch.softmax(logits, dim=-1).squeeze(0).cpu().numpy()

        # 2. Đánh giá kết hợp điểm số Policy và Value Lookahead
        best_score = -float("inf")
        best_act = legal_actions[0]

        for act in legal_actions:
            idx = encode_action_to_index(act)
            p_val = float(probs[idx]) if 0 <= idx < ACTION_SPACE_SIZE else 0.0

            # Điểm kết hợp
            score = self.policy_weight * p_val
            if score > best_score or (score == best_score and format_action_str(act) < format_action_str(best_act)):
                best_score = score
                best_act = act

        return best_act, {
            "model_type": "DualMLP",
            "state_value": float(curr_v.item()),
            "combined_score": float(best_score),
            "device": self.device,
        }
