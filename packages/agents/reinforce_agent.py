# packages/agents/reinforce_agent.py
"""Tác tử Học tăng cường sử dụng Policy Gradient (REINFORCE) cho Cờ Tư Lệnh (Level 6).

Bao gồm:
- ReinforceAgent: Tác tử học tăng cường dựa trên thuật toán REINFORCE (Monte Carlo Policy Gradient)
  kết hợp hàm giá trị Baseline để giảm phương sai gradient.
- Ghi nhận đầy đủ thông số học tập: Policy Loss, Episode Return, Episode Length, Win Rate.
- Hỗ trợ cả hai chế độ:
  1. Training mode: Lấy mẫu nước đi ngẫu nhiên theo phân phối xác suất và lưu vết quỹ đạo (trajectory).
  2. Evaluation mode: Đi nước đi tối ưu (greedy) trong giải đấu đối kháng.
"""

from __future__ import annotations

import os
import time
from typing import Any, Sequence
import numpy as np

try:
    import torch
    import torch.nn as nn
    import torch.optim as optim
except ImportError:
    torch = None
    nn = None
    optim = None

from commander_game_engine.actions import AtomicAction, TurnCommand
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
    save_mlp_checkpoint,
)


class ReinforceAgent(BaseAgent):
    """Tác tử Học tăng cường Policy Gradient (REINFORCE) cho Cờ Tư Lệnh."""

    def __init__(
        self,
        name: str = "Reinforce_Agent",
        policy_net: Any | None = None,
        baseline_net: Any | None = None,
        checkpoint_path: str | os.PathLike[str] | None = None,
        is_training: bool = False,
        learning_rate: float = 1e-4,
        gamma: float = 0.99,
        temperature: float = 1.0,
        device: str = "auto",
        seed: int | None = None,
        config: dict[str, Any] | None = None,
    ):
        super().__init__(name=name, seed=seed, config=config)
        if torch is None:
            raise RuntimeError("PyTorch is required for ReinforceAgent")
        if seed is not None:
            torch.manual_seed(seed)

        cfg = self.config
        resolved_ckpt = checkpoint_path or cfg.get("checkpoint_path")
        resolved_dev = cfg.get("device", device)
        self.is_training = cfg.get("is_training", is_training)
        self.gamma = float(cfg.get("gamma", gamma))
        self.temperature = float(cfg.get("temperature", temperature))
        resolved_lr = float(cfg.get("learning_rate", learning_rate))

        if resolved_dev == "auto":
            self.device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            self.device = resolved_dev

        # 1. Khởi tạo Policy Network
        if policy_net is not None:
            self.policy_net = policy_net
        elif resolved_ckpt is not None and os.path.exists(resolved_ckpt):
            self.policy_net = load_mlp_checkpoint(resolved_ckpt, model_type="PolicyMLP", device=self.device)
        else:
            self.policy_net = PolicyMLP(input_dim=FEATURE_DIM, action_dim=ACTION_SPACE_SIZE)

        self.policy_net.to(self.device)

        # 2. Khởi tạo Baseline Value Network (nếu có để giảm phương sai)
        if baseline_net is not None:
            self.baseline_net = baseline_net.to(self.device)
        else:
            self.baseline_net = ValueMLP(input_dim=FEATURE_DIM).to(self.device)

        # 3. Optimizer
        self.optimizer = optim.Adam(self.policy_net.parameters(), lr=resolved_lr)
        self.baseline_optimizer = optim.Adam(self.baseline_net.parameters(), lr=resolved_lr * 2)

        # 4. Bộ đệm lưu trữ quỹ đạo ván đấu (Episode Trajectory)
        self.current_trajectory: list[dict[str, Any]] = []

    @property
    def algorithm(self) -> str:
        return "reinforce"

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
            act = legal_actions[0]
            if self.is_training:
                feat = encode_board_state(state, perspective=state.current_player)
                mask = get_legal_action_mask(legal_actions)
                self.current_trajectory.append({
                    "state": feat,
                    "action_idx": encode_action_to_index(act),
                    "mask": mask,
                    "log_prob": 0.0,
                    "player": state.current_player,
                })
            return act, {"reason": "forced_move"}

        # 1. Mã hóa trạng thái và Action Mask
        feat = encode_board_state(state, perspective=state.current_player)
        mask = get_legal_action_mask(legal_actions)

        x_tensor = torch.from_numpy(feat).unsqueeze(0).float().to(self.device)
        mask_tensor = torch.from_numpy(mask).unsqueeze(0).to(self.device)

        if self.is_training:
            self.policy_net.train()
            logits = self.policy_net(x_tensor, mask_tensor)
            scaled_logits = logits / max(0.1, self.temperature)
            probs = torch.softmax(scaled_logits, dim=-1)
            dist = torch.distributions.Categorical(probs)
            sampled_idx = dist.sample()
            log_prob = dist.log_prob(sampled_idx)

            chosen_idx = int(sampled_idx.item())

            # Tìm hành động tương ứng với chosen_idx
            matched_act = None
            for act in legal_actions:
                if encode_action_to_index(act) == chosen_idx:
                    matched_act = act
                    break
            if matched_act is None:
                matched_act = legal_actions[0]
                chosen_idx = encode_action_to_index(matched_act)

            # Lưu vào trajectory
            self.current_trajectory.append({
                "state": feat,
                "action_idx": chosen_idx,
                "mask": mask,
                "log_prob": log_prob,
                "player": state.current_player,
            })
            chosen_act = matched_act
            metadata = {"is_training": True, "sampled_action_idx": chosen_idx}
        else:
            self.policy_net.eval()
            with torch.no_grad():
                probs = self.policy_net.predict_probs(x_tensor, mask_tensor).squeeze(0).cpu().numpy()

            act_scores = []
            for act in legal_actions:
                idx = encode_action_to_index(act)
                p = float(probs[idx]) if 0 <= idx < ACTION_SPACE_SIZE else 0.0
                act_scores.append((act, p))

            best_act = max(act_scores, key=lambda pair: (pair[1], -len(format_action_str(pair[0]))))[0]
            chosen_act = best_act
            metadata = {"is_training": False, "mode": "greedy"}

        return chosen_act, metadata

    def finish_episode(self, terminal_reward: float, my_player: Player) -> dict[str, float]:
        """Hoàn tất một ván đấu, cập nhật Policy Gradient và trả về các chỉ số học tập."""
        if not self.is_training or not self.current_trajectory:
            self.current_trajectory.clear()
            return {"loss": 0.0, "return": float(terminal_reward), "length": 0}

        trajectory = [step for step in self.current_trajectory if step["player"] == my_player]
        self.current_trajectory.clear()

        if not trajectory:
            return {"loss": 0.0, "return": float(terminal_reward), "length": 0}

        # 1. Tính toán Discounted Returns G_t
        T = len(trajectory)
        returns = np.zeros(T, dtype=np.float32)
        running_return = float(terminal_reward)

        for t in reversed(range(T)):
            returns[t] = running_return
            running_return *= self.gamma

        # 2. Tính toán Baseline values
        states_tensor = torch.from_numpy(np.stack([s["state"] for s in trajectory])).float().to(self.device)
        returns_tensor = torch.from_numpy(returns).float().to(self.device)

        self.baseline_net.train()
        pred_values = self.baseline_net(states_tensor)
        baseline_loss = nn.MSELoss()(pred_values, returns_tensor)

        self.baseline_optimizer.zero_grad()
        baseline_loss.backward()
        self.baseline_optimizer.step()

        # 3. Tính toán Advantages = G_t - b(s_t)
        with torch.no_grad():
            advantages = returns_tensor - pred_values
            if len(advantages) > 1 and advantages.std() > 1e-6:
                advantages = (advantages - advantages.mean()) / (advantages.std() + 1e-8)

        # 4. Tính toán Policy Gradient Loss: -sum(log_prob * advantage)
        policy_losses = []
        for step, adv in zip(trajectory, advantages):
            lp = step["log_prob"]
            if isinstance(lp, torch.Tensor):
                policy_losses.append(-lp * adv)

        if policy_losses:
            total_loss = torch.stack(policy_losses).mean()
            self.optimizer.zero_grad()
            total_loss.backward()
            torch.nn.utils.clip_grad_norm_(self.policy_net.parameters(), max_norm=1.0)
            self.optimizer.step()
            loss_val = float(total_loss.item())
        else:
            loss_val = 0.0

        return {
            "loss": loss_val,
            "return": float(returns[0]),
            "length": T,
            "baseline_loss": float(baseline_loss.item()),
        }

    def save_checkpoint(self, path: str | os.PathLike[str], metadata: dict[str, Any] | None = None) -> None:
        """Lưu checkpoint mô hình."""
        save_mlp_checkpoint(self.policy_net, path, metadata=metadata)
