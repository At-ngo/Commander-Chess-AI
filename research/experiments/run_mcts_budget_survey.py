# research/experiments/run_mcts_budget_survey.py
"""Khảo sát độc lập: Quét ngân sách mô phỏng N của MCTSAgent vs Heuristic_H6.

Mục tiêu:
- Đo lường thực nghiệm tỷ lệ thắng (Win Rate) và độ trễ quyết định theo các mức N cấp số nhân.
- Xác định 'Điểm gãy' (Elbow Point / Diminishing Returns) nơi đường cong Win Rate bắt đầu bão hòa.
- Lưu trữ kết quả riêng biệt vào `research/results/mcts_survey/`.
"""

from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

# Đảm bảo import đúng packages và research/experiments
_cwd = Path(__file__).resolve().parent
_root = _cwd.parent.parent
if str(_root / "packages" / "commander_game_engine") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "commander_game_engine"))
if str(_root / "packages" / "agents") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "agents"))
if str(_cwd) not in sys.path:
    sys.path.insert(0, str(_cwd))

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from common.tournament import run_head_to_head
from agents.minimax_agent import DEFAULT_MINIMAX_EVALUATOR_CFG


def _side_str(val: Any) -> str:
    if val is None:
        return ""
    if hasattr(val, "value"):
        return str(val.value).upper()
    return str(val).upper()


def _plot_elbow_curve(summary_rows: list[dict[str, Any]], out_path: Path) -> None:
    if len(summary_rows) < 2:
        return
    df = pd.DataFrame(summary_rows)
    fig, ax1 = plt.subplots(figsize=(8, 5), dpi=200)

    color_score = "#1f77b4"
    color_time = "#d62728"

    x = df["N"].tolist()
    y_score = df["score"].tolist()
    y_time = df["avg_decision_time_s"].tolist()

    ax1.set_xlabel("Số lượt mô phỏng (N) [Thang log]", fontsize=12, fontweight="bold")
    ax1.set_ylabel("Tỷ lệ điểm số / Thắng (Score Ratio)", color=color_score, fontsize=12, fontweight="bold")
    line1 = ax1.plot(x, y_score, marker="o", linewidth=2.5, markersize=8, color=color_score, label="Score vs Heuristic_H6")
    ax1.tick_params(axis="y", labelcolor=color_score)
    ax1.set_ylim(-0.05, 1.05)
    ax1.set_xscale("log", base=2)
    ax1.set_xticks(x)
    ax1.get_xaxis().set_major_formatter(plt.ScalarFormatter())

    ax2 = ax1.twinx()
    ax2.set_ylabel("Thời gian ra quyết định (giây / nước đi)", color=color_time, fontsize=12, fontweight="bold")
    line2 = ax2.plot(x, y_time, marker="s", linewidth=2.5, markersize=8, linestyle="--", color=color_time, label="Thời gian / nước đi (giây)")
    ax2.tick_params(axis="y", labelcolor=color_time)
    ax2.set_ylim(bottom=0)

    plt.title("Khảo sát Ngân sách MCTS: Tìm Điểm gãy (Elbow Point) giữa Sức mạnh & Thời gian", fontsize=13, fontweight="bold", pad=15)
    ax1.grid(True, linestyle=":", alpha=0.6)

    lines = line1 + line2
    labels = [l.get_label() for l in lines]
    ax1.legend(lines, labels, loc="center left", frameon=True)

    plt.savefig(out_path, bbox_inches="tight")
    plt.close()


def run_survey() -> None:
    print("=" * 70, flush=True)
    print("BẮT ĐẦU KHẢO SÁT NGÂN SÁCH MÔ PHỎNG N CỦA MCTS AGENT (vs Heuristic_H6)", flush=True)
    print("=" * 70, flush=True)

    # 1. Thư mục lưu trữ riêng biệt
    out_dir = _root / "research" / "results" / "mcts_survey"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Thư mục lưu trữ kết quả: {out_dir}", flush=True)

    # 2. Cấu hình đối thủ chuẩn Heuristic_H6 (Best Heuristic từ bài 09)
    heuristic_cfg = {
        "algorithm": "heuristic",
        "class_name": "HeuristicAgent",
        "agent_config_id": "Heuristic_H6",
        "variant": "H6",
        "weights": {
            "M": 0.30,
            "K": 0.30,
            "Q": 0.10,
            "P": 0.10,
            "C": 0.05,
            "D": 0.05,
            "T": 0.10,
        },
        "scales": {
            "M": 180.0,
            "K": 80.0,
            "Q": 60.0,
            "P": 80.0,
            "C": 60.0,
            "D": 50.0,
            "T": 80.0,
        },
        "enable_compound_lookahead": True,
        "enable_co_synergy": True,
        "tie_breaking": "random",
        "seed": 2026,
    }

    # 3. Dải quét cấp số nhân
    N_SWEEP = [50, 100, 200, 400]
    SEEDS = [2026, 42]  # 2 seeds * 2 (Đỏ/Xanh) = 4 ván/mức N (cân bằng hoàn hảo 50% Đỏ / 50% Xanh)
    GAMES_PER_N = len(SEEDS) * 2

    summary_rows: list[dict[str, Any]] = []
    match_detail_rows: list[dict[str, Any]] = []

    t_survey_start = time.perf_counter()

    for n_sim in N_SWEEP:
        print(f"\n---> [Khảo sát N = {n_sim}] Đang chạy {GAMES_PER_N} ván đối đầu với Heuristic_H6...", flush=True)
        mcts_cfg = {
            "algorithm": "mcts",
            "class_name": "MCTSAgent",
            "agent_config_id": f"MCTS_N{n_sim}",
            "num_simulations": n_sim,
            "candidate_k": 20,
            "c_puct": 1.414,
            "move_ordering": True,
            "evaluator_config": deepcopy(DEFAULT_MINIMAX_EVALUATOR_CFG),
            "seed": 2026,
        }

        t0 = time.perf_counter()
        matches = run_head_to_head(
            agent_a_name="mcts",
            agent_b_name="heuristic",
            games_per_pair=GAMES_PER_N,
            side_balance=True,
            seeds=SEEDS,
            max_turns=120,
            config_a=mcts_cfg,
            config_b=heuristic_cfg,
            agent_a_label=f"MCTS_N{n_sim}",
            agent_b_label="Heuristic_H6",
            record_moves=True,
            show_progress=False,
            max_workers=2,  # 2 tiến trình song song an toàn
        )
        elapsed_level = time.perf_counter() - t0

        # Thống kê kết quả ván đấu
        wins = 0
        losses = 0
        draws = 0
        mcts_times: list[float] = []

        for m in matches:
            is_mcts_red = "MCTS" in (m.red_config_id or "")
            mcts_side = "RED" if is_mcts_red else "BLUE"
            opp_side = "BLUE" if is_mcts_red else "RED"
            w_str = _side_str(m.winner)

            if w_str == mcts_side:
                wins += 1
            elif w_str == opp_side:
                losses += 1
            else:
                # Trường hợp hết lượt đi (MAX_MOVES_EXCEEDED):
                # Áp dụng Luật thi đấu Cờ Tư Lệnh: phân định theo tổng điểm quân ăn được (final_scores)
                sc_mcts = m.final_scores.get(mcts_side.lower(), 0)
                sc_opp = m.final_scores.get(opp_side.lower(), 0)
                if sc_mcts > sc_opp:
                    wins += 1
                elif sc_opp > sc_mcts:
                    losses += 1
                else:
                    draws += 1

            for mv in m.moves:
                p_str = _side_str(mv.player)
                if p_str == mcts_side:
                    if hasattr(mv, "decision_time_ms") and mv.decision_time_ms is not None:
                        mcts_times.append(float(mv.decision_time_ms))
                    elif mv.metadata and "decision_time_ms" in mv.metadata:
                        mcts_times.append(float(mv.metadata["decision_time_ms"]))

        win_rate = (wins / len(matches)) * 100.0 if matches else 0.0
        score = (wins + 0.5 * draws) / len(matches) if matches else 0.0

        avg_decision_ms = float(np.mean(mcts_times)) if mcts_times else 0.0
        avg_turns = float(np.mean([m.turn_count for m in matches])) if matches else 0.0

        print(f"     Kết quả: {wins} Thắng - {draws} Hòa - {losses} Thua | WinRate = {win_rate:.1f}% | Score = {score:.3f} | Latency = {avg_decision_ms:.1f}ms/nước | Thời gian chạy = {elapsed_level:.1f}s", flush=True)

        summary_rows.append({
            "N": n_sim,
            "games": len(matches),
            "wins": wins,
            "draws": draws,
            "losses": losses,
            "win_rate": win_rate,
            "score": score,
            "avg_decision_time_ms": round(avg_decision_ms, 1),
            "avg_decision_time_s": round(avg_decision_ms / 1000.0, 3),
            "avg_turns": round(avg_turns, 1),
            "total_elapsed_s": round(elapsed_level, 1),
        })

        for i, m in enumerate(matches):
            is_mcts_red = "MCTS" in (m.red_config_id or "")
            mcts_side = "RED" if is_mcts_red else "BLUE"
            opp_side = "BLUE" if is_mcts_red else "RED"
            w_str = _side_str(m.winner)
            sc_mcts = m.final_scores.get(mcts_side.lower(), 0)
            sc_opp = m.final_scores.get(opp_side.lower(), 0)

            if w_str == mcts_side:
                mcts_res = "WIN"
            elif w_str == opp_side:
                mcts_res = "LOSS"
            else:
                mcts_res = "WIN (points)" if sc_mcts > sc_opp else ("LOSS (points)" if sc_opp > sc_mcts else "DRAW")

            match_detail_rows.append({
                "N": n_sim,
                "match_id": m.match_id or f"match_{n_sim}_{i+1}",
                "seed": m.seed,
                "mcts_side": mcts_side,
                "result": mcts_res,
                "winner": w_str if w_str else f"POINTS_{'MCTS' if sc_mcts > sc_opp else ('HEURISTIC' if sc_opp > sc_mcts else 'DRAW')}",
                "score_mcts": sc_mcts,
                "score_heuristic": sc_opp,
                "turns": m.turn_count,
                "termination_reason": m.reason,
            })

        # Lưu checkpoint kết quả sau mỗi mức N (Incremental Saving)
        pd.DataFrame(summary_rows).to_csv(out_dir / "mcts_budget_survey_summary.csv", index=False, encoding="utf-8-sig")
        pd.DataFrame(match_detail_rows).to_csv(out_dir / "mcts_budget_survey_matches.csv", index=False, encoding="utf-8-sig")

        # Vẽ lại đồ thị cập nhật từng chặng
        if len(summary_rows) >= 2:
            _plot_elbow_curve(summary_rows, out_dir / "fig_mcts_budget_elbow_curve.png")

    total_survey_time = time.perf_counter() - t_survey_start
    print(f"\nHoàn thành toàn bộ khảo sát trong {total_survey_time:.1f} giây ({total_survey_time/60:.1f} phút).", flush=True)

    # 4. Xuất CSV
    df_summary = pd.DataFrame(summary_rows)
    summary_csv = out_dir / "mcts_budget_survey_summary.csv"
    df_summary.to_csv(summary_csv, index=False, encoding="utf-8-sig")

    df_details = pd.DataFrame(match_detail_rows)
    details_csv = out_dir / "mcts_budget_survey_matches.csv"
    df_details.to_csv(details_csv, index=False, encoding="utf-8-sig")

    # 5. Vẽ biểu đồ 2 trục (Twin-Axis Elbow Curve)
    fig_path = out_dir / "fig_mcts_budget_elbow_curve.png"
    _plot_elbow_curve(summary_rows, fig_path)
    print(f"Đã lưu biểu đồ: {fig_path}", flush=True)

    # 6. Tạo báo cáo Markdown tóm tắt
    report_path = out_dir / "SURVEY_REPORT.md"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("# Báo cáo Khảo sát Ngân sách Mô phỏng (N) — MCTSAgent\n\n")
        f.write(f"- Ngày thực hiện: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"- Đối thủ chuẩn đối chứng: Heuristic_H6 (Trọng số H6 tuned)\n")
        f.write(f"- Tổng số ván đấu: {len(df_details)} ván (mỗi mức N gồm {GAMES_PER_N} ván cân bằng Đỏ/Xanh)\n\n")
        f.write("## 1. Bảng số liệu tổng hợp\n\n")
        f.write("| N | Số ván | Thắng | Hòa | Thua | Tỷ lệ thắng (%) | Điểm số | Độ trễ (ms) | Độ trễ (s) | Thời gian ván (s) |\n")
        f.write("| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |\n")
        for row in summary_rows:
            f.write(f"| {row['N']} | {row['games']} | {row['wins']} | {row['draws']} | {row['losses']} | {row['win_rate']:.1f}% | {row['score']:.3f} | {row['avg_decision_time_ms']} | {row['avg_decision_time_s']} | {row['total_elapsed_s']} |\n")
        f.write("\n\n## 2. Biểu đồ đường cong Điểm gãy (Elbow Curve)\n\n")
        f.write(f"![Biểu đồ Điểm gãy](fig_mcts_budget_elbow_curve.png)\n\n")
    print(f"Đã lưu báo cáo: {report_path}")

    print("\n" + "=" * 70)
    print("HOÀN TẤT BÀI KHẢO SÁT! KẾT QUẢ ĐÃ LƯU TẠI: research/results/mcts_survey/")
    print("=" * 70)


if __name__ == "__main__":
    run_survey()
