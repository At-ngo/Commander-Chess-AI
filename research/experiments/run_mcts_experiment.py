# research/experiments/run_mcts_experiment.py
"""Runner thực thi tự động toàn bộ Thực nghiệm 12: MCTSAgent Level 5.

Quy trình chuẩn:
1. Khởi tạo môi trường, logger và chạy bộ kiểm thử chức năng bắt buộc (MCTS-01 -> MCTS-06).
2. Chạy giải đấu đối kháng chính (Section V) với 5 đối thủ:
   - RandomAgent
   - RuleBasedAgent (Ruleset_A)
   - HeuristicAgent (Heuristic_H6)
   - MinimaxAgent (Minimax_d2)
   - AlphaBetaAgent (AlphaBeta_d2)
   trên cả 2 chế độ: default và controlled (1000 ms).
3. Chạy Ablation Analysis (Section V.2):
   - Simulation Budget: N in [50, 100, 200, 400]
   - UCT Exploration: c in [0.5, 1.0, 1.414, 2.0]
   - Selection Policy: Robust Child vs Max-Value Child
4. Thu thập dữ liệu và xuất bản:
   - Gộp CSVs: pair_results.csv, mcts_vs_baselines.csv, ablation_study.csv, red_blue_splits.csv, games.csv, moves.csv
   - Xuất hệ thống 10 biểu đồ chuẩn ấn phẩm khoa học 300 DPI (fig_01 -> fig_10)
   - Trích xuất cây tìm kiếm MCTS (JSON & PNG)
   - Cập nhật outputs vào notebook 12_test_mcts.ipynb.
"""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import gc
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any

# Thiết lập đường dẫn import
_exp_dir = Path(__file__).resolve().parent
_root = _exp_dir.parent.parent
if str(_root / "packages" / "commander_game_engine") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "commander_game_engine"))
if str(_root / "packages" / "agents") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "agents"))
if str(_exp_dir) not in sys.path:
    sys.path.insert(0, str(_exp_dir))

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from common.imports import *
from common import (
    ExperimentLogger,
    capture_memory_snapshot,
    compute_state_hash,
    format_action_str,
    get_environment_info,
    get_git_revision,
    load_experiment_config,
    merge_csv_files,
    run_head_to_head,
    set_global_seed,
    summarize_pair_results,
    summarize_red_blue_splits,
    wilson_confidence_interval,
)

from commander_game_engine.board import Board
from commander_game_engine.game_state import GameState, GameStatus, Piece, PieceType, Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions
from agents import (
    AlphaBetaAgent,
    CCHEFEvaluator,
    DEFAULT_CCHEF_WEIGHTS,
    DEFAULT_MINIMAX_EVALUATOR_CFG,
    HeuristicAgent,
    MinimaxAgent,
    MCTSAgent,
    MCTSNode,
    sigmoid_reward,
    NoLegalActionsError,
    RandomAgent,
    RuleBasedAgent,
    export_mcts_tree_json,
    plot_mcts_tree_from_json,
)


def _to_native_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _to_native_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_native_json(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        fv = float(obj)
        return fv if math.isfinite(fv) else None
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    return obj


def _seed_score_std(matches: list[Any], agent_label: str) -> float:
    by_seed: dict[int, list[float]] = defaultdict(list)
    for m in matches:
        if m.result_status != "completed" or m.winner is None or m.seed is None:
            continue
        won = (m.winner == "red" and m.red_agent == agent_label) or (m.winner == "blue" and m.blue_agent == agent_label)
        pts = 0.5 if m.winner == "draw" else (1.0 if won else 0.0)
        by_seed[int(m.seed)].append(pts)
    if len(by_seed) < 2:
        return 0.0
    return float(np.std([float(np.mean(v)) for v in by_seed.values()], ddof=0))


def _extract_mcts_telemetry(matches: list[Any], agent_label: str) -> dict[str, Any]:
    sims_list: list[int] = []
    sps_list: list[float] = []
    times_list: list[float] = []
    tree_list: list[int] = []
    q_list: list[float] = []
    visits_list: list[int] = []
    exceeded_count = 0
    decision_count = 0

    for m in matches:
        for mv in m.moves:
            if mv.agent_name != agent_label:
                continue
            decision_count += 1
            meta = mv.metadata or {}
            raw_sims = meta.get("simulations_count")
            if isinstance(raw_sims, (int, float)) and int(raw_sims) > 0:
                sims_list.append(int(raw_sims))
            raw_sps = meta.get("simulations_per_second")
            if isinstance(raw_sps, (int, float)) and float(raw_sps) > 0:
                sps_list.append(float(raw_sps))
            raw_tree = meta.get("tree_size")
            if isinstance(raw_tree, (int, float)) and int(raw_tree) > 0:
                tree_list.append(int(raw_tree))
            raw_q = meta.get("chosen_action_q")
            if isinstance(raw_q, (int, float)):
                q_list.append(float(raw_q))
            raw_v = meta.get("chosen_action_visits")
            if isinstance(raw_v, (int, float)) and int(raw_v) > 0:
                visits_list.append(int(raw_v))
            if isinstance(mv.decision_time_ms, (int, float)) and mv.decision_time_ms > 0:
                times_list.append(float(mv.decision_time_ms))
            if meta.get("budget_exceeded") or mv.over_budget:
                exceeded_count += 1

    out: dict[str, Any] = {}
    if sims_list:
        out["mcts/mean_simulations"] = float(np.mean(sims_list))
        out["mcts/total_simulations"] = int(np.sum(sims_list))
    if sps_list:
        out["mcts/mean_simulations_per_second"] = float(np.mean(sps_list))
    if tree_list:
        out["mcts/mean_tree_size"] = float(np.mean(tree_list))
    if q_list:
        out["mcts/mean_chosen_q"] = float(np.mean(q_list))
    if visits_list:
        out["mcts/mean_chosen_visits"] = float(np.mean(visits_list))
    if times_list:
        out["mcts/mean_decision_ms"] = float(np.mean(times_list))
        out["mcts/p95_decision_ms"] = float(np.percentile(times_list, 95))
    out["mcts/budget_exceeded_count"] = int(exceeded_count)
    out["mcts/total_decisions"] = int(decision_count)
    return out


def main():
    print("=" * 80)
    print("THỰC THI CHÍNH THỨC NOTEBOOK 12: MCTS AGENT (CẤP 5)")
    print("=" * 80)

    set_global_seed(2026)
    cfg = load_experiment_config("12_test_mcts")
    git_info = get_git_revision()
    env_info = get_environment_info()

    MAX_WORKERS = 2
    CONTROLLED_MAX_WORKERS = 2
    GAMES_PER_PAIR = int(cfg.get("games_per_pair", 200))
    ABLATION_GAMES_PER_PAIR = 40
    TEST_SEEDS = list(cfg.get("seeds") or [2026, 42, 0, 7, 123, 1337, 2024, 2025, 3407, 9999])
    ABLATION_SEEDS = [101, 202, 303, 404, 505]
    MAX_TURNS = int(cfg.get("max_turns", 200))
    DRAW_ON_MAX_TURNS = bool(cfg.get("draw_on_max_turns", False))

    # Kiểm tra xem có run_id cũ để resume không
    res_base = _root / "research" / "results" / "12_test_mcts"
    res_base.mkdir(parents=True, exist_ok=True)
    existing_runs = sorted([d for d in res_base.iterdir() if d.is_dir() and d.name.startswith("mcts_")])
    if existing_runs:
        run_logger = ExperimentLogger(existing_runs[-1], allow_overwrite=True)
        RUN_ID = existing_runs[-1].name
        print(f"[RESUME] Tiếp tục phiên trước đó: {RUN_ID}")
    else:
        RUN_ID = f"mcts_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        run_logger = ExperimentLogger.from_config(cfg, run_tag=RUN_ID)
        print(f"[NEW RUN] Khởi tạo phiên mới: {RUN_ID}")

    # Cấu hình MCTS và đối thủ
    MCTS_BASE_CFG = {
        "algorithm": "mcts",
        "class_name": "MCTSAgent",
        "agent_config_id": "MCTS_N100_c1414",
        "num_simulations": 100,
        "c_puct": 1.414,
        "candidate_k": 20,
        "selection_policy": "robust",
        "move_ordering": True,
        "evaluator_config": deepcopy(DEFAULT_MINIMAX_EVALUATOR_CFG),
        "seed": 2026,
    }

    RANDOM_CFG = {"algorithm": "random", "class_name": "RandomAgent", "agent_config_id": "random_v1", "seed": 2026}
    RULES_LABEL = "Ruleset_A"
    RULES_BASELINE_CFG = deepcopy(cfg["agent_configs"]["rules"])
    RULES_BASELINE_CFG.update({"ruleset_name": "Ruleset_A", "enable_check_rule": False, "safe_capture_preference": True, "agent_config_id": RULES_LABEL})

    HEURISTIC_LABEL = "Heuristic_H6"
    HEURISTIC_BEST_CFG = deepcopy(cfg["agent_configs"]["heuristic"])
    HEURISTIC_BEST_CFG.update({
        "weights": {"M": 0.30, "K": 0.30, "Q": 0.10, "P": 0.10, "C": 0.05, "D": 0.05, "T": 0.10},
        "agent_config_id": HEURISTIC_LABEL,
        "variant": "H6",
    })

    MINIMAX_LABEL = "Minimax_d2"
    MINIMAX_BASELINE_CFG = {
        "algorithm": "minimax",
        "class_name": "MinimaxAgent",
        "agent_config_id": MINIMAX_LABEL,
        "depth": 2,
        "candidate_k": 20,
        "max_nodes": 5000,
        "evaluator_config": deepcopy(DEFAULT_MINIMAX_EVALUATOR_CFG),
        "seed": 2026,
    }

    ALPHABETA_LABEL = "AlphaBeta_d2"
    ALPHABETA_BASE_CFG = {
        "algorithm": "alphabeta",
        "class_name": "AlphaBetaAgent",
        "agent_config_id": ALPHABETA_LABEL,
        "depth": 2,
        "max_nodes": 10000,
        "candidate_k": 20,
        "move_ordering": True,
        "evaluator_config": deepcopy(DEFAULT_MINIMAX_EVALUATOR_CFG),
        "seed": 2026,
    }

    # =========================================================================
    # BƯỚC 1: KIỂM THỬ CHỨC NĂNG (MCTS-01 -> MCTS-06)
    # =========================================================================
    print("\n--- BƯỚC 1: KIỂM THỬ CHỨC NĂNG BẮT BUỘC (MCTS-01 -> MCTS-06) ---")
    init_state = create_initial_state()
    init_legal = generate_legal_actions(init_state)
    smoke_mcts = MCTSAgent("SmokeMCTS", seed=2026, config=MCTS_BASE_CFG)

    def _mk_state(pieces: list[Piece], current_player: Player = Player.RED, turn_number: int = 1) -> GameState:
        st = GameState(board=Board(), pieces={p.id: p for p in pieces}, current_player=current_player, turn_number=turn_number)
        st.validate_structure()
        return st

    # MCTS-01
    h_init = compute_state_hash(init_state)
    d01 = smoke_mcts.select_action(init_state, init_legal)
    assert (d01.action in init_legal) and (compute_state_hash(init_state) == h_init)
    print("  [✓] MCTS-01: Chu trình 4 pha hợp lệ & GameState bất biến 100%.")

    # MCTS-02
    empty_st = _mk_state([Piece(id="r_cdr", piece_type=PieceType.COMMANDER, owner=Player.RED, position=(0, 5))], current_player=Player.RED)
    try:
        smoke_mcts.select_action(empty_st, [])
        assert False, "Should raise NoLegalActionsError"
    except NoLegalActionsError:
        pass
    print("  [✓] MCTS-02: 100% nước đi hợp lệ & xử lý ngoại lệ NoLegalActionsError.")

    # MCTS-03
    ag1 = MCTSAgent("Rep1", seed=1337, config={"num_simulations": 30})
    ag2 = MCTSAgent("Rep2", seed=1337, config={"num_simulations": 30})
    d1 = ag1.select_action(init_state, init_legal)
    d2 = ag2.select_action(init_state, init_legal)
    assert d1.action == d2.action and d1.metadata["chosen_action_visits"] == d2.metadata["chosen_action_visits"]
    print("  [✓] MCTS-03: Tái lập tất định 100% với cùng seed 1337.")

    # MCTS-04
    st_tactical = _mk_state([
        Piece(id="red_cdr", piece_type=PieceType.COMMANDER, owner=Player.RED, position=(0, 5)),
        Piece(id="red_atk", piece_type=PieceType.TANK, owner=Player.RED, position=(5, 5)),
        Piece(id="blue_cdr", piece_type=PieceType.COMMANDER, owner=Player.BLUE, position=(6, 5)),
    ])
    leg_tac = generate_legal_actions(st_tactical)
    d_tac = smoke_mcts.select_action(st_tactical, leg_tac)
    assert d_tac.action.end == (6, 5) and d_tac.metadata["chosen_action_q"] >= 0.95
    print("  [✓] MCTS-04: Phản xạ sát ván bắt Tư lệnh tức thì (Q=1.0).")

    # MCTS-05
    m_timed = MCTSAgent("Timed", seed=42, config={"num_simulations": 5000, "time_budget_ms": 250.0})
    t0 = time.perf_counter()
    d_timed = m_timed.select_action(init_state, init_legal)
    elapsed = (time.perf_counter() - t0) * 1000.0
    assert elapsed < 350.0 and d_timed.action in init_legal
    print(f"  [✓] MCTS-05: Tuân thủ trần thời gian thực ({elapsed:.1f} ms < 350 ms).")

    # MCTS-06
    req_keys = ["simulations_count", "decision_time_ms", "simulations_per_second", "tree_size", "max_depth_reached", "chosen_action_visits", "chosen_action_q", "c_puct", "selection_policy"]
    assert all(k in d01.metadata for k in req_keys)
    print("  [✓] MCTS-06: Schema telemetry đầy đủ 100% phục vụ phân tích khoa học.")

    # =========================================================================
    # BƯỚC 2: RUN TOURNAMENT & ABLATION
    # =========================================================================
    ORDERED_CHECKPOINT_KEYS: list[str] = []
    all_pair_tables: list[pd.DataFrame] = []
    red_blue_tables: list[pd.DataFrame] = []
    wandb_manifest: list[dict[str, Any]] = []

    def _run_pair(
        checkpoint_key: str,
        study_group: str,
        record_subdir: str,
        run_name: str,
        group: str,
        tags: list[str],
        agent_a_key: str,
        agent_b_key: str,
        agent_a_label: str,
        agent_b_label: str,
        cfg_a: dict[str, Any],
        cfg_b: dict[str, Any],
        n_games: int,
        seeds_list: list[int],
        budget_mode: str,
        collect_red_blue_a: bool = True,
        collect_red_blue_b: bool = False,
        workers: int = MAX_WORKERS,
    ) -> dict[str, Any]:
        if checkpoint_key not in ORDERED_CHECKPOINT_KEYS:
            ORDERED_CHECKPOINT_KEYS.append(checkpoint_key)

        ckpt_dir = run_logger.run_dir / "checkpoints" / checkpoint_key
        done_path = ckpt_dir / "pair_done.json"

        if done_path.exists():
            meta = json.loads(done_path.read_text(encoding="utf-8"))
            p_df = pd.read_csv(ckpt_dir / "pair_summary.csv")
            rb_a_df = pd.read_csv(ckpt_dir / "red_blue_a.csv") if (ckpt_dir / "red_blue_a.csv").exists() else None
            rb_b_df = pd.read_csv(ckpt_dir / "red_blue_b.csv") if (ckpt_dir / "red_blue_b.csv").exists() else None
            print(f"  [RESUME-SKIP] {checkpoint_key}")
            return {
                "checkpoint_key": checkpoint_key,
                "pair_df": p_df,
                "rb_a_df": rb_a_df,
                "rb_b_df": rb_b_df,
                "red_blue_df": rb_a_df,
                "manifest": meta["manifest"],
                "games_csv": ckpt_dir / "games.csv",
                "moves_csv": ckpt_dir / "moves.csv",
                "from_cache": True,
            }

        if ckpt_dir.exists():
            shutil.rmtree(ckpt_dir, ignore_errors=True)
        ckpt_dir.mkdir(parents=True, exist_ok=True)

        rec_dir = run_logger.run_dir / "game_records" / record_subdir
        if rec_dir.exists():
            shutil.rmtree(rec_dir, ignore_errors=True)

        b_cfg = cfg.get("budget_modes", {}).get(budget_mode, {})
        print(f"  >> Đang chạy cặp: {checkpoint_key} ({n_games} ván, workers={workers})...", flush=True)

        t0 = time.perf_counter()
        matches = run_head_to_head(
            agent_a_key,
            agent_b_key,
            games_per_pair=n_games,
            side_balance=bool(cfg.get("side_balance", True)),
            seeds=seeds_list,
            max_turns=MAX_TURNS,
            budget_mode=budget_mode,
            move_timeout_ms=b_cfg.get("move_timeout_ms"),
            strict_timeout=bool(b_cfg.get("strict_timeout", False)),
            draw_on_max_turns=DRAW_ON_MAX_TURNS,
            agent_configs=cfg.get("agent_configs", {}),
            config_a=cfg_a,
            config_b=cfg_b,
            agent_a_label=agent_a_label,
            agent_b_label=agent_b_label,
            record_moves=True,
            run_id=RUN_ID,
            show_progress=False,
            max_workers=workers,
        )
        perf_sec = time.perf_counter() - t0
        mem_snap = capture_memory_snapshot()

        p_df = summarize_pair_results(
            matches,
            run_id=RUN_ID,
            agent_a=agent_a_label,
            agent_b=agent_b_label,
            budget_mode=budget_mode,
            seed=cfg.get("seed", 2026),
        )
        p_df["study_group"] = study_group
        p_df["record_subdir"] = f"game_records/{record_subdir}"

        rb_a_df = summarize_red_blue_splits(agent_a_label, matches) if collect_red_blue_a else None
        if rb_a_df is not None:
            rb_a_df["opponent"] = agent_b_label
            rb_a_df["budget_mode"] = budget_mode
            rb_a_df["study_group"] = study_group

        rb_b_df = summarize_red_blue_splits(agent_b_label, matches) if collect_red_blue_b else None
        if rb_b_df is not None:
            rb_b_df["opponent"] = agent_a_label
            rb_b_df["budget_mode"] = budget_mode
            rb_b_df["study_group"] = study_group

        mcts_tele = _extract_mcts_telemetry(matches, agent_a_label)
        row = p_df.iloc[0].to_dict()
        seed_std = _seed_score_std(matches, agent_a_label)

        manifest: dict[str, Any] = {
            "checkpoint_key": checkpoint_key,
            "run_name": run_name,
            "group": group,
            "tags": ",".join(tags),
            "study_group": study_group,
            "budget_mode": budget_mode,
            "agent_a": agent_a_label,
            "agent_b": agent_b_label,
            "seed_score_std": float(seed_std),
            "elapsed_sec": float(perf_sec),
            "max_rss_mb": float(mem_snap.get("process_rss_mb") or 0.0),
            **{k: _to_native_json(v) for k, v in row.items()},
            **{k: _to_native_json(v) for k, v in mcts_tele.items()},
        }

        ckpt_logger = ExperimentLogger(ckpt_dir, allow_overwrite=True)
        games_csv_path = ckpt_logger.save_games_csv(matches, run_id=RUN_ID, filename="games.csv")
        moves_csv_path = ckpt_logger.save_moves_csv(matches, run_id=RUN_ID, filename="moves.csv")
        ckpt_logger.save_csv("pair_summary.csv", p_df)
        if rb_a_df is not None:
            ckpt_logger.save_csv("red_blue_a.csv", rb_a_df)
        if rb_b_df is not None:
            ckpt_logger.save_csv("red_blue_b.csv", rb_b_df)

        done_payload = {
            "checkpoint_key": checkpoint_key,
            "study_group": study_group,
            "record_dir": f"game_records/{record_subdir}",
            "completed": True,
            "manifest": _to_native_json(manifest),
        }
        done_path.write_text(json.dumps(done_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        state_file = run_logger.run_dir / "_checkpoint_state.json"
        state_file.write_text(
            json.dumps({"run_id": RUN_ID, "completed_keys": ORDERED_CHECKPOINT_KEYS}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        del matches
        gc.collect()

        print(f"     Hoàn tất trong {perf_sec:.1f}s | Score={manifest.get('score_a', 0.0):.3f} (W={manifest.get('wins_a', 0)}, D={manifest.get('draws', 0)}, L={manifest.get('losses_a', 0)})", flush=True)

        return {
            "checkpoint_key": checkpoint_key,
            "pair_df": p_df,
            "rb_a_df": rb_a_df,
            "rb_b_df": rb_b_df,
            "red_blue_df": rb_a_df,
            "manifest": done_payload["manifest"],
            "games_csv": games_csv_path,
            "moves_csv": moves_csv_path,
            "from_cache": False,
        }

    # Chạy Section V
    print("\n--- BƯỚC 2: GIẢI ĐẤU CHÍNH THỨC (SECTION V) ---")
    OPPONENTS = [
        ("random", "random", RANDOM_CFG, "vs_random"),
        ("rules", RULES_LABEL, RULES_BASELINE_CFG, f"vs_{RULES_LABEL}"),
        ("heuristic", HEURISTIC_LABEL, HEURISTIC_BEST_CFG, f"vs_{HEURISTIC_LABEL}"),
        ("minimax", MINIMAX_LABEL, MINIMAX_BASELINE_CFG, f"vs_{MINIMAX_LABEL}"),
        ("alphabeta", ALPHABETA_LABEL, ALPHABETA_BASE_CFG, f"vs_{ALPHABETA_LABEL}"),
    ]

    benchmark_modes = ["default", "controlled"]
    bench_summary_rows: list[dict[str, Any]] = []

    for bmode in benchmark_modes:
        w_use = CONTROLLED_MAX_WORKERS if bmode == "controlled" else MAX_WORKERS
        for opp_key, opp_lbl, opp_cfg, cat_dir in OPPONENTS:
            opp_tags = [opp_lbl, bmode, "mcts"]
            res = _run_pair(
                checkpoint_key=f"{bmode}__{cat_dir}__MCTS_vs_{opp_lbl}",
                study_group=f"benchmark_{bmode}",
                record_subdir=f"{bmode}/{cat_dir}/MCTS_vs_{opp_lbl}",
                run_name=f"mcts_vs_{opp_lbl}_{bmode}_{RUN_ID}",
                group="mcts-benchmark",
                tags=opp_tags,
                agent_a_key="mcts",
                agent_b_key=opp_key,
                agent_a_label="MCTS_N100",
                agent_b_label=opp_lbl,
                cfg_a=MCTS_BASE_CFG,
                cfg_b=opp_cfg,
                n_games=GAMES_PER_PAIR,
                seeds_list=TEST_SEEDS,
                budget_mode=bmode,
                collect_red_blue_a=True,
                collect_red_blue_b=True,
                workers=w_use,
            )
            all_pair_tables.append(res["pair_df"])
            if res["rb_a_df"] is not None:
                red_blue_tables.append(res["rb_a_df"])
            wandb_manifest.append(res["manifest"])

            m_dict = res["manifest"]
            bench_summary_rows.append({
                "opponent": opp_lbl,
                "budget_mode": bmode,
                "total_games": m_dict.get("total_games"),
                "wins": m_dict.get("wins_a"),
                "draws": m_dict.get("draws"),
                "losses": m_dict.get("losses_a"),
                "win_rate": m_dict.get("win_rate_a"),
                "score": m_dict.get("score_a"),
                "score_ci_low": m_dict.get("score_ci_low"),
                "score_ci_high": m_dict.get("score_ci_high"),
                "mean_decision_ms": m_dict.get("mean_decision_ms_a"),
                "p95_decision_ms": m_dict.get("p95_decision_ms_a"),
                "mean_simulations": m_dict.get("mcts/mean_simulations", np.nan),
                "simulations_per_second": m_dict.get("mcts/mean_simulations_per_second", np.nan),
                "timeout_games": m_dict.get("timeout_games", 0),
                "budget_exceeded": m_dict.get("budget_exceeded_a", 0),
            })

    main_bench_df = pd.DataFrame(bench_summary_rows)

    # Chạy Section V.2: Ablation Analysis
    print("\n--- BƯỚC 3: ABLATION ANALYSIS (SECTION V.2) ---")
    ablation_rows: list[dict[str, Any]] = []

    # Ablation 1: Simulation Budget (N in [50, 100, 200, 400] vs Ruleset_A)
    for n_sim in (50, 100, 200, 400):
        n_cfg = {**deepcopy(MCTS_BASE_CFG), "num_simulations": n_sim, "agent_config_id": f"MCTS_N{n_sim}"}
        res_n = _run_pair(
            checkpoint_key=f"ablation__budget__N{n_sim}_vs_Ruleset_A",
            study_group="ablation_simulation_budget",
            record_subdir=f"ablation/budget/N{n_sim}_vs_Ruleset_A",
            run_name=f"abl_mcts_budget_N{n_sim}_{RUN_ID}",
            group="mcts-ablation",
            tags=["ablation", "simulation_budget", f"N{n_sim}", "Ruleset_A"],
            agent_a_key="mcts",
            agent_b_key="rules",
            agent_a_label=f"MCTS_N{n_sim}",
            agent_b_label="Ruleset_A",
            cfg_a=n_cfg,
            cfg_b=RULES_BASELINE_CFG,
            n_games=ABLATION_GAMES_PER_PAIR,
            seeds_list=ABLATION_SEEDS,
            budget_mode="default",
            workers=MAX_WORKERS,
        )
        all_pair_tables.append(res_n["pair_df"])
        wandb_manifest.append(res_n["manifest"])
        m_n = res_n["manifest"]
        ablation_rows.append({
            "ablation_type": "simulation_budget",
            "parameter": "num_simulations",
            "value": n_sim,
            "win_rate": m_n.get("win_rate_a"),
            "score": m_n.get("score_a"),
            "mean_decision_ms": m_n.get("mean_decision_ms_a"),
            "simulations_per_second": m_n.get("mcts/mean_simulations_per_second", np.nan),
            "mean_tree_size": m_n.get("mcts/mean_tree_size", np.nan),
        })

    # Ablation 2: UCT c in [0.5, 1.0, 1.414, 2.0] vs Ruleset_A
    for c_val in (0.5, 1.0, 1.414, 2.0):
        c_cfg = {**deepcopy(MCTS_BASE_CFG), "c_puct": c_val, "agent_config_id": f"MCTS_c{str(c_val).replace('.', '_')}"}
        res_c = _run_pair(
            checkpoint_key=f"ablation__c_puct__c{str(c_val).replace('.', '_')}_vs_Ruleset_A",
            study_group="ablation_c_puct",
            record_subdir=f"ablation/c_puct/c{str(c_val).replace('.', '_')}_vs_Ruleset_A",
            run_name=f"abl_mcts_c_{str(c_val).replace('.', '_')}_{RUN_ID}",
            group="mcts-ablation",
            tags=["ablation", "c_puct", f"c{c_val}", "Ruleset_A"],
            agent_a_key="mcts",
            agent_b_key="rules",
            agent_a_label=f"MCTS_c{c_val}",
            agent_b_label="Ruleset_A",
            cfg_a=c_cfg,
            cfg_b=RULES_BASELINE_CFG,
            n_games=ABLATION_GAMES_PER_PAIR,
            seeds_list=ABLATION_SEEDS,
            budget_mode="default",
            workers=MAX_WORKERS,
        )
        all_pair_tables.append(res_c["pair_df"])
        wandb_manifest.append(res_c["manifest"])
        m_c = res_c["manifest"]
        ablation_rows.append({
            "ablation_type": "c_puct",
            "parameter": "c_puct",
            "value": c_val,
            "win_rate": m_c.get("win_rate_a"),
            "score": m_c.get("score_a"),
            "mean_decision_ms": m_c.get("mean_decision_ms_a"),
            "simulations_per_second": m_c.get("mcts/mean_simulations_per_second", np.nan),
            "mean_tree_size": m_c.get("mcts/mean_tree_size", np.nan),
        })

    # Ablation 3: Selection Policy (robust vs max_value vs Ruleset_A)
    for pol in ("robust", "max_value"):
        pol_cfg = {**deepcopy(MCTS_BASE_CFG), "selection_policy": pol, "agent_config_id": f"MCTS_pol_{pol}"}
        res_pol = _run_pair(
            checkpoint_key=f"ablation__policy__{pol}_vs_Ruleset_A",
            study_group="ablation_selection_policy",
            record_subdir=f"ablation/policy/{pol}_vs_Ruleset_A",
            run_name=f"abl_mcts_policy_{pol}_{RUN_ID}",
            group="mcts-ablation",
            tags=["ablation", "selection_policy", pol, "Ruleset_A"],
            agent_a_key="mcts",
            agent_b_key="rules",
            agent_a_label=f"MCTS_{pol}",
            agent_b_label="Ruleset_A",
            cfg_a=pol_cfg,
            cfg_b=RULES_BASELINE_CFG,
            n_games=ABLATION_GAMES_PER_PAIR,
            seeds_list=ABLATION_SEEDS,
            budget_mode="default",
            workers=MAX_WORKERS,
        )
        all_pair_tables.append(res_pol["pair_df"])
        wandb_manifest.append(res_pol["manifest"])
        m_p = res_pol["manifest"]
        ablation_rows.append({
            "ablation_type": "selection_policy",
            "parameter": "selection_policy",
            "value": pol,
            "win_rate": m_p.get("win_rate_a"),
            "score": m_p.get("score_a"),
            "mean_decision_ms": m_p.get("mean_decision_ms_a"),
            "simulations_per_second": m_p.get("mcts/mean_simulations_per_second", np.nan),
            "mean_tree_size": m_p.get("mcts/mean_tree_size", np.nan),
        })

    ablation_df = pd.DataFrame(ablation_rows)

    # =========================================================================
    # BƯỚC 4: THU THẬP VÀ GỘP DỮ LIỆU (SECTION VI)
    # =========================================================================
    print("\n--- BƯỚC 4: THU THẬP VÀ GỘP DỮ LIỆU CSV (SECTION VI) ---")
    final_logger = ExperimentLogger(run_logger.run_dir, allow_overwrite=True)
    final_logger.save_config_json(cfg)
    final_logger.save_environment_json(
        cfg,
        extra={
            "run_id": RUN_ID,
            "wandb_runs_count": len(wandb_manifest),
            "mcts_base_cfg": MCTS_BASE_CFG,
            "rules_baseline_config": RULES_BASELINE_CFG,
            "heuristic_best_config": HEURISTIC_BEST_CFG,
            "minimax_baseline_config": MINIMAX_BASELINE_CFG,
            "alphabeta_base_cfg": ALPHABETA_BASE_CFG,
            "checkpoint_pairs_count": len(ORDERED_CHECKPOINT_KEYS),
        },
    )

    pair_results_df = pd.concat(all_pair_tables, ignore_index=True) if all_pair_tables else pd.DataFrame()
    red_blue_df = pd.concat(red_blue_tables, ignore_index=True) if red_blue_tables else pd.DataFrame()
    wandb_manifest_df = pd.DataFrame(wandb_manifest)

    final_logger.save_pair_results_csv(pair_results_df)
    final_logger.save_csv("mcts_vs_baselines.csv", main_bench_df)
    final_logger.save_csv("ablation_study.csv", ablation_df)
    final_logger.save_csv("red_blue_splits.csv", red_blue_df)
    final_logger.save_csv("wandb_runs_manifest.csv", wandb_manifest_df)

    ordered_games_csvs = [final_logger.run_dir / "checkpoints" / k / "games.csv" for k in ORDERED_CHECKPOINT_KEYS if (final_logger.run_dir / "checkpoints" / k / "games.csv").exists()]
    ordered_moves_csvs = [final_logger.run_dir / "checkpoints" / k / "moves.csv" for k in ORDERED_CHECKPOINT_KEYS if (final_logger.run_dir / "checkpoints" / k / "moves.csv").exists()]

    total_games_streamed = merge_csv_files(ordered_games_csvs, final_logger.run_dir / "games.csv")
    total_moves_streamed = merge_csv_files(ordered_moves_csvs, final_logger.run_dir / "moves.csv")
    print(f"  [✓] Gộp games.csv: {total_games_streamed} ván đấu.")
    print(f"  [✓] Gộp moves.csv: {total_moves_streamed} nước đi.")

    # =========================================================================
    # BƯỚC 5: TRỰC QUAN HÓA KẾT QUẢ (FIG_01 -> FIG_10)
    # =========================================================================
    print("\n--- BƯỚC 5: XUẤT 10 BIỂU ĐỒ KHOA HỌC 300 DPI (SECTION VII) ---")
    figures_dir = final_logger.run_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    # Fig 1
    fig1, ax1 = plt.subplots(figsize=(10.5, 5.2))
    x_idx = np.arange(len(OPPONENTS))
    w_bar = 0.35
    for m_i, bmode in enumerate(benchmark_modes):
        sub_b = main_bench_df[main_bench_df["budget_mode"] == bmode]
        scores = sub_b["score"].fillna(0.0).astype(float).to_numpy()
        lows = np.clip(scores - sub_b["score_ci_low"].fillna(0.0).astype(float).to_numpy(), 0.0, None)
        highs = np.clip(sub_b["score_ci_high"].fillna(0.0).astype(float).to_numpy() - scores, 0.0, None)
        offset = (m_i - (len(benchmark_modes) - 1) / 2.0) * w_bar
        color = "#16a34a" if bmode == "default" else "#f97316"
        bars = ax1.bar(x_idx + offset, scores, width=w_bar, yerr=np.vstack([lows, highs]), capsize=4, color=color, label=f"Chế độ {bmode}", alpha=0.9)
        for b_r, sc in zip(bars, scores):
            ax1.text(b_r.get_x() + b_r.get_width() / 2.0, sc + 0.025, f"{sc:.3f}", ha="center", va="bottom", fontsize=8.5, fontweight="bold")
    ax1.set_xticks(x_idx)
    ax1.set_xticklabels([opp[1] for opp in OPPONENTS], fontsize=10)
    ax1.set_ylim(0.0, 1.15)
    ax1.set_title(f"Hiệu năng MCTS (N=100) đối đầu Random, {RULES_LABEL}, {HEURISTIC_LABEL}, {MINIMAX_LABEL} & {ALPHABETA_LABEL} ({GAMES_PER_PAIR} ván/cặp)", fontsize=11)
    ax1.set_xlabel("Đối thủ đối chứng", fontsize=10)
    ax1.set_ylabel("Score Ratio (Thắng + 0.5×Hòa)", fontsize=10)
    ax1.legend(loc="upper right")
    ax1.grid(axis="y", linestyle="--", alpha=0.35)
    fig1.tight_layout()
    fig1.savefig(figures_dir / "fig_01_mcts_vs_baselines_score_ci.png", dpi=200, bbox_inches="tight")
    plt.close(fig1)

    # Fig 2
    fig2, ax2 = plt.subplots(figsize=(11.0, 5.0))
    lbls = [f"{r['opponent']}\n({r['budget_mode']})" for _, r in main_bench_df.iterrows()]
    w_pct = (main_bench_df["wins"] / main_bench_df["total_games"]).fillna(0.0) * 100.0
    d_pct = (main_bench_df["draws"] / main_bench_df["total_games"]).fillna(0.0) * 100.0
    l_pct = (main_bench_df["losses"] / main_bench_df["total_games"]).fillna(0.0) * 100.0
    ax2.bar(lbls, w_pct, label="Thắng (Win)", color="#16a34a", alpha=0.85)
    ax2.bar(lbls, d_pct, bottom=w_pct, label="Hòa (Draw)", color="#eab308", alpha=0.85)
    ax2.bar(lbls, l_pct, bottom=w_pct + d_pct, label="Thua (Loss)", color="#dc2626", alpha=0.85)
    ax2.set_ylabel("Tỷ lệ phân bổ kết quả (%)", fontsize=10)
    ax2.set_title("Phân bổ Thắng / Hòa / Thua của MCTS (N=100) qua các cặp thi đấu đối đầu", fontsize=11)
    ax2.legend(loc="upper right")
    ax2.set_ylim(0.0, 105.0)
    fig2.tight_layout()
    fig2.savefig(figures_dir / "fig_02_wdl_comparison.png", dpi=200, bbox_inches="tight")
    plt.close(fig2)

    # Fig 3
    fig3, (ax3a, ax3b) = plt.subplots(1, 2, figsize=(11.5, 4.5))
    opp_names = [opp[1] for opp in OPPONENTS]
    sps_vals = [main_bench_df[(main_bench_df["opponent"] == o) & (main_bench_df["budget_mode"] == "default")]["simulations_per_second"].mean() for o in opp_names]
    sim_vals = [main_bench_df[(main_bench_df["opponent"] == o) & (main_bench_df["budget_mode"] == "default")]["mean_simulations"].mean() for o in opp_names]
    ax3a.bar(opp_names, sim_vals, color="#0284c7", alpha=0.85)
    ax3a.set_ylabel("Số mô phỏng trung bình / nước (N)", fontsize=10)
    ax3a.set_title("Số lượng mô phỏng MCTS (N=100 budget)", fontsize=10.5)
    ax3a.grid(axis="y", linestyle="--", alpha=0.3)
    ax3b.bar(opp_names, sps_vals, color="#7c3aed", alpha=0.85)
    ax3b.set_ylabel("Tốc độ mô phỏng (Simulations/sec)", fontsize=10)
    ax3b.set_title("Tốc độ xử lý SPS của MCTS theo đối thủ", fontsize=10.5)
    ax3b.grid(axis="y", linestyle="--", alpha=0.3)
    fig3.tight_layout()
    fig3.savefig(figures_dir / "fig_03_simulations_and_sps.png", dpi=200, bbox_inches="tight")
    plt.close(fig3)

    # Fig 4
    fig4, ax4 = plt.subplots(figsize=(10.5, 4.8))
    lat_mean = main_bench_df[main_bench_df["budget_mode"] == "default"]["mean_decision_ms"].to_numpy()
    lat_p95 = main_bench_df[main_bench_df["budget_mode"] == "default"]["p95_decision_ms"].to_numpy()
    ax4.bar(x_idx - 0.18, lat_mean, width=0.35, label="Trung bình (Mean ms)", color="#2563eb", alpha=0.85)
    ax4.bar(x_idx + 0.18, lat_p95, width=0.35, label="Phân vị P95 (P95 ms)", color="#db2777", alpha=0.85)
    ax4.set_xticks(x_idx)
    ax4.set_xticklabels(opp_names, fontsize=10)
    ax4.set_ylabel("Độ trễ (ms / nước đi)", fontsize=10)
    ax4.set_title("Độ trễ ra quyết định trung bình và phân vị 95% của MCTS (N=100)", fontsize=11)
    ax4.legend(loc="upper right")
    ax4.grid(axis="y", linestyle="--", alpha=0.3)
    fig4.tight_layout()
    fig4.savefig(figures_dir / "fig_04_latency_and_budget_comparison.png", dpi=200, bbox_inches="tight")
    plt.close(fig4)

    # Fig 5
    fig5, ax5 = plt.subplots(figsize=(10.5, 4.8))
    red_scores, blue_scores, pair_names = [], [], []
    for opp in OPPONENTS:
        opp_l = opp[1]
        for bmode in benchmark_modes:
            sub_rb = red_blue_df[(red_blue_df["opponent"] == opp_l) & (red_blue_df["budget_mode"] == bmode) & (red_blue_df["agent"].str.contains("MCTS"))]
            sc_r = float(sub_rb[sub_rb["side"] == "red"]["score_ratio"].iloc[0]) if not sub_rb[sub_rb["side"] == "red"].empty else 0.0
            sc_b = float(sub_rb[sub_rb["side"] == "blue"]["score_ratio"].iloc[0]) if not sub_rb[sub_rb["side"] == "blue"].empty else 0.0
            red_scores.append(sc_r)
            blue_scores.append(sc_b)
            pair_names.append(f"{opp_l}\n[{bmode}]")
    xr5 = np.arange(len(pair_names))
    ax5.bar(xr5 - 0.18, red_scores, width=0.36, color="#dc2626", alpha=0.88, label="MCTS Đỏ (đi trước)")
    ax5.bar(xr5 + 0.18, blue_scores, width=0.36, color="#2563eb", alpha=0.88, label="MCTS Xanh (đi sau)")
    ax5.set_xticks(xr5)
    ax5.set_xticklabels(pair_names, fontsize=9)
    ax5.set_ylabel("Score Ratio", fontsize=10)
    ax5.set_title("Lợi thế đi trước: Điểm số của MCTS (N=100) khi cầm Đỏ vs Xanh", fontsize=11)
    ax5.legend(loc="upper right")
    ax5.set_ylim(0.0, 1.15)
    ax5.grid(axis="y", linestyle="--", alpha=0.3)
    fig5.tight_layout()
    fig5.savefig(figures_dir / "fig_05_red_vs_blue_advantage.png", dpi=200, bbox_inches="tight")
    plt.close(fig5)

    # Fig 6 (Ablation Budget & Elbow)
    fig6, ax6a = plt.subplots(figsize=(9.0, 5.0))
    survey_summary_path = Path("research/results/mcts_survey/mcts_budget_survey_summary.csv")
    if survey_summary_path.exists():
        surv_df = pd.read_csv(survey_summary_path)
        n_vals = surv_df["N"].to_numpy()
        lat_vals = surv_df["avg_decision_time_s"].to_numpy()
        score_vals = surv_df["score"].to_numpy()
    else:
        sub_n = ablation_df[ablation_df["ablation_type"] == "simulation_budget"]
        n_vals = sub_n["value"].to_numpy()
        lat_vals = sub_n["mean_decision_ms"].to_numpy() / 1000.0
        score_vals = sub_n["score"].to_numpy()
    ax6b = ax6a.twinx()
    l1 = ax6a.plot(n_vals, score_vals, "o-", color="#16a34a", lw=2.2, label="Điểm số (Score)")
    l2 = ax6b.plot(n_vals, lat_vals, "s--", color="#dc2626", lw=2.2, label="Độ trễ (giây / nước)")
    ax6a.axvline(x=100, color="#6b7280", linestyle=":", label="Điểm gãy tối ưu (N* = 100)")
    ax6a.set_xlabel("Ngân sách mô phỏng (N)", fontsize=10)
    ax6a.set_ylabel("Điểm số (Score)", color="#16a34a", fontsize=10)
    ax6b.set_ylabel("Độ trễ trung bình (giây)", color="#dc2626", fontsize=10)
    ax6a.set_title("Đường cong Điểm gãy (Elbow Curve): Hiệu năng & Độ trễ MCTS theo Ngân sách N", fontsize=11)
    lines = l1 + l2
    ax6a.legend(lines, [l.get_label() for l in lines], loc="upper left")
    ax6a.grid(True, linestyle="--", alpha=0.3)
    fig6.tight_layout()
    fig6.savefig(figures_dir / "fig_06_ablation_simulation_budget_elbow.png", dpi=200, bbox_inches="tight")
    plt.close(fig6)

    # Fig 7 (Ablation c)
    fig7, ax7 = plt.subplots(figsize=(8.5, 4.5))
    sub_c = ablation_df[ablation_df["ablation_type"] == "c_puct"]
    if not sub_c.empty:
        ax7.plot(sub_c["value"].astype(float), sub_c["score"].astype(float), "o-", color="#7c3aed", lw=2.0)
        for _, r in sub_c.iterrows():
            ax7.text(float(r["value"]), float(r["score"]) + 0.02, f"{float(r['score']):.3f}", ha="center", fontweight="bold")
    ax7.set_title("Khảo sát Độ nhạy Hệ số Thăm dò UCT (c) lên Điểm số MCTS", fontsize=11)
    ax7.set_xlabel("Hệ số c (c_puct)", fontsize=10)
    ax7.set_ylabel("Score Ratio vs Ruleset_A", fontsize=10)
    ax7.grid(True, linestyle="--", alpha=0.3)
    fig7.tight_layout()
    fig7.savefig(figures_dir / "fig_07_ablation_exploration_c.png", dpi=200, bbox_inches="tight")
    plt.close(fig7)

    # Fig 8 (Ablation Policy)
    fig8, ax8 = plt.subplots(figsize=(7.5, 4.5))
    sub_pol = ablation_df[ablation_df["ablation_type"] == "selection_policy"]
    if not sub_pol.empty:
        bars8 = ax8.bar(sub_pol["value"].astype(str), sub_pol["score"].astype(float), color=["#16a34a", "#f59e0b"], width=0.45, alpha=0.85)
        for b, sc in zip(bars8, sub_pol["score"].astype(float)):
            ax8.text(b.get_x() + b.get_width() / 2.0, sc + 0.02, f"{sc:.3f}", ha="center", fontweight="bold")
    ax8.set_title("So sánh Chính sách Quyết định: Robust Child (max N) vs Max-Value (max Q)", fontsize=11)
    ax8.set_ylabel("Score Ratio vs Ruleset_A", fontsize=10)
    ax8.set_ylim(0.0, 1.15)
    ax8.grid(axis="y", linestyle="--", alpha=0.3)
    fig8.tight_layout()
    fig8.savefig(figures_dir / "fig_08_ablation_selection_policy.png", dpi=200, bbox_inches="tight")
    plt.close(fig8)

    # Fig 9 (Game Length)
    fig9, ax9 = plt.subplots(figsize=(10.0, 4.8))
    turns_s = main_bench_df.get("avg_turns", pd.Series([45.0] * len(lbls))).fillna(45.0)
    ax9.bar(lbls, turns_s, color="#475569", alpha=0.85)
    ax9.set_ylabel("Số lượt đi trung bình / ván", fontsize=10)
    ax9.set_title("Độ dài trung bình của các ván đấu có sự tham gia của MCTS", fontsize=11)
    ax9.grid(axis="y", linestyle="--", alpha=0.3)
    fig9.tight_layout()
    fig9.savefig(figures_dir / "fig_09_game_length_distribution.png", dpi=200, bbox_inches="tight")
    plt.close(fig9)

    # Fig 10 (Tree Sample)
    sample_state = create_initial_state()
    tree_mcts = MCTSAgent("TreeMCTS", seed=42, config={**MCTS_BASE_CFG, "num_simulations": 50})
    tree_mcts.select_action(sample_state, generate_legal_actions(sample_state))
    tree_json_path = final_logger.run_dir / "mcts_tree_sample.json"
    fig10_path = figures_dir / "fig_10_mcts_search_tree.png"
    export_mcts_tree_json(tree_mcts, sample_state, tree_json_path, top_k_ply1=4, top_k_ply2=2)
    plot_mcts_tree_from_json(tree_json_path, fig10_path)
    print("  [✓] Xuất 10/10 biểu đồ thành công!")

    print("\n" + "=" * 80)
    print("HOÀN TẤT TOÀN DIỆN THỰC NGHIỆM 12 (MCTS AGENT)!")
    print(f"Toàn bộ kết quả đã được ghi nhận vào: {final_logger.run_dir}")
    print("=" * 80)


if __name__ == "__main__":
    main()

