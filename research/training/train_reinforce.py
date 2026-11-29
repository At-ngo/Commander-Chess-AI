# research/training/train_reinforce.py
"""Huấn luyện tác tử Học tăng cường Policy Gradient (REINFORCE) cho Cờ Tư Lệnh (Level 6).

Tuân thủ nghiêm ngặt yêu cầu:
- Sử dụng thuật toán REINFORCE (Monte Carlo Policy Gradient) kết hợp Baseline Value Network.
- Tự động sinh ván đấu (Self-play hoặc đấu với Đối thủ cơ sở).
- Ghi nhận và trực quan hóa toàn bộ ĐƯỜNG CONG HỌC TẬP (Learning Curves):
  1. Policy Loss & Baseline Loss qua từng Episode.
  2. Episode Return & Moving Average Return qua từng Episode.
  3. Độ dài ván cờ (Episode Length) qua từng Episode.
- Lưu trữ checkpoint tốt nhất tại research/checkpoints/best_reinforce_agent.pt.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import random
import sys
import time
from typing import Any
import matplotlib.pyplot as plt
import numpy as np

# Thiết lập đường dẫn import
_script_dir = Path(__file__).resolve().parent
_root = _script_dir.parent.parent
if str(_root / "packages" / "commander_game_engine") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "commander_game_engine"))
if str(_root / "packages" / "agents") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "agents"))

from commander_game_engine.actions import ActionType, AtomicAction, TurnCommand, TurnCommandType
from commander_game_engine.game_state import GameState, GameStatus, Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.engine import apply_action, apply_turn_command
from commander_game_engine.move_generator import generate_legal_actions


def is_terminal_state(state: GameState) -> bool:
    return state.game_status != GameStatus.ONGOING

from agents.random_agent import RandomAgent
from agents.mlp_model import PolicyMLP, ValueMLP
from agents.reinforce_agent import ReinforceAgent
from agents.rule_based_agent import RuleBasedAgent


def train_reinforce(
    episodes: int = 300,
    lr: float = 3e-4,
    gamma: float = 0.99,
    temperature: float = 1.0,
    max_turns: int = 120,
    opponent_type: str = "self",  # 'self', 'random', 'rule_based'
    output_dir: str | Path = "research/results/exp14_reinforce",
    checkpoint_path: str | Path = "research/checkpoints/best_reinforce_agent.pt",
    seed: int = 42,
    device: str | None = None,
    save_every: int = 50,
    **kwargs: Any,
) -> dict[str, Any]:
    """Chạy vòng lặp huấn luyện REINFORCE."""
    random.seed(seed)
    np.random.seed(seed)

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    Path(checkpoint_path).parent.mkdir(parents=True, exist_ok=True)

    print("=================================================================")
    print(" BẮT ĐẦU HUẤN LUYỆN REINFORCE AGENT (LEVEL 6 - POLICY GRADIENT)")
    print("=================================================================")
    print(f"Tổng số episodes : {episodes}")
    print(f"Learning Rate    : {lr}")
    print(f"Gamma            : {gamma}")
    print(f"Temperature      : {temperature}")
    print(f"Max Turns        : {max_turns}")
    print(f"Opponent         : {opponent_type}")
    print(f"Output Dir       : {out_path}")
    print(f"Checkpoint       : {checkpoint_path}")
    print("=================================================================\n")

    # 1. Khởi tạo Agent
    agent_red = ReinforceAgent(
        name="REINFORCE_Learner",
        is_training=True,
        learning_rate=lr,
        gamma=gamma,
        temperature=temperature,
        device=device if device else "auto",
        seed=seed,
    )
    print(f"Sử dụng thiết bị tính toán: {agent_red.device}")

    # Đối thủ
    if opponent_type == "random":
        agent_blue = RandomAgent(seed=seed + 1)
    elif opponent_type == "rule_based":
        agent_blue = RuleBasedAgent(ruleset="A", seed=seed + 1)
    else:
        # Self-play: Blue dùng chung mạng policy nhưng ở chế độ suy luận hoặc cùng học
        agent_blue = agent_red

    # Ghi nhận chỉ số học tập
    history = {
        "episode": [],
        "policy_loss": [],
        "baseline_loss": [],
        "return": [],
        "length": [],
        "winner": [],
    }

    best_rolling_return = -float("inf")
    start_time = time.time()

    for ep in range(1, episodes + 1):
        state = create_initial_state()
        turn_count = 0

        # Vòng lặp một ván đấu
        while not is_terminal_state(state) and turn_count < max_turns:
            curr_p = state.current_player
            legal_actions = generate_legal_actions(state)
            if not legal_actions:
                break

            current_agent = agent_red if curr_p == Player.RED else agent_blue

            # Nếu opponent là self-play, cả 2 bên đều chọn hành động từ policy net
            decision = current_agent.select_action(state, legal_actions)
            act = decision.action

            if isinstance(act, TurnCommand):
                apply_turn_command(state, act)
            else:
                apply_action(state, act)

            turn_count += 1

        # Xác định kết quả ván đấu
        if state.game_status == GameStatus.RED_WIN:
            reward_red = 1.0
            winner_str = "RED"
        elif state.game_status == GameStatus.BLUE_WIN:
            reward_red = -1.0
            winner_str = "BLUE"
        else:
            reward_red = 0.0
            winner_str = "DRAW"

        # Cập nhật Policy Gradient
        metrics = agent_red.finish_episode(terminal_reward=reward_red, my_player=Player.RED)

        history["episode"].append(ep)
        history["policy_loss"].append(metrics["loss"])
        history["baseline_loss"].append(metrics.get("baseline_loss", 0.0))
        history["return"].append(metrics["return"])
        history["length"].append(turn_count)
        history["winner"].append(winner_str)

        # In tiến trình định kỳ
        if ep % 20 == 0 or ep == episodes:
            w_recent = history["return"][-20:]
            avg_ret = float(np.mean(w_recent))
            avg_len = float(np.mean(history["length"][-20:]))
            avg_loss = float(np.mean(history["policy_loss"][-20:]))
            red_wins = history["winner"][-20:].count("RED")
            blue_wins = history["winner"][-20:].count("BLUE")
            draws = history["winner"][-20:].count("DRAW")

            print(
                f"Episode [{ep:4d}/{episodes}] | "
                f"Avg Return: {avg_ret:+.3f} | "
                f"Avg Loss: {avg_loss:.4f} | "
                f"Avg Moves: {avg_len:.1f} | "
                f"Last 20: (W:{red_wins}/L:{blue_wins}/D:{draws})",
                flush=True,
            )

            # Lưu checkpoint định kỳ hoặc tốt nhất
            if (ep % save_every == 0 or avg_ret > best_rolling_return) and ep >= min(20, episodes):
                if avg_ret > best_rolling_return:
                    best_rolling_return = avg_ret
                agent_red.save_checkpoint(
                    checkpoint_path,
                    metadata={
                        "episode": ep,
                        "rolling_return": avg_ret,
                        "best_rolling_return": best_rolling_return,
                    },
                )

    total_training_time = time.time() - start_time
    print(f"\n=== Hoàn thành huấn luyện trong {total_training_time:.2f}s ===")

    # Lưu checkpoint cuối cùng
    final_cp_path = Path(checkpoint_path).parent / "reinforce_final.pt"
    agent_red.save_checkpoint(final_cp_path, metadata={"episodes": episodes})
    if not os.path.exists(checkpoint_path):
        agent_red.save_checkpoint(checkpoint_path, metadata={"episodes": episodes})

    # 2. Vẽ và xuất đồ thị ĐƯỜNG CONG HỌC TẬP (Learning Curves)
    plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")
    fig, axes = plt.subplots(3, 1, figsize=(10, 12), sharex=True)

    eps = history["episode"]

    # Đồ thị 1: Policy Loss & Baseline Loss
    axes[0].plot(eps, history["policy_loss"], label="Policy Loss", color="#1f77b4", alpha=0.6)
    if any(b > 0 for b in history["baseline_loss"]):
        axes[0].plot(eps, history["baseline_loss"], label="Baseline MSE Loss", color="#ff7f0e", alpha=0.6)
    axes[0].set_ylabel("Hàm mất mát (Loss)", fontsize=11, fontweight="bold")
    axes[0].set_title("Đường cong hàm mất mát (Policy & Baseline Loss)", fontsize=12, fontweight="bold")
    axes[0].legend(loc="upper right")
    axes[0].grid(True, linestyle="--", alpha=0.6)

    # Đồ thị 2: Episode Return & Moving Average
    window = min(20, len(eps))
    returns_arr = np.array(history["return"])
    if len(returns_arr) >= window:
        rolling_ret = np.convolve(returns_arr, np.ones(window)/window, mode="valid")
        rolling_eps = eps[window-1:]
    else:
        rolling_ret = returns_arr
        rolling_eps = eps

    axes[1].scatter(eps, returns_arr, color="#7f7f7f", alpha=0.3, s=15, label="Raw Return (mỗi ván)")
    axes[1].plot(rolling_eps, rolling_ret, color="#2ca02c", linewidth=2.5, label=f"Moving Avg Return (W={window})")
    axes[1].axhline(0, color="black", linestyle="--", alpha=0.4)
    axes[1].set_ylabel("Phần thưởng tích lũy (Return)", fontsize=11, fontweight="bold")
    axes[1].set_title("Đường cong phần thưởng tích lũy (Learning Curve - Return)", fontsize=12, fontweight="bold")
    axes[1].legend(loc="lower right")
    axes[1].grid(True, linestyle="--", alpha=0.6)

    # Đồ thị 3: Episode Length
    lens_arr = np.array(history["length"])
    if len(lens_arr) >= window:
        rolling_lens = np.convolve(lens_arr, np.ones(window)/window, mode="valid")
    else:
        rolling_lens = lens_arr

    axes[2].scatter(eps, lens_arr, color="#9467bd", alpha=0.25, s=15, label="Raw Length (bước)")
    axes[2].plot(rolling_eps, rolling_lens, color="#8c564b", linewidth=2.0, label=f"Moving Avg Length (W={window})")
    axes[2].set_xlabel("Số tập huấn luyện (Episode)", fontsize=11, fontweight="bold")
    axes[2].set_ylabel("Độ dài ván cờ (Số bước)", fontsize=11, fontweight="bold")
    axes[2].set_title("Độ dài ván cờ theo tiến trình huấn luyện", fontsize=12, fontweight="bold")
    axes[2].legend(loc="upper right")
    axes[2].grid(True, linestyle="--", alpha=0.6)

    plt.tight_layout()
    curve_fig_path = out_path / "fig_learning_curves.png"
    plt.savefig(curve_fig_path, dpi=300)
    plt.close()
    print(f"=== Đã lưu biểu đồ đường cong học tập tại: {curve_fig_path} ===", flush=True)

    # Lưu tệp summary JSON
    summary_data = {
        "episodes": episodes,
        "lr": lr,
        "gamma": gamma,
        "opponent": opponent_type,
        "total_training_time_sec": total_training_time,
        "final_rolling_return": float(np.mean(history["return"][-30:])) if history["return"] else 0.0,
        "final_win_rate_red": float(history["winner"][-50:].count("RED") / max(1, min(50, len(history["winner"])))) if history["winner"] else 0.0,
        "best_checkpoint": str(checkpoint_path),
        "curve_figure": str(curve_fig_path),
        "history": {
            "episode": history["episode"],
            "rewards": history["return"],
            "return": history["return"],
            "policy_losses": history["policy_loss"],
            "policy_loss": history["policy_loss"],
            "baseline_losses": history["baseline_loss"],
            "baseline_loss": history["baseline_loss"],
            "length": history["length"],
            "winner": history["winner"],
        },
    }
    with open(out_path / "training_summary.json", "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in summary_data.items() if k != "history"}, f, indent=2, ensure_ascii=False)

    return summary_data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Huấn luyện REINFORCE cho Cờ Tư Lệnh.")
    parser.add_argument("--episodes", type=int, default=300)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--gamma", type=float, default=0.99)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--max_turns", type=int, default=120)
    parser.add_argument("--opponent", type=str, default="self", choices=["self", "random", "rule_based"])
    parser.add_argument("--output_dir", type=str, default="research/results/exp14_reinforce")
    parser.add_argument("--checkpoint_path", type=str, default="research/checkpoints/best_reinforce_agent.pt")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    train_reinforce(
        episodes=args.episodes,
        lr=args.lr,
        gamma=args.gamma,
        temperature=args.temperature,
        max_turns=args.max_turns,
        opponent_type=args.opponent,
        output_dir=args.output_dir,
        checkpoint_path=args.checkpoint_path,
        seed=args.seed,
    )
