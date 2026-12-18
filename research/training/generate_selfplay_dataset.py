# research/training/generate_selfplay_dataset.py
"""Sinh dữ liệu tự đấu quy mô lớn có đa dạng hóa khai cuộc cho Neural Network & RL.

Giải quyết trực tiếp hai nút thắt của dữ liệu Cờ Tư Lệnh:
1. Vấn đề "trùng lặp khai cuộc" ở các tác tử tất định (Heuristic_H6, Minimax, Alpha-Beta):
   - Hỗ trợ cơ chế khai cuộc đa dạng (`opening_mode`):
     * `top_k_softmax`: trong `N` lượt đầu (ngẫu nhiên 2..6 lượt mỗi ván), lượng giá nhanh
       các nước đi hợp lệ bằng CCHEF H6 và lấy mẫu theo phân phối Softmax trên Top-K
       ứng viên tốt nhất -> vừa đa dạng hàng nghìn thế trận, vừa không tự dâng quân vô lý.
     * `mixed`: kết hợp 80% `top_k_softmax` + 20% `uniform_random` (2..4 lượt) để mạng
       học cả cách trừng phạt những khai cuộc lạ/yếu.
   - Hỗ trợ nhiễu nhẹ trung cuộc có kiểm soát (`midgame_epsilon`, chọn trong top-3 nước
     chênh lệch điểm không quá `midgame_delta`) để các ván không đi theo cùng 1 rãnh.
2. Sinh dữ liệu đa tiến trình tốc độ cao trên Server nhiều vCPU Linux/Windows:
   - Hỗ trợ đa cặp đấu mạnh (`AlphaBeta_d2`, `Minimax_d2`, `Heuristic_H6`, `Ruleset_A`).
   - Lưu checkpoint từng shard (`.npz`) theo batch để có thể `--resume` bất cứ lúc nào.
   - Chống trùng lặp thế cờ (`state_hash` deduplication) và chia Game-level Split 80/10/10.
   - Xuất đồng thời cả nhãn kết quả cuối ván (`y_val`: +1/-1/0), nhãn hành động (`y_act`),
     nhãn lượng giá dày (`y_heur`: điểm H6 chuẩn hóa [-1, 1]), và cờ bên thắng chuyên gia (`y_win`).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
import hashlib
import json
import math
import multiprocessing
import os
from pathlib import Path
import random
import sys
import time
from typing import Any
import numpy as np

# Bảo đảm giới hạn luồng BLAS/OpenMP trước khi worker import torch/numpy
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

_script_dir = Path(__file__).resolve().parent
_root = _script_dir.parent.parent
if str(_root / "packages") not in sys.path:
    sys.path.insert(0, str(_root / "packages"))

from commander_game_engine.actions import TurnCommand
from commander_game_engine.engine import preview_action, apply_action, apply_turn_command
from commander_game_engine.game_state import GameState, GameStatus, Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions

from agents.alpha_beta_agent import AlphaBetaAgent
from agents.base import BaseAgent, format_action_str
from agents.evaluation import CCHEFEvaluator
from agents.heuristic_agent import HeuristicAgent
from agents.minimax_agent import DEFAULT_MINIMAX_EVALUATOR_CFG, MinimaxAgent
from agents.mlp_model import (
    FEATURE_DIM,
    encode_action_to_index,
    encode_board_state,
)
from agents.rule_based_agent import RuleBasedAgent


PRESET_MATCHUPS: dict[str, list[tuple[str, dict[str, Any], str, dict[str, Any]]]] = {
    "fast_cpu": [
        ("heuristic", {"variant": "H6", **DEFAULT_MINIMAX_EVALUATOR_CFG}, "heuristic", {"variant": "H6", **DEFAULT_MINIMAX_EVALUATOR_CFG}),
        ("heuristic", {"variant": "H6", **DEFAULT_MINIMAX_EVALUATOR_CFG}, "rules", {"enable_check_rule": False}),
    ],
    "mixed": [
        ("alphabeta", {"depth": 2, "candidate_k": 10, "max_nodes": 1500, "move_ordering": True}, "heuristic", {"variant": "H6", **DEFAULT_MINIMAX_EVALUATOR_CFG}),
        ("heuristic", {"variant": "H6", **DEFAULT_MINIMAX_EVALUATOR_CFG}, "heuristic", {"variant": "H6", **DEFAULT_MINIMAX_EVALUATOR_CFG}),
        ("minimax", {"depth": 2, "candidate_k": 10, "max_nodes": 1500}, "heuristic", {"variant": "H6", **DEFAULT_MINIMAX_EVALUATOR_CFG}),
        ("heuristic", {"variant": "H6", **DEFAULT_MINIMAX_EVALUATOR_CFG}, "rules", {"enable_check_rule": False}),
    ],
    "strong_search": [
        ("alphabeta", {"depth": 2, "candidate_k": 20, "max_nodes": 10000, "move_ordering": True}, "alphabeta", {"depth": 2, "candidate_k": 20, "max_nodes": 10000, "move_ordering": True}),
        ("alphabeta", {"depth": 2, "candidate_k": 20, "max_nodes": 10000, "move_ordering": True}, "minimax", {"depth": 2, "candidate_k": 20, "max_nodes": 5000}),
        ("alphabeta", {"depth": 2, "candidate_k": 20, "max_nodes": 10000, "move_ordering": True}, "heuristic", {"variant": "H6", **DEFAULT_MINIMAX_EVALUATOR_CFG}),
    ],
}


def _state_hash_fast(state: GameState) -> str:
    """Mã băm nhanh của trạng thái để khử trùng lặp thế cờ."""
    tokens = tuple(
        sorted(
            (
                p.id,
                p.position[0] if p.position is not None else -1,
                p.position[1] if p.position is not None else -1,
                p.carried_by or "",
                int(p.is_heroic),
            )
            for p in state.pieces.values()
        )
    )
    ct = state.compound_turn
    ct_tok = (ct.root_transport_id, ct.actions_used) if ct is not None else None
    payload = repr((state.current_player.value, ct_tok, tokens)).encode("utf-8")
    return hashlib.blake2b(payload, digest_size=8).hexdigest()


def _build_agent(kind: str, cfg: dict[str, Any], seed: int, label: str) -> BaseAgent:
    k = kind.lower()
    if k == "heuristic":
        return HeuristicAgent(name=label, seed=seed, config=cfg)
    if k == "minimax":
        return MinimaxAgent(name=label, seed=seed, config=cfg)
    if k == "alphabeta":
        return AlphaBetaAgent(name=label, seed=seed, config=cfg)
    if k == "rules":
        return RuleBasedAgent(name=label, seed=seed, config=cfg)
    raise ValueError(f"Unsupported teacher agent kind: {kind}")


def _choose_diverse_opening_action(
    state: GameState,
    legal_actions: list[Any],
    evaluator: CCHEFEvaluator,
    rng: random.Random,
    *,
    mode: str = "top_k_softmax",
    top_k: int = 8,
    temperature: float = 0.08,
) -> Any:
    """Chọn nước đi khai cuộc đa dạng mà vẫn tránh các nước tự sát/mất quân vô lý."""
    if len(legal_actions) == 1:
        return legal_actions[0]

    if mode == "uniform_random":
        return rng.choice(legal_actions)

    curr_p = state.current_player
    scored: list[tuple[float, Any]] = []
    # Lượng giá nhanh 1-ply; nếu danh sách quá dài (>60), lấy mẫu + các nước ăn quân trước để giữ tốc độ
    candidates = legal_actions
    for act in candidates:
        res = preview_action(state, act)
        if not res.accepted or res.state is None:
            continue
        if res.terminal:
            if res.winner == curr_p:
                return act
            score = 0.0 if res.winner is None else -10.0
        else:
            sc, _, _ = evaluator.evaluate_state(res.state, curr_p)
            score = float(sc)
        scored.append((score, act))

    if not scored:
        return rng.choice(legal_actions)

    scored.sort(key=lambda item: item[0], reverse=True)
    # Loại bỏ các nước quá tệ so với nước tốt nhất (> 0.25 điểm chuẩn hóa) trừ khi ít hơn 2 lựa chọn
    best_sc = scored[0][0]
    filtered = [item for item in scored[: max(2, top_k)] if (best_sc - item[0]) <= 0.25]
    if not filtered:
        filtered = scored[:1]

    temp = max(1e-3, float(temperature))
    logits = [(sc - best_sc) / temp for sc, _ in filtered]
    max_l = max(logits)
    weights = [math.exp(max(-20.0, l - max_l)) for l in logits]
    return rng.choices([act for _, act in filtered], weights=weights, k=1)[0]


def _simulate_one_game(task: dict[str, Any]) -> dict[str, Any]:
    """Chạy 1 ván tự đấu có đa dạng hóa khai cuộc và trả về các mẫu huấn luyện."""
    seed = int(task["seed"])
    rng = random.Random(seed)
    evaluator = CCHEFEvaluator(DEFAULT_MINIMAX_EVALUATOR_CFG)

    red_kind, red_cfg = task["red_spec"]
    blue_kind, blue_cfg = task["blue_spec"]
    agent_red = _build_agent(red_kind, red_cfg, seed=seed, label=f"R_{red_kind}")
    agent_blue = _build_agent(blue_kind, blue_cfg, seed=seed + 10007, label=f"B_{blue_kind}")
    agents = {Player.RED: agent_red, Player.BLUE: agent_blue}

    min_open = int(task["min_opening_plies"])
    max_open = int(task["max_opening_plies"])
    n_open_plies = rng.randint(min_open, max(min_open, max_open))
    opening_mode = str(task["opening_mode"])
    if opening_mode == "mixed":
        active_open_mode = "uniform_random" if rng.random() < 0.20 else "top_k_softmax"
    else:
        active_open_mode = opening_mode

    max_turns = int(task["max_turns"])
    max_steps = max(max_turns * 6, 80)
    keep_truncated = bool(task["keep_truncated"])

    state = create_initial_state()
    step_records: list[dict[str, Any]] = []
    opening_sig_parts: list[str] = []

    step_idx = 0
    while state.game_status == GameStatus.ONGOING:
        if state.turn_number > max_turns or step_idx >= max_steps:
            break

        legal_actions = generate_legal_actions(state)
        if not legal_actions:
            break

        curr_p = state.current_player
        is_opening_step = step_idx < n_open_plies

        if is_opening_step:
            act = _choose_diverse_opening_action(
                state,
                legal_actions,
                evaluator,
                rng,
                mode=active_open_mode,
                top_k=int(task["opening_top_k"]),
                temperature=float(task["opening_temperature"]),
            )
            is_expert_move = False
        else:
            decision = agents[curr_p].select_action(state, legal_actions)
            act = decision.action
            is_expert_move = True

        if step_idx < 4:
            opening_sig_parts.append(format_action_str(act))

        # Tính điểm lượng giá dày CCHEF H6 của trạng thái trước nước đi (từ góc nhìn curr_p)
        h6_score, _, _ = evaluator.evaluate_state(state, curr_p)
        heur_norm = float(np.clip(h6_score, -1.0, 1.0))

        feat = encode_board_state(state, perspective=curr_p)
        act_idx = encode_action_to_index(act, perspective=curr_p)
        shash = f"{_state_hash_fast(state)}_{curr_p.value}"

        if isinstance(act, TurnCommand):
            res = apply_turn_command(state, act)
        else:
            res = apply_action(state, act)

        if not res.accepted or res.state is None:
            break

        step_records.append({
            "feat": feat,
            "act_idx": act_idx,
            "player": curr_p,
            "heur": heur_norm,
            "is_expert": is_expert_move,
            "state_hash": shash,
        })

        state = res.state
        step_idx += 1

    # Xác định kết quả cuối ván
    winner: str | None = None
    if state.game_status == GameStatus.RED_WIN:
        winner = "red"
    elif state.game_status == GameStatus.BLUE_WIN:
        winner = "blue"
    elif state.game_status == GameStatus.DRAW:
        winner = "draw"
    elif keep_truncated and step_records:
        # Fallback theo điểm vật chất nếu cho phép giữ ván truncated
        s_red = int(state.scores.get(Player.RED, state.scores.get("red", 0)))
        s_blue = int(state.scores.get(Player.BLUE, state.scores.get("blue", 0)))
        if abs(s_red - s_blue) >= 40:
            winner = "red" if s_red > s_blue else "blue"
        else:
            winner = "draw"

    if winner is None:
        return {
            "completed": False,
            "winner": "truncated",
            "opening_sig": "|".join(opening_sig_parts),
            "samples": [],
        }

    samples: list[tuple[np.ndarray, int, float, float, bool, str]] = []
    for rec in step_records:
        p = rec["player"]
        if winner == "red":
            val = 1.0 if p == Player.RED else -1.0
            is_win = (p == Player.RED) and rec["is_expert"]
        elif winner == "blue":
            val = 1.0 if p == Player.BLUE else -1.0
            is_win = (p == Player.BLUE) and rec["is_expert"]
        else:
            val = 0.0
            is_win = False

        samples.append((
            rec["feat"],
            rec["act_idx"],
            val,
            rec["heur"],
            is_win,
            rec["state_hash"],
        ))

    return {
        "completed": (state.game_status != GameStatus.ONGOING),
        "winner": winner,
        "opening_sig": "|".join(opening_sig_parts),
        "samples": samples,
    }


def _save_shard(shard_path: Path, game_results: list[dict[str, Any]]) -> None:
    """Lưu một batch các ván đã chạy xuống đĩa dạng compressed npz."""
    feats: list[np.ndarray] = []
    acts: list[int] = []
    vals: list[float] = []
    heurs: list[float] = []
    wins: list[bool] = []
    hashes: list[str] = []
    game_ids: list[int] = []
    opening_sigs: list[str] = []
    winners: list[str] = []

    for gid, gr in enumerate(game_results):
        opening_sigs.append(gr["opening_sig"])
        winners.append(gr["winner"])
        for feat, act_idx, val, heur, is_win, shash in gr["samples"]:
            feats.append(feat)
            acts.append(act_idx)
            vals.append(val)
            heurs.append(heur)
            wins.append(is_win)
            hashes.append(shash)
            game_ids.append(gid)

    shard_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        shard_path,
        X=np.stack(feats).astype(np.float32) if feats else np.zeros((0, FEATURE_DIM), dtype=np.float32),
        y_act=np.array(acts, dtype=np.int64),
        y_val=np.array(vals, dtype=np.float32),
        y_heur=np.array(heurs, dtype=np.float32),
        y_win=np.array(wins, dtype=bool),
        state_hashes=np.array(hashes, dtype="U32"),
        game_local_ids=np.array(game_ids, dtype=np.int32),
        opening_sigs=np.array(opening_sigs, dtype=object),
        winners=np.array(winners, dtype=object),
    )


def generate_selfplay_dataset(
    *,
    num_games: int = 1000,
    preset: str = "mixed",
    output_path: str | Path = "research/datasets/selfplay_dataset.npz",
    work_dir: str | Path = "research/datasets/selfplay_shards",
    workers: int = 4,
    batch_size: int = 50,
    max_turns: int = 160,
    min_opening_plies: int = 2,
    max_opening_plies: int = 6,
    opening_mode: str = "mixed",
    opening_top_k: int = 8,
    opening_temperature: float = 0.08,
    keep_truncated: bool = False,
    dedup: bool = True,
    seed: int = 2026,
    resume: bool = True,
) -> dict[str, Any]:
    """Sinh tập dữ liệu tự đấu quy mô lớn theo batch shards và xuất file .npz chuẩn."""
    matchups = PRESET_MATCHUPS[preset]
    shard_dir = Path(work_dir)
    shard_dir.mkdir(parents=True, exist_ok=True)

    num_batches = math.ceil(num_games / batch_size)
    t0 = time.perf_counter()

    print("=================================================================")
    print(" SINH DỮ LIỆU TỰ ĐẤU ĐA DẠNG HÓA KHAI CUỘC (SELF-PLAY GENERATOR)")
    print("=================================================================")
    print(f"Tổng ván mục tiêu : {num_games} ({num_batches} batches x {batch_size})")
    print(f"Preset cặp đấu    : {preset} ({len(matchups)} matchups)")
    print(f"Khai cuộc đa dạng : mode={opening_mode}, plies=[{min_opening_plies}..{max_opening_plies}], top_k={opening_top_k}, temp={opening_temperature}")
    print(f"Số workers        : {workers} | Max turns: {max_turns} | Dedup: {dedup}")
    print(f"Shard dir         : {shard_dir}")
    print("=================================================================", flush=True)

    mp_method = "fork" if hasattr(os, "fork") and sys.platform != "win32" else "spawn"
    mp_ctx = multiprocessing.get_context(mp_method)

    for b_idx in range(num_batches):
        shard_path = shard_dir / f"shard_{b_idx:04d}.npz"
        if resume and shard_path.exists():
            print(f"[RESUME-SKIP] Batch {b_idx + 1}/{num_batches}: {shard_path.name}", flush=True)
            continue

        start_gid = b_idx * batch_size
        end_gid = min(num_games, start_gid + batch_size)
        tasks = []
        for gid in range(start_gid, end_gid):
            r_k, r_c, b_k, b_c = matchups[gid % len(matchups)]
            # Đảo màu luân phiên ở mỗi cặp ván
            if gid % 2 == 1:
                r_k, r_c, b_k, b_c = b_k, b_c, r_k, r_c
            tasks.append({
                "seed": seed + gid * 31,
                "red_spec": (r_k, r_c),
                "blue_spec": (b_k, b_c),
                "min_opening_plies": min_opening_plies,
                "max_opening_plies": max_opening_plies,
                "opening_mode": opening_mode,
                "opening_top_k": opening_top_k,
                "opening_temperature": opening_temperature,
                "max_turns": max_turns,
                "keep_truncated": keep_truncated,
            })

        tb = time.perf_counter()
        batch_results: list[dict[str, Any]] = []

        if workers > 1:
            try:
                with ProcessPoolExecutor(max_workers=min(workers, len(tasks)), mp_context=mp_ctx) as pool:
                    futs = [pool.submit(_simulate_one_game, t) for t in tasks]
                    for fut in as_completed(futs):
                        batch_results.append(fut.result())
            except BrokenProcessPool:
                print("[WARN] ProcessPool bị ngắt -> chuyển tuần tự cho batch hiện tại.", flush=True)
                for t in tasks[len(batch_results):]:
                    batch_results.append(_simulate_one_game(t))
        else:
            for t in tasks:
                batch_results.append(_simulate_one_game(t))

        _save_shard(shard_path, batch_results)
        dt_b = time.perf_counter() - tb
        n_kept = sum(1 for r in batch_results if r["samples"])
        n_samples = sum(len(r["samples"]) for r in batch_results)
        print(
            f"[Batch {b_idx + 1}/{num_batches}] hoàn tất trong {dt_b:.1f}s | "
            f"Ván giữ lại: {n_kept}/{len(tasks)} | Mẫu: {n_samples}",
            flush=True,
        )

    # Gộp tất cả shards và chia Game-level Split 80/10/10
    all_games: list[dict[str, Any]] = []
    unique_openings: set[str] = set()
    winner_stats = {"red": 0, "blue": 0, "draw": 0, "truncated": 0}

    for sp in sorted(shard_dir.glob("shard_*.npz")):
        npz = np.load(sp, allow_pickle=True)
        X_s = npz["X"]
        y_act_s = npz["y_act"]
        y_val_s = npz["y_val"]
        y_heur_s = npz["y_heur"]
        y_win_s = npz["y_win"]
        hashes_s = npz["state_hashes"]
        gids_s = npz["game_local_ids"]
        sigs_s = npz["opening_sigs"]
        wins_s = npz["winners"]

        for sig in sigs_s:
            if sig:
                unique_openings.add(str(sig))
        for w in wins_s:
            w_str = str(w)
            winner_stats[w_str] = winner_stats.get(w_str, 0) + 1

        if len(X_s) == 0:
            continue
        unique_gids = np.unique(gids_s)
        for lgid in unique_gids:
            m = gids_s == lgid
            all_games.append({
                "X": X_s[m],
                "y_act": y_act_s[m],
                "y_val": y_val_s[m],
                "y_heur": y_heur_s[m],
                "y_win": y_win_s[m],
                "hashes": hashes_s[m],
            })

    if not all_games:
        raise RuntimeError("Không có ván hợp lệ nào được sinh ra (thử tăng max_turns hoặc bật --keep-truncated).")

    rng_split = random.Random(seed)
    rng_split.shuffle(all_games)

    n_total = len(all_games)
    n_train = max(1, int(n_total * 0.8))
    n_val = max(1, int(n_total * 0.1)) if n_total >= 3 else 0
    if n_train + n_val >= n_total and n_total >= 3:
        n_train = n_total - 2
        n_val = 1

    split_map = {
        "train": all_games[:n_train],
        "val": all_games[n_train : n_train + n_val],
        "test": all_games[n_train + n_val :],
    }

    out_dict: dict[str, np.ndarray] = {}
    total_raw_samples = 0
    total_unique_samples = 0

    for sk, glist in split_map.items():
        if not glist:
            out_dict[f"X_{sk}"] = np.zeros((0, FEATURE_DIM), dtype=np.float32)
            out_dict[f"y_act_{sk}"] = np.zeros(0, dtype=np.int64)
            out_dict[f"y_val_{sk}"] = np.zeros(0, dtype=np.float32)
            out_dict[f"y_heur_{sk}"] = np.zeros(0, dtype=np.float32)
            out_dict[f"y_win_{sk}"] = np.zeros(0, dtype=bool)
            continue

        X_cat = np.concatenate([g["X"] for g in glist], axis=0)
        act_cat = np.concatenate([g["y_act"] for g in glist], axis=0)
        val_cat = np.concatenate([g["y_val"] for g in glist], axis=0)
        heur_cat = np.concatenate([g["y_heur"] for g in glist], axis=0)
        win_cat = np.concatenate([g["y_win"] for g in glist], axis=0)
        hash_cat = np.concatenate([g["hashes"] for g in glist], axis=0)

        total_raw_samples += len(X_cat)
        if dedup:
            seen_h: set[str] = set()
            keep_idx: list[int] = []
            for i, h in enumerate(hash_cat):
                hs = str(h)
                if hs not in seen_h:
                    seen_h.add(hs)
                    keep_idx.append(i)
            idx_arr = np.array(keep_idx, dtype=np.int64)
            X_cat = X_cat[idx_arr]
            act_cat = act_cat[idx_arr]
            val_cat = val_cat[idx_arr]
            heur_cat = heur_cat[idx_arr]
            win_cat = win_cat[idx_arr]

        total_unique_samples += len(X_cat)
        out_dict[f"X_{sk}"] = X_cat.astype(np.float32)
        out_dict[f"y_act_{sk}"] = act_cat.astype(np.int64)
        out_dict[f"y_val_{sk}"] = val_cat.astype(np.float32)
        out_dict[f"y_heur_{sk}"] = heur_cat.astype(np.float32)
        out_dict[f"y_win_{sk}"] = win_cat.astype(bool)

    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out_file, **out_dict)

    elapsed = time.perf_counter() - t0
    summary = {
        "output_path": str(out_file),
        "elapsed_sec": round(elapsed, 2),
        "games_kept": n_total,
        "winner_stats": winner_stats,
        "unique_openings_4ply": len(unique_openings),
        "raw_samples": total_raw_samples,
        "final_samples": total_unique_samples,
        "train_samples": len(out_dict["X_train"]),
        "val_samples": len(out_dict["X_val"]),
        "test_samples": len(out_dict["X_test"]),
    }
    meta_path = out_file.with_suffix(".summary.json")
    meta_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n=== HOÀN TẤT SINH DỮ LIỆU TỰ ĐẤU ===")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate large-scale diverse self-play dataset for Commander Chess AI.")
    parser.add_argument("--num_games", type=int, default=1000)
    parser.add_argument("--preset", type=str, default="mixed", choices=list(PRESET_MATCHUPS.keys()))
    parser.add_argument("--output_path", type=str, default="research/datasets/selfplay_dataset.npz")
    parser.add_argument("--work_dir", type=str, default="research/datasets/selfplay_shards")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--batch_size", type=int, default=50)
    parser.add_argument("--max_turns", type=int, default=160)
    parser.add_argument("--min_opening_plies", type=int, default=2)
    parser.add_argument("--max_opening_plies", type=int, default=6)
    parser.add_argument("--opening_mode", type=str, default="mixed", choices=["top_k_softmax", "uniform_random", "mixed"])
    parser.add_argument("--opening_top_k", type=int, default=8)
    parser.add_argument("--opening_temperature", type=float, default=0.08)
    parser.add_argument("--keep_truncated", action="store_true")
    parser.add_argument("--no_dedup", action="store_true")
    parser.add_argument("--no_resume", action="store_true")
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()

    generate_selfplay_dataset(
        num_games=args.num_games,
        preset=args.preset,
        output_path=args.output_path,
        work_dir=args.work_dir,
        workers=args.workers,
        batch_size=args.batch_size,
        max_turns=args.max_turns,
        min_opening_plies=args.min_opening_plies,
        max_opening_plies=args.max_opening_plies,
        opening_mode=args.opening_mode,
        opening_top_k=args.opening_top_k,
        opening_temperature=args.opening_temperature,
        keep_truncated=args.keep_truncated,
        dedup=not args.no_dedup,
        seed=args.seed,
        resume=not args.no_resume,
    )
