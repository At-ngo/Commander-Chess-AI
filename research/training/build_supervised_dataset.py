# research/training/build_supervised_dataset.py
"""Trích xuất và xây dựng tập dữ liệu Supervised Learning cho Cờ Tư Lệnh.

Tuân thủ nghiêm ngặt yêu cầu:
- Học Policy hoặc Value từ các ván tự sinh / chuyên gia (Minimax, Alpha-Beta, MCTS, Heuristic).
- Phân chia Train / Validation / Test hoàn toàn theo Ván đấu (Game-level split: 80% / 10% / 10%).
- Xuất dữ liệu đã chuẩn hóa dạng numpy (.npz) phục vụ huấn luyện trên GPU/CPU.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
from pathlib import Path
import random
import sys
from typing import Any
import numpy as np
import pandas as pd

# Thiết lập đường dẫn import
_script_dir = Path(__file__).resolve().parent
_root = _script_dir.parent.parent
if str(_root / "packages" / "commander_game_engine") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "commander_game_engine"))
if str(_root / "packages" / "agents") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "agents"))

from commander_game_engine.actions import ActionType, AtomicAction, TurnCommand, TurnCommandType
from commander_game_engine.board import Position
from commander_game_engine.engine import apply_action, apply_turn_command
from commander_game_engine.game_state import GameState, Player

from agents.mlp_model import (
    FEATURE_DIM,
    encode_action_to_index,
    encode_board_state,
    pos_to_idx,
)


def parse_action_from_move_row(row: pd.Series) -> Any:
    """Tái tạo đối tượng AtomicAction hoặc TurnCommand từ dòng dữ liệu trong moves.csv."""
    act_type_str = str(row.get("action_type", "")).lower()

    if "confirm" in act_type_str:
        return TurnCommand(command_type=TurnCommandType.CONFIRM_DEPLOYMENT)
    if "end_turn" in act_type_str or "pass" in act_type_str:
        return TurnCommand(command_type=TurnCommandType.END_TURN)

    # Đọc tọa độ xuất phát và đích
    start_pos: Position | None = None
    end_pos: Position | None = None

    if pd.notna(row.get("start_y")) and pd.notna(row.get("start_x")):
        start_pos = (int(row["start_y"]), int(row["start_x"]))
    elif pd.notna(row.get("from_y")) and pd.notna(row.get("from_x")):
        start_pos = (int(row["from_y"]), int(row["from_x"]))

    if pd.notna(row.get("end_y")) and pd.notna(row.get("end_x")):
        end_pos = (int(row["end_y"]), int(row["end_x"]))
    elif pd.notna(row.get("to_y")) and pd.notna(row.get("to_x")):
        end_pos = (int(row["to_y"]), int(row["to_x"]))

    act_enum = ActionType.MOVE
    for at in ActionType:
        if at.value in act_type_str:
            act_enum = at
            break

    piece_id = str(row.get("piece_id", "unknown"))
    return AtomicAction(
        action_type=act_enum,
        piece_id=piece_id,
        start=start_pos,
        end=end_pos,
    )


def build_supervised_dataset(
    results_dir: str | Path = "research/results",
    output_path: str | Path = "research/datasets/supervised_dataset.npz",
    max_games: int = 1000,
    train_ratio: float = 0.8,
    val_ratio: float = 0.1,
    test_ratio: float = 0.1,
    seed: int = 42,
) -> dict[str, Any]:
    """Quét dữ liệu ván đấu và phân chia train/val/test theo ván."""
    results_path = Path(results_dir)
    print(f"=== Đang quét dữ liệu từ: {results_path} ===")

    # Tìm các tệp moves.csv từ các thí nghiệm Minimax, AlphaBeta, MCTS, Heuristic
    move_files = sorted(glob.glob(str(results_path / "**" / "moves.csv"), recursive=True))
    game_files = sorted(glob.glob(str(results_path / "**" / "games.csv"), recursive=True))

    print(f"Tìm thấy {len(move_files)} tệp moves.csv và {len(game_files)} tệp games.csv")

    # Đọc kết quả ván đấu (Winner map)
    game_winners: dict[str, str] = {}
    for gf in game_files:
        try:
            df_g = pd.read_csv(gf, usecols=["game_id", "winner"])
            for _, r in df_g.iterrows():
                gid = str(r["game_id"])
                w = str(r["winner"]).lower()
                game_winners[gid] = w
        except Exception:
            continue

    print(f"Tổng hợp được thông tin kết quả của {len(game_winners)} ván cờ.")

    # Thu thập các bước đi theo từng ván
    games_data: dict[str, list[dict[str, Any]]] = {}
    total_moves_scanned = 0

    for mf in move_files:
        try:
            # Đọc theo chunk để tối ưu RAM
            for chunk in pd.read_csv(mf, chunksize=10000):
                for _, row in chunk.iterrows():
                    gid = str(row.get("game_id", ""))
                    if not gid or gid not in game_winners:
                        continue

                    if gid not in games_data:
                        if len(games_data) >= max_games:
                            break
                        games_data[gid] = []

                    games_data[gid].append(dict(row))
                    total_moves_scanned += 1
                if len(games_data) >= max_games:
                    break
        except Exception as e:
            print(f"Lỗi đọc tệp {mf}: {e}")
            continue

        if len(games_data) >= max_games:
            break

    print(f"Đã thu thập {total_moves_scanned} nước đi từ {len(games_data)} ván cờ.")

    # 1. Phân chia tập dữ liệu nghiêm ngặt theo VÁN (Game-level Split)
    game_ids = list(games_data.keys())
    rng = random.Random(seed)
    rng.shuffle(game_ids)

    n_total = len(game_ids)
    n_train = int(n_total * train_ratio)
    n_val = int(n_total * val_ratio)

    train_gids = set(game_ids[:n_train])
    val_gids = set(game_ids[n_train : n_train + n_val])
    test_gids = set(game_ids[n_train + n_val :])

    print(f"Phân chia Ván đấu:")
    print(f"  - Train: {len(train_gids)} ván ({len(train_gids)/n_total*100:.1f}%)")
    print(f"  - Validation: {len(val_gids)} ván ({len(val_gids)/n_total*100:.1f}%)")
    print(f"  - Test: {len(test_gids)} ván ({len(test_gids)/n_total*100:.1f}%)")

    # 2. Xây dựng các mẫu (Features, Action_idx, Value_target)
    splits: dict[str, list[tuple[np.ndarray, int, float]]] = {
        "train": [],
        "val": [],
        "test": [],
    }

    for gid, rows in games_data.items():
        if gid in train_gids:
            split_key = "train"
        elif gid in val_gids:
            split_key = "val"
        else:
            split_key = "test"

        winner = game_winners.get(gid, "draw")
        state = GameState()  # Bắt đầu ván mới

        for r in rows:
            # Xác định người chơi hiện tại
            player_str = str(r.get("player", "red")).lower()
            curr_p = Player.RED if "red" in player_str else Player.BLUE

            # Mã hóa trạng thái trước nước đi
            feat = encode_board_state(state, perspective=curr_p)

            # Mã hóa hành động
            act = parse_action_from_move_row(pd.Series(r))
            act_idx = encode_action_to_index(act)

            # Nhãn giá trị: +1 nếu người đi thắng, -1 nếu thua, 0 nếu hòa
            if "red" in winner:
                target_val = 1.0 if curr_p == Player.RED else -1.0
            elif "blue" in winner:
                target_val = 1.0 if curr_p == Player.BLUE else -1.0
            else:
                target_val = 0.0

            splits[split_key].append((feat, act_idx, target_val))

            # Cập nhật trạng thái
            try:
                if isinstance(act, TurnCommand):
                    apply_turn_command(state, act)
                else:
                    apply_action(state, act)
            except Exception:
                pass

    # Chuyển đổi sang mảng numpy
    out_dict: dict[str, np.ndarray] = {}
    for sk in ["train", "val", "test"]:
        samples = splits[sk]
        if samples:
            X = np.stack([s[0] for s in samples]).astype(np.float32)
            y_act = np.array([s[1] for s in samples], dtype=np.int64)
            y_val = np.array([s[2] for s in samples], dtype=np.float32)
        else:
            X = np.zeros((0, FEATURE_DIM), dtype=np.float32)
            y_act = np.zeros(0, dtype=np.int64)
            y_val = np.zeros(0, dtype=np.float32)

        out_dict[f"X_{sk}"] = X
        out_dict[f"y_act_{sk}"] = y_act
        out_dict[f"y_val_{sk}"] = y_val
        print(f"Split [{sk.upper()}]: {len(X)} mẫu")

    # Lưu tệp npz
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    np.savez_compressed(output_path, **out_dict)
    print(f"=== Đã lưu tập dữ liệu thành công tại: {output_path} ===")

    return {
        "output_path": str(output_path),
        "total_games": n_total,
        "train_samples": len(out_dict["X_train"]),
        "val_samples": len(out_dict["X_val"]),
        "test_samples": len(out_dict["X_test"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build supervised dataset for Commander Chess AI.")
    parser.add_argument("--results_dir", type=str, default="research/results")
    parser.add_argument("--output_path", type=str, default="research/datasets/supervised_dataset.npz")
    parser.add_argument("--max_games", type=int, default=500)
    args = parser.parse_args()

    build_supervised_dataset(
        results_dir=args.results_dir,
        output_path=args.output_path,
        max_games=args.max_games,
    )
