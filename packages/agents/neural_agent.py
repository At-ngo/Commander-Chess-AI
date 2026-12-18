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
from commander_game_engine.engine import preview_action
from commander_game_engine.game_state import GameState, GameStatus, Player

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

        if isinstance(self.model, PolicyMLP):
            raise ValueError(
                "MLPValueAgent yêu cầu ValueMLP hoặc DualMLP, nhưng nhận được checkpoint PolicyMLP. "
                "Hãy dùng MLPPolicyAgent (hoặc agent_key='neural_policy')."
            )

    @property
    def algorithm(self) -> str:
        return "mlp_value"

    @property
    def version(self) -> str:
        return "1.1.0"

    @staticmethod
    def _terminal_score(state: GameState, perspective: Player) -> float | None:
        if state.game_status == GameStatus.ONGOING:
            return None
        if state.game_status == GameStatus.RED_WIN:
            return 10.0 if perspective == Player.RED else -10.0
        if state.game_status == GameStatus.BLUE_WIN:
            return 10.0 if perspective == Player.BLUE else -10.0
        return 0.0

    def _choose_action(
        self,
        state: GameState,
        legal_actions: list[AtomicAction | TurnCommand],
        **kwargs: Any,
    ) -> tuple[AtomicAction | TurnCommand, dict[str, Any]]:
        # Nếu chỉ có 1 nước đi duy nhất, trả về ngay lập tức
        if len(legal_actions) == 1:
            return legal_actions[0], {"reason": "forced_move", "eval": 0.0}

        curr_player = state.current_player
        feature_batch: list[np.ndarray] = []
        valid_candidates: list[AtomicAction | TurnCommand] = []
        eval_indices: list[int] = []
        eval_signs: list[float] = []
        values: list[float] = []

        for act in legal_actions:
            try:
                res = preview_action(state, act)
                if not res.accepted or res.state is None:
                    continue
                actual_st = res.state
                term_val = self._terminal_score(actual_st, curr_player)
                if term_val is not None:
                    values.append(term_val)
                else:
                    # Đánh giá theo góc nhìn bên sắp đi ở actual_st để khớp phân phối huấn luyện (Negamax)
                    next_p = actual_st.current_player
                    eval_indices.append(len(valid_candidates))
                    eval_signs.append(1.0 if next_p == curr_player else -1.0)
                    feature_batch.append(encode_board_state(actual_st, perspective=next_p))
                    values.append(0.0)
                valid_candidates.append(act)
            except Exception:
                continue

        if not valid_candidates:
            valid_candidates = list(legal_actions)
            feature_batch = [encode_board_state(state, perspective=curr_player) for _ in valid_candidates]
            eval_indices = list(range(len(valid_candidates)))
            eval_signs = [1.0] * len(valid_candidates)
            values = [0.0] * len(valid_candidates)

        if feature_batch:
            x_tensor = torch.from_numpy(np.stack(feature_batch)).float().to(self.device)
            with torch.no_grad():
                out = self.model(x_tensor)
                if isinstance(out, tuple):
                    out = out[1]
                pred_vals = out.detach().cpu().numpy().reshape(-1).tolist()
            for idx, sign, v in zip(eval_indices, eval_signs, pred_vals):
                values[idx] = sign * float(v)

        best_val = -float("inf")
        best_act = valid_candidates[0]

        for act, val in zip(valid_candidates, values):
            if val > best_val or (val == best_val and format_action_str(act) < format_action_str(best_act)):
                best_val = val
                best_act = act

        return best_act, {
            "model_type": self.model.__class__.__name__,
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

        if isinstance(self.model, ValueMLP):
            raise ValueError(
                "MLPPolicyAgent yêu cầu PolicyMLP hoặc DualMLP, nhưng nhận được checkpoint ValueMLP."
            )

    @property
    def algorithm(self) -> str:
        return "mlp_policy"

    @property
    def version(self) -> str:
        return "1.1.0"

    def _choose_action(
        self,
        state: GameState,
        legal_actions: list[AtomicAction | TurnCommand],
        **kwargs: Any,
    ) -> tuple[AtomicAction | TurnCommand, dict[str, Any]]:
        if len(legal_actions) == 1:
            return legal_actions[0], {"reason": "forced_move", "confidence": 1.0}

        curr_player = state.current_player
        # 1. Mã hóa trạng thái và Action Mask theo góc nhìn chuẩn hóa
        feat = encode_board_state(state, perspective=curr_player)
        mask = get_legal_action_mask(legal_actions, perspective=curr_player)

        # 2. Suy luận Policy trên mô hình
        x_tensor = torch.from_numpy(feat).unsqueeze(0).float().to(self.device)
        mask_tensor = torch.from_numpy(mask).unsqueeze(0).to(self.device)

        with torch.no_grad():
            if hasattr(self.model, "predict_probs"):
                probs = self.model.predict_probs(x_tensor, mask_tensor).squeeze(0).cpu().numpy()
            else:
                out = self.model(x_tensor, mask_tensor)
                logits = out[0] if isinstance(out, tuple) else out
                probs = torch.softmax(logits, dim=-1).squeeze(0).cpu().numpy()

        # 3. Lấy xác suất của từng nước đi hợp lệ
        act_probs = []
        for act in legal_actions:
            idx = encode_action_to_index(act, perspective=curr_player)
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
        else:  # 'greedy' với tie-break tất định
            chosen_act, chosen_p = max(
                zip((a for a, _ in act_probs), norm_probs),
                key=lambda item: (item[1], -len(format_action_str(item[0]))),
            )

        return chosen_act, {
            "model_type": self.model.__class__.__name__,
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

        curr_player = state.current_player
        # 1. Tính Policy xác suất từ trạng thái hiện tại
        feat = encode_board_state(state, perspective=curr_player)
        mask = get_legal_action_mask(legal_actions, perspective=curr_player)

        x_tensor = torch.from_numpy(feat).unsqueeze(0).float().to(self.device)
        mask_tensor = torch.from_numpy(mask).unsqueeze(0).to(self.device)

        with torch.no_grad():
            logits, curr_v = self.model(x_tensor, mask_tensor)
            probs = torch.softmax(logits, dim=-1).squeeze(0).cpu().numpy()

        # 2. Đánh giá 1-ply Value Lookahead kết hợp Policy Prior
        next_feats: list[np.ndarray] = []
        valid_candidates: list[AtomicAction | TurnCommand] = []
        eval_indices: list[int] = []
        eval_signs: list[float] = []
        next_vals: list[float] = []

        for act in legal_actions:
            try:
                res = preview_action(state, act)
                if not res.accepted or res.state is None:
                    continue
                term_val = MLPValueAgent._terminal_score(res.state, curr_player)
                if term_val is not None:
                    next_vals.append(term_val)
                else:
                    next_p = res.state.current_player
                    eval_indices.append(len(valid_candidates))
                    eval_signs.append(1.0 if next_p == curr_player else -1.0)
                    next_feats.append(encode_board_state(res.state, perspective=next_p))
                    next_vals.append(0.0)
                valid_candidates.append(act)
            except Exception:
                continue

        if not valid_candidates:
            valid_candidates = list(legal_actions)
            next_vals = [0.0] * len(valid_candidates)
        elif next_feats:
            nx_tensor = torch.from_numpy(np.stack(next_feats)).float().to(self.device)
            with torch.no_grad():
                _, v_batch = self.model(nx_tensor, None)
                pred_vals = v_batch.detach().cpu().numpy().reshape(-1).tolist()
            for idx, sign, v in zip(eval_indices, eval_signs, pred_vals):
                next_vals[idx] = sign * float(v)

        best_score = -float("inf")
        best_act = valid_candidates[0]

        for act, v_next in zip(valid_candidates, next_vals):
            idx = encode_action_to_index(act, perspective=curr_player)
            p_val = float(probs[idx]) if 0 <= idx < ACTION_SPACE_SIZE else 0.0
            # Chuyển v_next từ [-1, 1] về [0, 1] để cân bằng với p_val; trạng thái thắng/thua giữ ưu tiên tuyệt đối
            if abs(v_next) > 2.0:
                score = v_next
            else:
                v_unit = 0.5 * (v_next + 1.0)
                score = self.policy_weight * p_val + (1.0 - self.policy_weight) * v_unit
            if score > best_score or (score == best_score and format_action_str(act) < format_action_str(best_act)):
                best_score = score
                best_act = act

        return best_act, {
            "model_type": "DualMLP",
            "state_value": float(curr_v.item()),
            "combined_score": float(best_score),
            "device": self.device,
        }
