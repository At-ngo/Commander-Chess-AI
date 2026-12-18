# packages/agents/tree_exporter.py
"""Tiện ích xuất và trực quan hóa cây tìm kiếm Minimax dưới dạng JSON & đồ thị.

Cung cấp:
1. `export_minimax_tree_json`: Duyệt cây tìm kiếm phân cấp từ trạng thái cờ, tính điểm
   Heuristic H6 ở các nút lá, lan truyền ngược giá trị Min/Max, và xuất ra file JSON nhỏ gọn (~2-3 KB).
2. `plot_minimax_tree_from_json`: Đọc file JSON cây tìm kiếm và vẽ sơ đồ cây phân cấp
   chuẩn bài báo khoa học (300 DPI) bằng Matplotlib, làm nổi bật nhánh tối ưu (Principal Variation).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Union

from commander_game_engine.actions import ActionType, AtomicAction, TurnCommand
from commander_game_engine.engine import EngineResult, preview_action
from commander_game_engine.game_state import GameState, GameStatus, PieceType, Player
from commander_game_engine.move_generator import generate_legal_actions

from .base import AgentAction, format_action_str
from .evaluation import CCHEFEvaluator, opponent_of
from .minimax_agent import MinimaxAgent


def export_minimax_tree_to_dict(
    agent: MinimaxAgent,
    state: GameState,
    top_k_ply1: int = 3,
    top_k_ply2: int = 2,
) -> dict[str, Any]:
    """Trích xuất cây tìm kiếm Minimax (depth=2) thành cấu trúc dict JSON-serializable."""
    perspective = state.current_player
    opp = opponent_of(perspective)
    legal_actions = list(generate_legal_actions(state))

    if not legal_actions:
        return {
            "algorithm": agent.algorithm,
            "depth": agent.depth,
            "perspective": perspective.value,
            "best_action": None,
            "best_score": 0.0,
            "tree": {
                "id": "root",
                "type": "MAX",
                "player": perspective.value,
                "action": None,
                "score": 0.0,
                "is_best": True,
                "children": [],
            },
        }

    # Ply 1: Đánh giá nhanh các ứng viên phe ta (Maximizing)
    ply1_scored: list[tuple[float, Any, GameState, EngineResult]] = []
    for action in legal_actions:
        res = preview_action(state, action)
        next_s = res.state
        s, _, _ = agent.evaluator.evaluate_state(next_s, perspective)
        ply1_scored.append((float(s), action, next_s, res))

    ply1_scored.sort(key=lambda x: x[0], reverse=True)
    top_ply1 = ply1_scored[:top_k_ply1]

    root_node: dict[str, Any] = {
        "id": "root",
        "type": "MAX",
        "player": perspective.value,
        "action": None,
        "score": None,
        "is_best": True,
        "children": [],
    }

    best_root_val = -float("inf")
    best_child_idx = 0

    for idx, (s1, a1, next_s1, res1) in enumerate(top_ply1):
        act1_str = format_action_str(a1)
        p2_legal = list(generate_legal_actions(next_s1))

        # Ply 2: Đối phương chọn phản đòn làm điểm của ta nhỏ nhất (Minimizing)
        p2_scored: list[tuple[float, Any, GameState, dict[str, float]]] = []
        for a2 in p2_legal:
            res2 = preview_action(next_s1, a2)
            s2, comps, _ = agent.evaluator.evaluate_state(res2.state, perspective)
            p2_scored.append((float(s2), a2, res2.state, comps))

        p2_scored.sort(key=lambda x: x[0])  # Đối phương ép điểm ta xuống MIN
        top_p2 = p2_scored[:top_k_ply2]

        minimax_val = top_p2[0][0] if top_p2 else s1
        if minimax_val > best_root_val:
            best_root_val = minimax_val
            best_child_idx = idx

        child_node: dict[str, Any] = {
            "id": f"ply1_{idx}",
            "type": "MIN",
            "player": opp.value,
            "action": act1_str,
            "minimax_score": round(float(minimax_val), 4),
            "is_best": False,
            "children": [],
        }

        for jdx, (s2, a2, next_s2, comps) in enumerate(top_p2):
            leaf_node = {
                "id": f"ply2_{idx}_{jdx}",
                "type": "LEAF",
                "player": perspective.value,
                "action": format_action_str(a2),
                "score": round(float(s2), 4),
                "is_best": (jdx == 0),
                "heuristic_components": {
                    k: round(float(v), 4) for k, v in comps.items()
                },
            }
            child_node["children"].append(leaf_node)

        root_node["children"].append(child_node)

    root_node["score"] = round(float(best_root_val), 4)
    if root_node["children"]:
        root_node["children"][best_child_idx]["is_best"] = True

    return {
        "algorithm": "Minimax",
        "depth": 2,
        "perspective": perspective.value,
        "best_action": (
            root_node["children"][best_child_idx]["action"]
            if root_node["children"]
            else None
        ),
        "best_score": root_node["score"],
        "tree": root_node,
    }


def export_minimax_tree_json(
    agent: MinimaxAgent,
    state: GameState,
    filepath: Union[str, Path],
    top_k_ply1: int = 3,
    top_k_ply2: int = 2,
) -> Path:
    """Xuất cây tìm kiếm Minimax từ trạng thái cờ thành file JSON có cấu trúc."""
    p = Path(filepath)
    p.parent.mkdir(parents=True, exist_ok=True)
    tree_data = export_minimax_tree_to_dict(
        agent=agent,
        state=state,
        top_k_ply1=top_k_ply1,
        top_k_ply2=top_k_ply2,
    )
    with open(p, "w", encoding="utf-8") as f:
        json.dump(tree_data, f, indent=2, ensure_ascii=False)
    return p


def plot_minimax_tree_from_json(
    json_path_or_dict: Union[str, Path, dict[str, Any]],
    output_png_path: Union[str, Path, None] = None,
    figsize: tuple[float, float] = (13, 7.5),
    dpi: int = 300,
) -> Any:
    """Vẽ cây tìm kiếm Minimax từ file JSON hoặc dictionary dữ liệu cây bằng Matplotlib."""
    import matplotlib.pyplot as plt

    if isinstance(json_path_or_dict, (str, Path)):
        with open(json_path_or_dict, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = json_path_or_dict

    root = data["tree"]
    perspective = data.get("perspective", "red").upper()
    best_score = data.get("best_score", 0.0)

    fig, ax = plt.subplots(figsize=figsize, dpi=dpi)
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    # 1. Vẽ Root (MAX)
    root_x, root_y = 50.0, 90.0
    ax.text(
        root_x,
        root_y,
        f"Gốc: MAX ({perspective})\nĐiểm chọn: {best_score:+.4f}",
        ha="center",
        va="center",
        bbox=dict(
            boxstyle="square,pad=0.5",
            facecolor="#ffcccc" if perspective == "RED" else "#cce5ff",
            edgecolor="#cc0000" if perspective == "RED" else "#0066cc",
            lw=2.5,
        ),
        fontsize=10,
        fontweight="bold",
    )

    children_ply1 = root.get("children", [])
    num_p1 = len(children_ply1)
    if num_p1 == 0:
        if output_png_path:
            plt.savefig(output_png_path, bbox_inches="tight")
            plt.close(fig)
        return fig

    # Tọa độ X cho các nhánh Ply 1
    p1_spacing = 80.0 / max(num_p1, 1)
    p1_xs = [10.0 + (i + 0.5) * p1_spacing for i in range(num_p1)]
    p1_y = 55.0

    leaf_records: list[tuple[float, float, str, float, float, bool]] = []

    for i, child in enumerate(children_ply1):
        cx = p1_xs[i]
        is_best_p1 = child.get("is_best", False)
        act_str = child.get("action", "")
        if len(act_str) > 28:
            act_str = act_str[:25] + "..."
        score_val = child.get("minimax_score", 0.0)

        # Mũi tên từ Root -> Ply 1
        arrow_color = "#cc0000" if is_best_p1 else "#888888"
        arrow_lw = 2.5 if is_best_p1 else 1.0
        ax.annotate(
            "",
            xy=(cx, p1_y + 6.5),
            xytext=(root_x, root_y - 6.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_color,
                lw=arrow_lw + 0.8,
                mutation_scale=15,
            ),
        )

        label = f"{act_str}\n[MIN: {score_val:+.4f}]" + (" ★" if is_best_p1 else "")
        bg_col = "#ff9999" if is_best_p1 else "#f2f2f2"
        ax.text(
            cx,
            p1_y,
            label,
            ha="center",
            va="center",
            bbox=dict(
                boxstyle="round,pad=0.4",
                facecolor=bg_col,
                edgecolor=arrow_color,
                lw=arrow_lw,
            ),
            fontsize=8.5,
            fontweight="bold" if is_best_p1 else "normal",
        )

        # Chuẩn bị tọa độ cho Ply 2 (Nút lá)
        leaves = child.get("children", [])
        num_leaves = len(leaves)
        if num_leaves > 0:
            leaf_span = p1_spacing * 0.85
            leaf_start = cx - leaf_span / 2.0
            leaf_sub_spacing = leaf_span / max(num_leaves, 1)
            for j, leaf in enumerate(leaves):
                lx = leaf_start + (j + 0.5) * leaf_sub_spacing
                ly = 15.0
                is_best_leaf = is_best_p1 and leaf.get("is_best", False)
                leaf_records.append((lx, ly, leaf.get("action", ""), leaf.get("score", 0.0), cx, is_best_leaf))

    # 2. Vẽ Ply 2 (Nút lá)
    for lx, ly, act_leaf, leaf_score, parent_x, is_best_leaf in leaf_records:
        arrow_col = "#cc0000" if is_best_leaf else "#aaaaaa"
        arrow_lw = 2.2 if is_best_leaf else 0.8
        arrow_style = "solid" if is_best_leaf else "dashed"

        ax.annotate(
            "",
            xy=(lx, ly + 6.0),
            xytext=(parent_x, p1_y - 6.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_col,
                lw=arrow_lw + 0.5,
                linestyle=arrow_style,
                mutation_scale=12,
            ),
        )

        short_act = act_leaf if len(act_leaf) <= 26 else act_leaf[:23] + "..."
        leaf_text = f"{short_act}\nH6: {leaf_score:+.4f}" + (" ★" if is_best_leaf else "")
        leaf_bg = "#ffd6cc" if is_best_leaf else "#e6f2ff"
        ax.text(
            lx,
            ly,
            leaf_text,
            ha="center",
            va="center",
            bbox=dict(
                boxstyle="round,pad=0.35",
                facecolor=leaf_bg,
                edgecolor=arrow_col,
                lw=arrow_lw,
            ),
            fontsize=7.5,
            fontweight="bold" if is_best_leaf else "normal",
        )

    plt.title(
        f"Trực quan hóa Cây tìm kiếm Minimax (Depth = 2, Top-{num_p1} Nhánh ứng viên)\n"
        f"Đường đỏ đậm (★): Nhánh tối ưu (Principal Variation) — Nước đi: {data.get('best_action')}",
        fontsize=11.5,
        fontweight="bold",
        pad=16,
    )

    if output_png_path:
        p_out = Path(output_png_path)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(p_out, bbox_inches="tight")
        plt.close(fig)

    return fig


def export_mcts_tree_to_dict(
    agent: Any,
    state: GameState,
    top_k_ply1: int = 4,
    top_k_ply2: int = 2,
) -> dict[str, Any]:
    """Trích xuất cây tìm kiếm MCTS từ lượt chạy gần nhất thành cấu trúc dict JSON-serializable."""
    if not hasattr(agent, "last_root") or agent.last_root is None:
        agent.select_action(state)

    root = agent.last_root
    if root is None or not root.children:
        return {
            "algorithm": "mcts",
            "num_simulations": getattr(agent, "num_simulations", 100),
            "c_puct": getattr(agent, "c_puct", 1.414),
            "selection_policy": getattr(agent, "selection_policy", "robust_child"),
            "tree": {
                "id": "root",
                "action": None,
                "visits": getattr(root, "visits", 0) if root else 0,
                "q_value": getattr(root, "q_value", 0.5) if root else 0.5,
                "is_best": True,
                "children": [],
            },
        }

    # Best child theo selection policy
    if getattr(agent, "selection_policy", "robust_child") == "max_value":
        best_child = max(root.children, key=lambda c: c.q_value)
    else:
        best_child = max(root.children, key=lambda c: (c.visits, c.q_value))

    # Sắp xếp các nút con tầng 1 theo visits giảm dần
    sorted_p1 = sorted(root.children, key=lambda c: (c.visits, c.q_value), reverse=True)
    top_p1 = sorted_p1[:top_k_ply1]

    c_puct = getattr(agent, "c_puct", 1.414)
    p1_nodes: list[dict[str, Any]] = []

    for i, c1 in enumerate(top_p1):
        is_best_p1 = (c1 == best_child)
        act1_str = format_action_str(c1.action) if c1.action else "None"

        # Tầng 2: Nút con của c1 (nếu có mở rộng)
        p2_nodes: list[dict[str, Any]] = []
        if c1.children:
            best_p2 = max(c1.children, key=lambda c: (c.visits, c.q_value))
            sorted_p2 = sorted(c1.children, key=lambda c: (c.visits, c.q_value), reverse=True)
            for j, c2 in enumerate(sorted_p2[:top_k_ply2]):
                is_best_p2 = is_best_p1 and (c2 == best_p2)
                act2_str = format_action_str(c2.action) if c2.action else "None"
                p2_nodes.append({
                    "id": f"ply2_{i}_{j}",
                    "action": act2_str,
                    "visits": c2.visits,
                    "value_sum": round(float(c2.value_sum), 4),
                    "q_value": round(float(c2.q_value), 4),
                    "is_best": is_best_p2,
                })

        p1_nodes.append({
            "id": f"ply1_{i}",
            "action": act1_str,
            "visits": c1.visits,
            "value_sum": round(float(c1.value_sum), 4),
            "q_value": round(float(c1.q_value), 4),
            "uct_value": round(float(c1.uct_value(c_puct)), 4),
            "is_best": is_best_p1,
            "children": p2_nodes,
        })

    return {
        "algorithm": "mcts",
        "num_simulations": getattr(agent, "num_simulations", 100),
        "c_puct": c_puct,
        "selection_policy": getattr(agent, "selection_policy", "robust_child"),
        "best_action": format_action_str(best_child.action) if best_child.action else None,
        "tree": {
            "id": "root",
            "action": None,
            "visits": root.visits,
            "q_value": round(float(root.q_value), 4),
            "is_best": True,
            "children": p1_nodes,
        },
    }


def export_mcts_tree_json(
    agent: Any,
    state: GameState,
    output_path: Union[str, Path],
    top_k_ply1: int = 4,
    top_k_ply2: int = 2,
    indent: int = 2,
) -> Path:
    """Xuất cây tìm kiếm MCTS ra file JSON."""
    data = export_mcts_tree_to_dict(agent, state, top_k_ply1=top_k_ply1, top_k_ply2=top_k_ply2)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
    return path


def plot_mcts_tree_from_json(
    json_path_or_dict: Union[str, Path, dict[str, Any]],
    output_png_path: Union[str, Path, None] = None,
    figsize: tuple[float, float] = (14.0, 7.5),
) -> Any:
    """Đọc dữ liệu cây MCTS từ JSON hoặc dict và vẽ biểu đồ cây phân cấp chuẩn bài báo khoa học."""
    import matplotlib.pyplot as plt

    if isinstance(json_path_or_dict, (str, Path)):
        with Path(json_path_or_dict).open("r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = json_path_or_dict

    tree = data.get("tree", {})
    root_visits = tree.get("visits", 0)
    root_q = tree.get("q_value", 0.5)
    p1_children = tree.get("children", [])

    fig, ax = plt.subplots(figsize=figsize, dpi=200)
    ax.set_xlim(-5.0, 105.0)
    ax.set_ylim(-2.0, 105.0)
    ax.axis("off")

    # Vẽ Nút Gốc (Root)
    rx, ry = 50.0, 92.0
    ax.text(
        rx,
        ry,
        f"ROOT (MCTS)\nN = {root_visits} visits | Q = {root_q:.3f}",
        ha="center",
        va="center",
        bbox=dict(boxstyle="round,pad=0.55", facecolor="#1e293b", edgecolor="#0f172a", lw=2.0),
        fontsize=10.5,
        fontweight="bold",
        color="white",
    )

    n_p1 = len(p1_children)
    if n_p1 == 0:
        if output_png_path:
            p_out = Path(output_png_path)
            p_out.parent.mkdir(parents=True, exist_ok=True)
            plt.savefig(p_out, bbox_inches="tight")
            plt.close(fig)
        return fig

    # Tọa độ Ply 1
    p1_span = 84.0
    p1_start = (100.0 - p1_span) / 2.0
    p1_step = p1_span / max(n_p1 - 1, 1) if n_p1 > 1 else 0.0
    p1_y = 55.0

    leaf_records: list[tuple[float, float, str, int, float, float, bool]] = []

    for i, c1 in enumerate(p1_children):
        cx = p1_start + i * p1_step if n_p1 > 1 else 50.0
        is_best_p1 = c1.get("is_best", False)
        act1 = c1.get("action", "")
        v1 = c1.get("visits", 0)
        q1 = c1.get("q_value", 0.0)
        uct1 = c1.get("uct_value", 0.0)

        arrow_col = "#16a34a" if is_best_p1 else "#64748b"
        arrow_lw = 2.5 if is_best_p1 else 1.2
        box_bg = "#dcfce7" if is_best_p1 else "#f1f5f9"
        border_col = "#15803d" if is_best_p1 else "#94a3b8"

        # Mũi tên từ Root xuống Ply 1
        ax.annotate(
            "",
            xy=(cx, p1_y + 8.5),
            xytext=(rx, ry - 6.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_col,
                lw=arrow_lw,
                linestyle="solid" if is_best_p1 else "--",
                mutation_scale=13,
            ),
        )

        short_act1 = act1 if len(act1) <= 20 else act1[:18] + ".."
        star_str = " ★ [ROBUST CHILD]" if is_best_p1 else ""
        p1_text = (
            f"{short_act1}{star_str}\n"
            f"Visits (N): {v1}\n"
            f"Mean Q: {q1:.4f} | UCT: {uct1:.3f}"
        )

        ax.text(
            cx,
            p1_y,
            p1_text,
            ha="center",
            va="center",
            bbox=dict(boxstyle="round,pad=0.45", facecolor=box_bg, edgecolor=border_col, lw=arrow_lw),
            fontsize=8.2,
            fontweight="bold" if is_best_p1 else "normal",
            color="#14532d" if is_best_p1 else "#1e293b",
        )

        # Lấy các con Ply 2
        p2_children = c1.get("children", [])
        num_p2 = len(p2_children)
        if num_p2 > 0:
            p2_span = (p1_step * 0.82) if n_p1 > 1 else 40.0
            p2_start_x = cx - p2_span / 2.0
            p2_step_x = p2_span / max(num_p2, 1)
            for j, c2 in enumerate(p2_children):
                lx = p2_start_x + (j + 0.5) * p2_step_x
                ly = 15.0
                is_best_p2 = is_best_p1 and c2.get("is_best", False)
                leaf_records.append((lx, ly, c2.get("action", ""), c2.get("visits", 0), c2.get("q_value", 0.0), cx, is_best_p2))

    # Vẽ Ply 2
    for lx, ly, act2, v2, q2, parent_x, is_best_p2 in leaf_records:
        arrow_col = "#16a34a" if is_best_p2 else "#94a3b8"
        arrow_lw = 2.0 if is_best_p2 else 0.8
        leaf_bg = "#f0fdf4" if is_best_p2 else "#f8fafc"
        border_col = "#22c55e" if is_best_p2 else "#cbd5e1"

        ax.annotate(
            "",
            xy=(lx, ly + 6.0),
            xytext=(parent_x, p1_y - 8.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_col,
                lw=arrow_lw,
                linestyle="solid" if is_best_p2 else ":",
                mutation_scale=10,
            ),
        )

        short_act2 = act2 if len(act2) <= 18 else act2[:16] + ".."
        leaf_text = f"{short_act2}\nN: {v2} | Q: {q2:.3f}" + (" ★" if is_best_p2 else "")

        ax.text(
            lx,
            ly,
            leaf_text,
            ha="center",
            va="center",
            bbox=dict(boxstyle="round,pad=0.35", facecolor=leaf_bg, edgecolor=border_col, lw=arrow_lw),
            fontsize=7.2,
            fontweight="bold" if is_best_p2 else "normal",
        )

    plt.title(
        "Trực quan hóa Cây tìm kiếm MCTS (Monte Carlo Tree Search)\n"
        "Xanh lá đậm (★): Nước đi được chọn (Robust Child: max lượt thăm N) | Q: Giá trị kỳ vọng chuẩn hóa [0, 1]",
        fontsize=11.5,
        fontweight="bold",
        pad=16,
    )

    if output_png_path:
        p_out = Path(output_png_path)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(p_out, bbox_inches="tight")
        plt.close(fig)

    return fig


from .dec029_tree_tracer import (  # noqa: E402
    TacticalTreeCase,
    build_dec029_signature_tree_cases,
    export_dec029_tree_trace_suite,
    plot_dec029_tree_comparison,
    trace_dec029_search_tree_d2,
)


# ===========================================================================
# TIỆN ÍCH XUẤT VÀ VẼ CÂY TÌM KIẾM ALPHA-BETA (CÓ ĐÁNH DẤU CẮT TỈA)
# ===========================================================================

def export_alphabeta_tree_to_dict(
    agent: Any,
    state: GameState,
    top_k_ply1: int = 3,
    top_k_ply2: int = 3,
) -> dict[str, Any]:
    """Trích xuất cây tìm kiếm Alpha-Beta có đánh dấu các nhánh bị cắt tỉa (Cutoff)."""
    perspective = state.current_player
    opp = opponent_of(perspective)
    legal_actions = list(generate_legal_actions(state))

    if not legal_actions:
        return {
            "algorithm": "AlphaBeta",
            "depth": getattr(agent, "depth", 2),
            "perspective": perspective.value,
            "best_action": None,
            "best_score": 0.0,
            "tree": {
                "id": "root",
                "type": "MAX",
                "player": perspective.value,
                "action": None,
                "score": 0.0,
                "is_best": True,
                "children": [],
            },
        }

    # Ply 1: Sắp xếp nước đi (Move Ordering) và đánh giá ứng viên
    ply1_scored: list[tuple[float, Any, GameState, EngineResult]] = []
    for action in legal_actions:
        res = preview_action(state, action)
        next_s = res.state
        s, _, _ = agent.evaluator.evaluate_state(next_s, perspective)
        ply1_scored.append((float(s), action, next_s, res))

    ply1_scored.sort(key=lambda x: x[0], reverse=True)
    top_ply1 = ply1_scored[:top_k_ply1]

    root_node: dict[str, Any] = {
        "id": "root",
        "type": "MAX",
        "player": perspective.value,
        "action": None,
        "score": None,
        "alpha": -float("inf"),
        "beta": float("inf"),
        "is_best": True,
        "children": [],
    }

    alpha = -float("inf")
    beta = float("inf")
    best_root_val = -float("inf")
    best_child_idx = 0
    total_cutoffs = 0

    for idx, (s1, a1, next_s1, res1) in enumerate(top_ply1):
        act1_str = format_action_str(a1)
        p2_legal = list(generate_legal_actions(next_s1))

        # Ply 2: MIN node
        p2_scored: list[tuple[float, Any, GameState, dict[str, float]]] = []
        for a2 in p2_legal:
            res2 = preview_action(next_s1, a2)
            s2, comps, _ = agent.evaluator.evaluate_state(res2.state, perspective)
            p2_scored.append((float(s2), a2, res2.state, comps))

        p2_scored.sort(key=lambda x: x[0])  # Đối phương ép điểm MIN
        candidate_p2 = p2_scored[:top_k_ply2]

        child_node: dict[str, Any] = {
            "id": f"ply1_{idx}",
            "type": "MIN",
            "player": opp.value,
            "action": act1_str,
            "score": None,
            "alpha": alpha,
            "beta": beta,
            "is_best": False,
            "pruned": False,
            "children": [],
        }

        min_val = float("inf")
        local_beta = beta
        branch_pruned = False

        for jdx, (s2, a2, next_s2, comps) in enumerate(candidate_p2):
            leaf_node = {
                "id": f"ply2_{idx}_{jdx}",
                "type": "LEAF",
                "player": perspective.value,
                "action": format_action_str(a2),
                "score": round(float(s2), 4),
                "is_best": False,
                "pruned": branch_pruned,
                "heuristic_components": {
                    k: round(float(v), 4) for k, v in comps.items()
                },
            }

            if not branch_pruned:
                if s2 < min_val:
                    min_val = s2
                local_beta = min(local_beta, min_val)
                # Kiểm tra cắt tỉa beta <= alpha
                if local_beta <= alpha:
                    branch_pruned = True
                    total_cutoffs += 1
                    leaf_node["pruning_trigger"] = True

            child_node["children"].append(leaf_node)

        final_child_val = min_val if min_val != float("inf") else s1
        child_node["score"] = round(float(final_child_val), 4)

        if final_child_val > best_root_val:
            best_root_val = final_child_val
            best_child_idx = idx

        alpha = max(alpha, best_root_val)
        root_node["alpha"] = round(float(alpha), 4)
        root_node["children"].append(child_node)

    root_node["score"] = round(float(best_root_val), 4)
    if root_node["children"]:
        root_node["children"][best_child_idx]["is_best"] = True

    return {
        "algorithm": "AlphaBeta",
        "depth": 2,
        "perspective": perspective.value,
        "best_action": (
            root_node["children"][best_child_idx]["action"]
            if root_node["children"]
            else None
        ),
        "best_score": root_node["score"],
        "total_cutoffs_in_tree": total_cutoffs,
        "tree": root_node,
    }


def export_alphabeta_tree_json(
    agent: Any,
    state: GameState,
    filepath: Union[str, Path],
    top_k_ply1: int = 3,
    top_k_ply2: int = 3,
) -> Path:
    """Xuất cây tìm kiếm Alpha-Beta từ trạng thái cờ thành file JSON có cấu trúc."""
    p = Path(filepath)
    p.parent.mkdir(parents=True, exist_ok=True)
    tree_data = export_alphabeta_tree_to_dict(
        agent=agent,
        state=state,
        top_k_ply1=top_k_ply1,
        top_k_ply2=top_k_ply2,
    )
    with open(p, "w", encoding="utf-8") as f:
        json.dump(tree_data, f, indent=2, ensure_ascii=False)
    return p


def plot_alphabeta_tree_from_json(
    json_path_or_dict: Union[str, Path, dict[str, Any]],
    output_png_path: Union[str, Path, None] = None,
    figsize: tuple[float, float] = (14, 8.0),
    dpi: int = 300,
) -> Any:
    """Vẽ cây tìm kiếm Alpha-Beta, làm nổi bật nhánh cắt tỉa bằng nét đứt đỏ và nhãn [BỊ CẮT TỈA]."""
    import matplotlib.pyplot as plt

    if isinstance(json_path_or_dict, (str, Path)):
        with open(json_path_or_dict, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = json_path_or_dict

    root = data["tree"]
    perspective = data.get("perspective", "red").upper()
    best_score = data.get("best_score", 0.0)

    fig, ax = plt.subplots(figsize=figsize, dpi=dpi)
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    # 1. Root (MAX)
    root_x, root_y = 50.0, 90.0
    ax.text(
        root_x,
        root_y,
        f"Gốc: MAX ({perspective})\nĐiểm chọn: {best_score:+.4f}\nα = {root.get('alpha', -1):+.4f}",
        ha="center",
        va="center",
        bbox=dict(
            boxstyle="square,pad=0.5",
            facecolor="#ffcccc" if perspective == "RED" else "#cce5ff",
            edgecolor="#cc0000" if perspective == "RED" else "#0066cc",
            lw=2.5,
        ),
        fontsize=9.5,
        fontweight="bold",
    )

    children_p1 = root.get("children", [])
    num_p1 = len(children_p1)
    if num_p1 == 0:
        return fig

    p1_spacing = 90.0 / max(num_p1, 1)
    p1_start_x = 5.0 + p1_spacing / 2.0
    p1_y = 55.0

    leaf_records = []

    for idx, child in enumerate(children_p1):
        cx = p1_start_x + idx * p1_spacing
        is_best_p1 = child.get("is_best", False)

        arrow_color = "#cc0000" if is_best_p1 else "#555555"
        arrow_lw = 2.4 if is_best_p1 else 1.2
        arrow_style = "solid" if is_best_p1 else "dashed"

        ax.annotate(
            "",
            xy=(cx, p1_y + 6.5),
            xytext=(root_x, root_y - 6.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_color,
                lw=arrow_lw,
                linestyle=arrow_style,
                mutation_scale=14,
            ),
        )

        p1_act = child.get("action", "")
        p1_score = child.get("score", 0.0)
        p1_text = f"Ply 1 [MIN]\n{p1_act[:25]}\nScore: {p1_score:+.4f}" + (" ★" if is_best_p1 else "")

        bg_col = "#ffe6e6" if is_best_p1 else "#f0f0f0"
        ax.text(
            cx,
            p1_y,
            p1_text,
            ha="center",
            va="center",
            bbox=dict(
                boxstyle="round,pad=0.4",
                facecolor=bg_col,
                edgecolor=arrow_color,
                lw=arrow_lw,
            ),
            fontsize=8.5,
            fontweight="bold" if is_best_p1 else "normal",
        )

        # Chuẩn bị tọa độ Ply 2
        leaves = child.get("children", [])
        num_leaves = len(leaves)
        if num_leaves > 0:
            leaf_span = p1_spacing * 0.88
            leaf_start = cx - leaf_span / 2.0
            leaf_sub_spacing = leaf_span / max(num_leaves, 1)
            for j, leaf in enumerate(leaves):
                lx = leaf_start + (j + 0.5) * leaf_sub_spacing
                ly = 15.0
                is_pruned = leaf.get("pruned", False)
                is_best_leaf = is_best_p1 and leaf.get("is_best", False)
                leaf_records.append((lx, ly, leaf.get("action", ""), leaf.get("score", 0.0), cx, is_best_leaf, is_pruned))

    # 2. Ply 2 (Nút lá hoặc Bị cắt tỉa)
    for lx, ly, act_leaf, leaf_score, parent_x, is_best_leaf, is_pruned in leaf_records:
        if is_pruned:
            arrow_col = "#e11d48"
            arrow_lw = 1.0
            arrow_style = "dotted"
            leaf_bg = "#fee2e2"
            leaf_text = f"[BỊ CẮT TỈA]\nβ ≤ α (Cutoff)\n(Tiết kiệm nút)"
        else:
            arrow_col = "#cc0000" if is_best_leaf else "#888888"
            arrow_lw = 2.2 if is_best_leaf else 0.8
            arrow_style = "solid" if is_best_leaf else "dashed"
            leaf_bg = "#ffd6cc" if is_best_leaf else "#e6f2ff"
            short_act = act_leaf if len(act_leaf) <= 24 else act_leaf[:21] + "..."
            leaf_text = f"{short_act}\nH6: {leaf_score:+.4f}" + (" ★" if is_best_leaf else "")

        ax.annotate(
            "",
            xy=(lx, ly + 6.0),
            xytext=(parent_x, p1_y - 6.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_col,
                lw=arrow_lw + 0.5,
                linestyle=arrow_style,
                mutation_scale=11,
            ),
        )

        ax.text(
            lx,
            ly,
            leaf_text,
            ha="center",
            va="center",
            bbox=dict(
                boxstyle="round,pad=0.35",
                facecolor=leaf_bg,
                edgecolor=arrow_col,
                lw=arrow_lw,
            ),
            fontsize=7.2,
            fontweight="bold" if is_best_leaf or is_pruned else "normal",
        )

    plt.title(
        f"Trực quan hóa Cây tìm kiếm Alpha-Beta (Depth = 2, Cắt tỉa nhánh β ≤ α)\n"
        f"Đỏ đậm (★): Nhánh tối ưu PV | Đỏ chấm [BỊ CẮT TỈA]: Nhánh bị triệt tiêu không cần duyệt",
        fontsize=11.5,
        fontweight="bold",
        pad=16,
    )

    if output_png_path:
        p_out = Path(output_png_path)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(p_out, bbox_inches="tight")
        plt.close(fig)

    return fig


def export_mcts_tree_to_dict(
    agent: Any,
    state: GameState,
    top_k_ply1: int = 4,
    top_k_ply2: int = 2,
) -> dict[str, Any]:
    """Trích xuất cây tìm kiếm MCTS từ lượt chạy gần nhất thành cấu trúc dict JSON-serializable."""
    if not hasattr(agent, "last_root") or agent.last_root is None:
        agent.select_action(state)

    root = agent.last_root
    if root is None or not root.children:
        return {
            "algorithm": "mcts",
            "num_simulations": getattr(agent, "num_simulations", 100),
            "c_puct": getattr(agent, "c_puct", 1.414),
            "selection_policy": getattr(agent, "selection_policy", "robust_child"),
            "tree": {
                "id": "root",
                "action": None,
                "visits": getattr(root, "visits", 0) if root else 0,
                "q_value": getattr(root, "q_value", 0.5) if root else 0.5,
                "is_best": True,
                "children": [],
            },
        }

    # Best child theo selection policy
    if getattr(agent, "selection_policy", "robust_child") == "max_value":
        best_child = max(root.children, key=lambda c: c.q_value)
    else:
        best_child = max(root.children, key=lambda c: (c.visits, c.q_value))

    # Sắp xếp các nút con tầng 1 theo visits giảm dần
    sorted_p1 = sorted(root.children, key=lambda c: (c.visits, c.q_value), reverse=True)
    top_p1 = sorted_p1[:top_k_ply1]

    c_puct = getattr(agent, "c_puct", 1.414)
    p1_nodes: list[dict[str, Any]] = []

    for i, c1 in enumerate(top_p1):
        is_best_p1 = (c1 == best_child)
        act1_str = format_action_str(c1.action) if c1.action else "None"

        # Tầng 2: Nút con của c1 (nếu có mở rộng)
        p2_nodes: list[dict[str, Any]] = []
        if c1.children:
            best_p2 = max(c1.children, key=lambda c: (c.visits, c.q_value))
            sorted_p2 = sorted(c1.children, key=lambda c: (c.visits, c.q_value), reverse=True)
            for j, c2 in enumerate(sorted_p2[:top_k_ply2]):
                is_best_p2 = is_best_p1 and (c2 == best_p2)
                act2_str = format_action_str(c2.action) if c2.action else "None"
                p2_nodes.append({
                    "id": f"ply2_{i}_{j}",
                    "action": act2_str,
                    "visits": c2.visits,
                    "value_sum": round(float(c2.value_sum), 4),
                    "q_value": round(float(c2.q_value), 4),
                    "is_best": is_best_p2,
                })

        p1_nodes.append({
            "id": f"ply1_{i}",
            "action": act1_str,
            "visits": c1.visits,
            "value_sum": round(float(c1.value_sum), 4),
            "q_value": round(float(c1.q_value), 4),
            "uct_value": round(float(c1.uct_value(c_puct)), 4),
            "is_best": is_best_p1,
            "children": p2_nodes,
        })

    return {
        "algorithm": "mcts",
        "num_simulations": getattr(agent, "num_simulations", 100),
        "c_puct": c_puct,
        "selection_policy": getattr(agent, "selection_policy", "robust_child"),
        "best_action": format_action_str(best_child.action) if best_child.action else None,
        "tree": {
            "id": "root",
            "action": None,
            "visits": root.visits,
            "q_value": round(float(root.q_value), 4),
            "is_best": True,
            "children": p1_nodes,
        },
    }


def export_mcts_tree_json(
    agent: Any,
    state: GameState,
    output_path: Union[str, Path],
    top_k_ply1: int = 4,
    top_k_ply2: int = 2,
    indent: int = 2,
) -> Path:
    """Xuất cây tìm kiếm MCTS ra file JSON."""
    data = export_mcts_tree_to_dict(agent, state, top_k_ply1=top_k_ply1, top_k_ply2=top_k_ply2)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
    return path


def plot_mcts_tree_from_json(
    json_path_or_dict: Union[str, Path, dict[str, Any]],
    output_png_path: Union[str, Path, None] = None,
    figsize: tuple[float, float] = (14.0, 7.5),
) -> Any:
    """Đọc dữ liệu cây MCTS từ JSON hoặc dict và vẽ biểu đồ cây phân cấp chuẩn bài báo khoa học."""
    import matplotlib.pyplot as plt

    if isinstance(json_path_or_dict, (str, Path)):
        with Path(json_path_or_dict).open("r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = json_path_or_dict

    tree = data.get("tree", {})
    root_visits = tree.get("visits", 0)
    root_q = tree.get("q_value", 0.5)
    p1_children = tree.get("children", [])

    fig, ax = plt.subplots(figsize=figsize, dpi=200)
    ax.set_xlim(-5.0, 105.0)
    ax.set_ylim(-2.0, 105.0)
    ax.axis("off")

    # Vẽ Nút Gốc (Root)
    rx, ry = 50.0, 92.0
    ax.text(
        rx,
        ry,
        f"ROOT (MCTS)\nN = {root_visits} visits | Q = {root_q:.3f}",
        ha="center",
        va="center",
        bbox=dict(boxstyle="round,pad=0.55", facecolor="#1e293b", edgecolor="#0f172a", lw=2.0),
        fontsize=10.5,
        fontweight="bold",
        color="white",
    )

    n_p1 = len(p1_children)
    if n_p1 == 0:
        if output_png_path:
            p_out = Path(output_png_path)
            p_out.parent.mkdir(parents=True, exist_ok=True)
            plt.savefig(p_out, bbox_inches="tight")
            plt.close(fig)
        return fig

    # Tọa độ Ply 1
    p1_span = 84.0
    p1_start = (100.0 - p1_span) / 2.0
    p1_step = p1_span / max(n_p1 - 1, 1) if n_p1 > 1 else 0.0
    p1_y = 55.0

    leaf_records: list[tuple[float, float, str, int, float, float, bool]] = []

    for i, c1 in enumerate(p1_children):
        cx = p1_start + i * p1_step if n_p1 > 1 else 50.0
        is_best_p1 = c1.get("is_best", False)
        act1 = c1.get("action", "")
        v1 = c1.get("visits", 0)
        q1 = c1.get("q_value", 0.0)
        uct1 = c1.get("uct_value", 0.0)

        arrow_col = "#16a34a" if is_best_p1 else "#64748b"
        arrow_lw = 2.5 if is_best_p1 else 1.2
        box_bg = "#dcfce7" if is_best_p1 else "#f1f5f9"
        border_col = "#15803d" if is_best_p1 else "#94a3b8"

        # Mũi tên từ Root xuống Ply 1
        ax.annotate(
            "",
            xy=(cx, p1_y + 8.5),
            xytext=(rx, ry - 6.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_col,
                lw=arrow_lw,
                linestyle="solid" if is_best_p1 else "--",
                mutation_scale=13,
            ),
        )

        short_act1 = act1 if len(act1) <= 20 else act1[:18] + ".."
        star_str = " ★ [ROBUST CHILD]" if is_best_p1 else ""
        p1_text = (
            f"{short_act1}{star_str}\n"
            f"Visits (N): {v1}\n"
            f"Mean Q: {q1:.4f} | UCT: {uct1:.3f}"
        )

        ax.text(
            cx,
            p1_y,
            p1_text,
            ha="center",
            va="center",
            bbox=dict(boxstyle="round,pad=0.45", facecolor=box_bg, edgecolor=border_col, lw=arrow_lw),
            fontsize=8.2,
            fontweight="bold" if is_best_p1 else "normal",
            color="#14532d" if is_best_p1 else "#1e293b",
        )

        # Lấy các con Ply 2
        p2_children = c1.get("children", [])
        num_p2 = len(p2_children)
        if num_p2 > 0:
            p2_span = (p1_step * 0.82) if n_p1 > 1 else 40.0
            p2_start_x = cx - p2_span / 2.0
            p2_step_x = p2_span / max(num_p2, 1)
            for j, c2 in enumerate(p2_children):
                lx = p2_start_x + (j + 0.5) * p2_step_x
                ly = 15.0
                is_best_p2 = is_best_p1 and c2.get("is_best", False)
                leaf_records.append((lx, ly, c2.get("action", ""), c2.get("visits", 0), c2.get("q_value", 0.0), cx, is_best_p2))

    # Vẽ Ply 2
    for lx, ly, act2, v2, q2, parent_x, is_best_p2 in leaf_records:
        arrow_col = "#16a34a" if is_best_p2 else "#94a3b8"
        arrow_lw = 2.0 if is_best_p2 else 0.8
        leaf_bg = "#f0fdf4" if is_best_p2 else "#f8fafc"
        border_col = "#22c55e" if is_best_p2 else "#cbd5e1"

        ax.annotate(
            "",
            xy=(lx, ly + 6.0),
            xytext=(parent_x, p1_y - 8.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_col,
                lw=arrow_lw,
                linestyle="solid" if is_best_p2 else ":",
                mutation_scale=10,
            ),
        )

        short_act2 = act2 if len(act2) <= 18 else act2[:16] + ".."
        leaf_text = f"{short_act2}\nN: {v2} | Q: {q2:.3f}" + (" ★" if is_best_p2 else "")

        ax.text(
            lx,
            ly,
            leaf_text,
            ha="center",
            va="center",
            bbox=dict(boxstyle="round,pad=0.35", facecolor=leaf_bg, edgecolor=border_col, lw=arrow_lw),
            fontsize=7.2,
            fontweight="bold" if is_best_p2 else "normal",
        )

    plt.title(
        "Trực quan hóa Cây tìm kiếm MCTS (Monte Carlo Tree Search)\n"
        "Xanh lá đậm (★): Nước đi được chọn (Robust Child: max lượt thăm N) | Q: Giá trị kỳ vọng chuẩn hóa [0, 1]",
        fontsize=11.5,
        fontweight="bold",
        pad=16,
    )

    if output_png_path:
        p_out = Path(output_png_path)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(p_out, bbox_inches="tight")
        plt.close(fig)

    return fig


from .dec029_tree_tracer import (  # noqa: E402
    TacticalTreeCase,
    build_dec029_signature_tree_cases,
    export_dec029_tree_trace_suite,
    plot_dec029_tree_comparison,
    trace_dec029_search_tree_d2,
)


def export_mcts_tree_to_dict(
    agent: Any,
    state: GameState,
    top_k_ply1: int = 4,
    top_k_ply2: int = 2,
) -> dict[str, Any]:
    """Trích xuất cây tìm kiếm MCTS từ lượt chạy gần nhất thành cấu trúc dict JSON-serializable."""
    if not hasattr(agent, "last_root") or agent.last_root is None:
        agent.select_action(state)

    root = agent.last_root
    if root is None or not root.children:
        return {
            "algorithm": "mcts",
            "num_simulations": getattr(agent, "num_simulations", 100),
            "c_puct": getattr(agent, "c_puct", 1.414),
            "selection_policy": getattr(agent, "selection_policy", "robust_child"),
            "tree": {
                "id": "root",
                "action": None,
                "visits": getattr(root, "visits", 0) if root else 0,
                "q_value": getattr(root, "q_value", 0.5) if root else 0.5,
                "is_best": True,
                "children": [],
            },
        }

    # Best child theo selection policy
    if getattr(agent, "selection_policy", "robust_child") == "max_value":
        best_child = max(root.children, key=lambda c: c.q_value)
    else:
        best_child = max(root.children, key=lambda c: (c.visits, c.q_value))

    # Sắp xếp các nút con tầng 1 theo visits giảm dần
    sorted_p1 = sorted(root.children, key=lambda c: (c.visits, c.q_value), reverse=True)
    top_p1 = sorted_p1[:top_k_ply1]

    c_puct = getattr(agent, "c_puct", 1.414)
    p1_nodes: list[dict[str, Any]] = []

    for i, c1 in enumerate(top_p1):
        is_best_p1 = (c1 == best_child)
        act1_str = format_action_str(c1.action) if c1.action else "None"

        # Tầng 2: Nút con của c1 (nếu có mở rộng)
        p2_nodes: list[dict[str, Any]] = []
        if c1.children:
            best_p2 = max(c1.children, key=lambda c: (c.visits, c.q_value))
            sorted_p2 = sorted(c1.children, key=lambda c: (c.visits, c.q_value), reverse=True)
            for j, c2 in enumerate(sorted_p2[:top_k_ply2]):
                is_best_p2 = is_best_p1 and (c2 == best_p2)
                act2_str = format_action_str(c2.action) if c2.action else "None"
                p2_nodes.append({
                    "id": f"ply2_{i}_{j}",
                    "action": act2_str,
                    "visits": c2.visits,
                    "value_sum": round(float(c2.value_sum), 4),
                    "q_value": round(float(c2.q_value), 4),
                    "is_best": is_best_p2,
                })

        p1_nodes.append({
            "id": f"ply1_{i}",
            "action": act1_str,
            "visits": c1.visits,
            "value_sum": round(float(c1.value_sum), 4),
            "q_value": round(float(c1.q_value), 4),
            "uct_value": round(float(c1.uct_value(c_puct)), 4),
            "is_best": is_best_p1,
            "children": p2_nodes,
        })

    return {
        "algorithm": "mcts",
        "num_simulations": getattr(agent, "num_simulations", 100),
        "c_puct": c_puct,
        "selection_policy": getattr(agent, "selection_policy", "robust_child"),
        "best_action": format_action_str(best_child.action) if best_child.action else None,
        "tree": {
            "id": "root",
            "action": None,
            "visits": root.visits,
            "q_value": round(float(root.q_value), 4),
            "is_best": True,
            "children": p1_nodes,
        },
    }


def export_mcts_tree_json(
    agent: Any,
    state: GameState,
    output_path: Union[str, Path],
    top_k_ply1: int = 4,
    top_k_ply2: int = 2,
    indent: int = 2,
) -> Path:
    """Xuất cây tìm kiếm MCTS ra file JSON."""
    data = export_mcts_tree_to_dict(agent, state, top_k_ply1=top_k_ply1, top_k_ply2=top_k_ply2)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
    return path


def plot_mcts_tree_from_json(
    json_path_or_dict: Union[str, Path, dict[str, Any]],
    output_png_path: Union[str, Path, None] = None,
    figsize: tuple[float, float] = (14.0, 7.5),
) -> Any:
    """Đọc dữ liệu cây MCTS từ JSON hoặc dict và vẽ biểu đồ cây phân cấp chuẩn bài báo khoa học."""
    import matplotlib.pyplot as plt

    if isinstance(json_path_or_dict, (str, Path)):
        with Path(json_path_or_dict).open("r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = json_path_or_dict

    tree = data.get("tree", {})
    root_visits = tree.get("visits", 0)
    root_q = tree.get("q_value", 0.5)
    p1_children = tree.get("children", [])

    fig, ax = plt.subplots(figsize=figsize, dpi=200)
    ax.set_xlim(-5.0, 105.0)
    ax.set_ylim(-2.0, 105.0)
    ax.axis("off")

    # Vẽ Nút Gốc (Root)
    rx, ry = 50.0, 92.0
    ax.text(
        rx,
        ry,
        f"ROOT (MCTS)\nN = {root_visits} visits | Q = {root_q:.3f}",
        ha="center",
        va="center",
        bbox=dict(boxstyle="round,pad=0.55", facecolor="#1e293b", edgecolor="#0f172a", lw=2.0),
        fontsize=10.5,
        fontweight="bold",
        color="white",
    )

    n_p1 = len(p1_children)
    if n_p1 == 0:
        if output_png_path:
            p_out = Path(output_png_path)
            p_out.parent.mkdir(parents=True, exist_ok=True)
            plt.savefig(p_out, bbox_inches="tight")
            plt.close(fig)
        return fig

    # Tọa độ Ply 1
    p1_span = 84.0
    p1_start = (100.0 - p1_span) / 2.0
    p1_step = p1_span / max(n_p1 - 1, 1) if n_p1 > 1 else 0.0
    p1_y = 55.0

    leaf_records: list[tuple[float, float, str, int, float, float, bool]] = []

    for i, c1 in enumerate(p1_children):
        cx = p1_start + i * p1_step if n_p1 > 1 else 50.0
        is_best_p1 = c1.get("is_best", False)
        act1 = c1.get("action", "")
        v1 = c1.get("visits", 0)
        q1 = c1.get("q_value", 0.0)
        uct1 = c1.get("uct_value", 0.0)

        arrow_col = "#16a34a" if is_best_p1 else "#64748b"
        arrow_lw = 2.5 if is_best_p1 else 1.2
        box_bg = "#dcfce7" if is_best_p1 else "#f1f5f9"
        border_col = "#15803d" if is_best_p1 else "#94a3b8"

        # Mũi tên từ Root xuống Ply 1
        ax.annotate(
            "",
            xy=(cx, p1_y + 8.5),
            xytext=(rx, ry - 6.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_col,
                lw=arrow_lw,
                linestyle="solid" if is_best_p1 else "--",
                mutation_scale=13,
            ),
        )

        short_act1 = act1 if len(act1) <= 20 else act1[:18] + ".."
        star_str = " ★ [ROBUST CHILD]" if is_best_p1 else ""
        p1_text = (
            f"{short_act1}{star_str}\n"
            f"Visits (N): {v1}\n"
            f"Mean Q: {q1:.4f} | UCT: {uct1:.3f}"
        )

        ax.text(
            cx,
            p1_y,
            p1_text,
            ha="center",
            va="center",
            bbox=dict(boxstyle="round,pad=0.45", facecolor=box_bg, edgecolor=border_col, lw=arrow_lw),
            fontsize=8.2,
            fontweight="bold" if is_best_p1 else "normal",
            color="#14532d" if is_best_p1 else "#1e293b",
        )

        # Lấy các con Ply 2
        p2_children = c1.get("children", [])
        num_p2 = len(p2_children)
        if num_p2 > 0:
            p2_span = (p1_step * 0.82) if n_p1 > 1 else 40.0
            p2_start_x = cx - p2_span / 2.0
            p2_step_x = p2_span / max(num_p2, 1)
            for j, c2 in enumerate(p2_children):
                lx = p2_start_x + (j + 0.5) * p2_step_x
                ly = 15.0
                is_best_p2 = is_best_p1 and c2.get("is_best", False)
                leaf_records.append((lx, ly, c2.get("action", ""), c2.get("visits", 0), c2.get("q_value", 0.0), cx, is_best_p2))

    # Vẽ Ply 2
    for lx, ly, act2, v2, q2, parent_x, is_best_p2 in leaf_records:
        arrow_col = "#16a34a" if is_best_p2 else "#94a3b8"
        arrow_lw = 2.0 if is_best_p2 else 0.8
        leaf_bg = "#f0fdf4" if is_best_p2 else "#f8fafc"
        border_col = "#22c55e" if is_best_p2 else "#cbd5e1"

        ax.annotate(
            "",
            xy=(lx, ly + 6.0),
            xytext=(parent_x, p1_y - 8.5),
            arrowprops=dict(
                arrowstyle="->",
                color=arrow_col,
                lw=arrow_lw,
                linestyle="solid" if is_best_p2 else ":",
                mutation_scale=10,
            ),
        )

        short_act2 = act2 if len(act2) <= 18 else act2[:16] + ".."
        leaf_text = f"{short_act2}\nN: {v2} | Q: {q2:.3f}" + (" ★" if is_best_p2 else "")

        ax.text(
            lx,
            ly,
            leaf_text,
            ha="center",
            va="center",
            bbox=dict(boxstyle="round,pad=0.35", facecolor=leaf_bg, edgecolor=border_col, lw=arrow_lw),
            fontsize=7.2,
            fontweight="bold" if is_best_p2 else "normal",
        )

    plt.title(
        "Trực quan hóa Cây tìm kiếm MCTS (Monte Carlo Tree Search)\n"
        "Xanh lá đậm (★): Nước đi được chọn (Robust Child: max lượt thăm N) | Q: Giá trị kỳ vọng chuẩn hóa [0, 1]",
        fontsize=11.5,
        fontweight="bold",
        pad=16,
    )

    if output_png_path:
        p_out = Path(output_png_path)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(p_out, bbox_inches="tight")
        plt.close(fig)

    return fig


from .dec029_tree_tracer import (  # noqa: E402
    TacticalTreeCase,
    build_dec029_signature_tree_cases,
    export_dec029_tree_trace_suite,
    plot_dec029_tree_comparison,
    trace_dec029_search_tree_d2,
)
