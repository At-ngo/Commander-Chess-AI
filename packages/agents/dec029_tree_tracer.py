"""DEC-029 Commander-Chess `depth = 2` Search-Tree Tracer (Minimax vs Alpha-Beta).

Highlights mechanics unique to Vietnamese Commander Chess (Cờ Tư Lệnh) that do not
exist in standard Chess/Xiangqi:
1. Multi-step `CompoundTurn` chains where consecutive actions belong to the SAME
   player (`MAX -> MAX -> ... -> MIN`) without decrementing `depth` until turn hand-off.
2. Mobile air-defense zones when an Engineer carries Anti-Aircraft / Missile (`DEC-029`).
3. Standoff artillery / naval `BOMBARD` (capture without displacement).
4. Multi-layer nested transport strikes (`Navy -> Tank -> Infantry`).

Exports compact JSON traces with full search counts and selected branches and 300-DPI publication comparison figures.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any

from commander_game_engine.actions import ActionType, TurnCommand
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.rules import is_commander_in_check, state_commanders_face
from commander_game_engine.engine import apply_action, apply_turn_command
from commander_game_engine.game_state import GameState, GameStatus, PieceType, Player
from commander_game_engine.move_generator import generate_legal_actions, has_legal_action

from .base import format_action_str
from .evaluation import CCHEFEvaluator
from .evaluation.material_table import CCHEF_BASE_POINTS
from .evaluation.weights import FEATURE_NAMES

TERMINAL_SCORE_BASE = 1_000_000.0


@dataclass(frozen=True)
class TacticalTreeCase:
    case_id: str
    title_vi: str
    mechanic_tag: str
    description_vi: str
    state: GameState
    setup_actions: tuple[str, ...]
    witness_action: str


def replay_dec029_setup(actions: tuple[str, ...]) -> GameState:
    """Replay named legal actions from the standard array. Never assign cargo by hand."""
    state = create_initial_state()
    for index, name in enumerate(actions, 1):
        matches = [a for a in generate_legal_actions(state) if format_action_str(a) == name]
        if len(matches) != 1:
            raise ValueError(f"DEC-029 setup action {index} is not uniquely legal: {name}")
        action = matches[0]
        result = (apply_turn_command(state, action) if isinstance(action, TurnCommand)
                  else apply_action(state, action))
        if not result.accepted or result.state is None:
            raise ValueError(f"DEC-029 setup rejected at action {index}: {name}")
        state = result.state
        state.validate_structure()
        if state_commanders_face(state) or state.game_status != GameStatus.ONGOING:
            raise ValueError(f"Invalid DEC-029 setup after action {index}: {name}")
    return state


def build_dec029_signature_tree_cases() -> list[TacticalTreeCase]:
    """Four reproducible, purpose-selected positions. Witnesses never bias search order."""
    def case(case_id: str, title: str, tag: str, description: str,
             setup: tuple[str, ...], witness: str) -> TacticalTreeCase:
        state = replay_dec029_setup(setup)
        if state.current_player != Player.RED or state.compound_turn is not None:
            raise ValueError(f"{case_id}: expected Red to begin a new turn")
        if any(is_commander_in_check(state, side) for side in (Player.RED, Player.BLUE)):
            raise ValueError(f"{case_id}: commander in check in starting position")
        if sum(format_action_str(a) == witness for a in generate_legal_actions(state)) != 1:
            raise ValueError(f"{case_id}: missing legal witness {witness}")
        return TacticalTreeCase(case_id, title, tag, description, state, setup, witness)

    red_bank = "MOVE:red_engineer_1@(4,3)->(5,3)"
    blue_bank = "MOVE:blue_engineer_2@(7,9)->(6,9)"
    blue_flank = "MOVE:blue_infantry_2@(7,10)->(6,10)"
    red_navy = "MOVE:red_navy_1@(1,1)->(5,1)"
    return [
        case(
            "case_01_compound_transport_deployment",
            "Triển khai Pháo binh trong lượt tổ hợp",
            "compound_turn_deployment",
            "Công binh Đỏ đi từ (5,3) tới (6,3) và để Pháo binh ở lại. "
            "Đỏ vẫn đi tiếp trong lượt tổ hợp, nên độ sâu còn lại chưa giảm.",
            (red_bank, blue_bank,
             "BOARD:red_artillery_1@(2,3)->(5,3)#target=red_engineer_1#carrier=red_engineer_1",
             blue_flank),
            "MOVE:red_engineer_1@(5,3)->(6,3);carry=0",
        ),
        case(
            "case_02_mobile_air_defense_dec029",
            "Công binh chở Cao xạ dọc bờ sông",
            "mobile_air_defense_dec029",
            "Khi Công binh Đỏ chở Cao xạ từ (5,3) tới (5,4), "
            "vùng phòng không mới phủ vị trí Máy bay Xanh ở (6,4).",
            (red_bank, blue_bank, "MOVE:red_anti_aircraft_1@(3,4)->(3,3)", blue_flank,
             "MOVE:red_anti_aircraft_1@(3,3)->(4,3)", "MOVE:blue_anti_aircraft_2@(8,8)->(7,8)",
             "BOARD:red_anti_aircraft_1@(4,3)->(5,3)#target=red_engineer_1#carrier=red_engineer_1",
             "MOVE:blue_aircraft_1@(10,4)->(6,4)"),
            "MOVE:red_engineer_1@(5,3)->(5,4)",
        ),
        case(
            "case_03_standoff_bombardment",
            "Pháo kích không thế chỗ",
            "standoff_bombardment",
            "Tàu chiến Đỏ ở (5,1) có thể loại Cao xạ Xanh ở (8,4) mà không đổi vị trí.",
            (red_navy, blue_bank),
            "BOMBARD:red_navy_1@(5,1)->(8,4)#target=blue_anti_aircraft_1",
        ),
        case(
            "case_04_nested_carrier_strike",
            "Bắt Tàu chiến chở Xe tăng và Bộ binh lồng nhau",
            "nested_transport_strike",
            "Tàu chiến Đỏ có thể bắt Tàu chiến Xanh ở (8,2) cùng Xe tăng "
            "và Bộ binh mà Xe tăng đang chở.",
            ("MOVE:red_engineer_2@(4,9)->(5,9)", "MOVE:blue_anti_aircraft_1@(8,4)->(9,4)",
             "MOVE:red_infantry_2@(4,10)->(5,10)", "MOVE:blue_tank_1@(8,5)->(8,3)",
             red_bank, "MOVE:blue_engineer_1@(7,3)->(7,4)", red_navy, "MOVE:blue_tank_1@(8,3)->(7,3)",
             "MOVE:red_engineer_2@(5,9)->(5,8)",
             "BOARD:blue_infantry_1@(7,2)->(7,3)#target=blue_tank_1#carrier=blue_tank_1",
             "MOVE:red_navy_1@(5,1)->(8,1)", "MOVE:blue_tank_1@(7,3)->(7,2)",
             "MOVE:red_engineer_2@(5,8)->(5,7)",
             "BOARD:blue_tank_1@(7,2)->(8,2)#target=blue_navy_2#carrier=blue_navy_2"),
            "CAPTURE:red_navy_1@(8,1)->(8,2)#target=blue_navy_2",
        ),
    ]


def _order_action_score(state: GameState, act: Any) -> float:
    """Lightweight tactical move ordering matching Alpha-Beta's MVV-LVA + compound priority."""
    if isinstance(act, TurnCommand):
        return 150.0
    atype = act.action_type
    score = 0.0
    if act.target_piece_id and act.target_piece_id in state.pieces:
        target = state.pieces[act.target_piece_id]
        actor = state.pieces.get(act.piece_id)
        if actor and target.owner != actor.owner:
            t_pts = float(CCHEF_BASE_POINTS.get(target.piece_type, 10.0))
            if target.piece_type == PieceType.COMMANDER:
                t_pts = 500.0
            # Include carried cargo value in target priority!
            for cid in target.cargo:
                cp = state.pieces.get(cid)
                if cp:
                    t_pts += float(CCHEF_BASE_POINTS.get(cp.piece_type, 10.0))
            a_pts = float(CCHEF_BASE_POINTS.get(actor.piece_type, 10.0))
            score += 1000.0 + 10.0 * t_pts - a_pts
    elif atype in (ActionType.CAPTURE, ActionType.BOMB, ActionType.BOMBARD):
        score += 900.0
    if atype in (ActionType.BOARD, ActionType.PICKUP):
        score += 120.0
    if act.end is not None:
        r, c = act.end
        score += max(0.0, 6.0 - abs(r - 5.5) - 0.5 * abs(c - 5.0))
    return score


def trace_dec029_search_tree_d2(
    state: GameState,
    evaluator: CCHEFEvaluator,
    *,
    alpha_beta: bool,
    move_ordering: bool = True,
    depth: int = 2,
    max_children_recorded_per_node: int = 6,
    case_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run an exact DEC-029 depth=2 Minimax or Alpha-Beta search and record a compact JSON trace.

    All legal nodes are searched faithfully for exact score & node counts, while `focused_tree`
    retains the Principal Variation, compound-turn chains, and representative cutoff witnesses
    with a bounded number of displayed branches.
    """
    root_player = state.current_player
    counters = {
        "nodes_visited": 0,
        "leaf_evaluations": 0,
        "terminal_leaves": 0,
        "internal_nodes": 0,
        "compound_continuation_nodes": 0,
        "beta_cutoffs": 0,
        "pruned_sibling_actions": 0,
    }

    def eval_leaf_dict(st: GameState) -> tuple[float, dict[str, float]]:
        counters["leaf_evaluations"] += 1
        rep = evaluator.evaluate_breakdown(st, root_player)
        raw = {f: round(float(rep.raw_components[f]), 3) for f in FEATURE_NAMES}
        return float(rep.total_score), raw

    def recurse(
        st: GameState,
        rem_depth: int,
        ply: int,
        alpha: float,
        beta: float,
        in_same_turn_chain: bool,
    ) -> tuple[float, list[str], dict[str, Any]]:
        counters["nodes_visited"] += 1
        maximizing = st.current_player == root_player

        if st.game_status != GameStatus.ONGOING:
            counters["terminal_leaves"] += 1
            if st.game_status == GameStatus.DRAW:
                val = 0.0
            else:
                win_p = Player.RED if st.game_status == GameStatus.RED_WIN else Player.BLUE
                val = (TERMINAL_SCORE_BASE - ply) if win_p == root_player else -(TERMINAL_SCORE_BASE - ply)
            return val, [], {
                "role": "TERMINAL",
                "player": st.current_player.value,
                "depth_remaining": rem_depth,
                "ply": ply,
                "score": round(val, 5),
            }

        # At the horizon only the presence of a legal reply matters.
        legal = list(generate_legal_actions(st)) if rem_depth > 0 else []
        if not legal and (rem_depth > 0 or not has_legal_action(st)):
            counters["terminal_leaves"] += 1
            return 0.0, [], {
                "role": "TERMINAL_NO_MOVES",
                "player": st.current_player.value,
                "depth_remaining": rem_depth,
                "ply": ply,
                "score": 0.0,
            }

        if rem_depth <= 0:
            val, raw = eval_leaf_dict(st)
            return val, [], {
                "role": "LEAF",
                "player": st.current_player.value,
                "depth_remaining": 0,
                "ply": ply,
                "score": round(val, 5),
                "cchef_raw": raw,
            }

        counters["internal_nodes"] += 1
        if in_same_turn_chain or st.compound_turn is not None:
            counters["compound_continuation_nodes"] += 1

        if alpha_beta and move_ordering:
            legal.sort(key=lambda a: _order_action_score(st, a), reverse=True)

        role_prefix = "MAX" if maximizing else "MIN"
        role_tag = f"{role_prefix}_COMPOUND" if (in_same_turn_chain or st.compound_turn is not None) else role_prefix
        if ply == 0:
            role_tag = f"{role_prefix}_ROOT"

        best_val = -math.inf if maximizing else math.inf
        best_pv: list[str] = []
        best_idx = -1
        recorded_children: list[dict[str, Any]] = []
        cutoff_info: dict[str, Any] | None = None

        cur_a, cur_b = alpha, beta
        for idx, act in enumerate(legal):
            act_str = format_action_str(act)
            res = apply_turn_command(st, act) if isinstance(act, TurnCommand) else apply_action(st, act)
            if not res.accepted or res.state is None:
                raise RuntimeError(f"Engine rejected a generated action at ply {ply}: {act_str}")
            nxt = res.state
            same_turn = nxt.current_player == st.current_player and nxt.game_status == GameStatus.ONGOING
            next_depth = rem_depth if same_turn else (rem_depth - 1)

            child_val, child_pv, child_node = recurse(
                nxt, next_depth, ply + 1, cur_a, cur_b, same_turn
            )
            child_entry = {
                "order_index": idx,
                "action": act_str,
                "same_turn_compound": same_turn,
                "score": round(child_val, 5),
                "is_best": False,
                **child_node,
            }

            improved = (child_val > best_val) if maximizing else (child_val < best_val)
            if best_idx == -1 or improved:
                best_val = child_val
                best_pv = [act_str, *child_pv]
                best_idx = len(recorded_children)

            recorded_children.append(child_entry)

            if alpha_beta:
                if maximizing:
                    if best_val > cur_a:
                        cur_a = best_val
                else:
                    if best_val < cur_b:
                        cur_b = best_val
                if cur_b <= cur_a:
                    remaining = len(legal) - idx - 1
                    if remaining > 0:
                        counters["beta_cutoffs"] += 1
                        counters["pruned_sibling_actions"] += remaining
                        child_entry["triggered_cutoff"] = True
                        cutoff_info = {
                            "trigger_action": act_str,
                            "trigger_index": idx,
                            "alpha_at_cutoff": round(cur_a, 5),
                            "beta_at_cutoff": round(cur_b, 5),
                            "pruned_remaining_count": remaining,
                            "sample_pruned_actions": [
                                format_action_str(p_act) for p_act in legal[idx + 1 : idx + 4]
                            ],
                        }
                    break

        if 0 <= best_idx < len(recorded_children):
            recorded_children[best_idx]["is_best"] = True

        # Compact JSON serialization: preserve 100% of PV path, cutoff witness, up to 2 compound witnesses,
        # and truncate deep sub-children on non-PV branches at ply >= 1 so files stay ~25-100 KB.
        cap = max_children_recorded_per_node if ply == 0 else min(3, max_children_recorded_per_node)
        must_keep: set[int] = set()
        compound_kept = 0
        for i, c in enumerate(recorded_children):
            if (c.get("is_best") or c.get("triggered_cutoff") or
                    (ply == 0 and c["action"] == (case_meta or {}).get("witness_action"))):
                must_keep.add(i)
            elif c.get("same_turn_compound") and compound_kept < 2:
                must_keep.add(i)
                compound_kept += 1

        kept: list[dict[str, Any]] = []
        for i, c in enumerate(recorded_children):
            if i in must_keep or len(kept) < cap:
                if not c.get("is_best") and ply >= 1 and "children" in c and len(c["children"]) > 2:
                    c = {**c, "children": c["children"][:2]}
                kept.append(c)
        omitted = len(recorded_children) - len(kept)

        node_dict: dict[str, Any] = {
            "role": role_tag,
            "player": st.current_player.value,
            "depth_remaining": rem_depth,
            "ply": ply,
            "legal_actions_total": len(legal),
            "explored_actions": len(recorded_children),
            "omitted_explored_siblings": omitted,
            "score": round(best_val, 5),
            "children": kept,
        }
        if alpha_beta:
            node_dict["window_enter"] = [
                None if math.isinf(alpha) else round(alpha, 5),
                None if math.isinf(beta) else round(beta, 5),
            ]
        if cutoff_info is not None:
            node_dict["cutoff"] = cutoff_info
        return best_val, best_pv, node_dict

    best_score, pv_actions, tree_root = recurse(
        state, depth, 0, -math.inf, math.inf, state.compound_turn is not None
    )

    return {
        **(case_meta or {}),
        "algorithm": "AlphaBeta" if alpha_beta else "Minimax",
        "move_ordering": bool(alpha_beta and move_ordering),
        "target_depth": depth,
        "root_perspective": root_player.value,
        "best_action": pv_actions[0] if pv_actions else None,
        "best_score": round(best_score, 6),
        "root_value": best_score,
        "principal_variation": pv_actions,
        "summary_metrics": counters,
        "focused_tree": tree_root,
    }


def plot_dec029_tree_comparison(
    minimax_trace: dict[str, Any],
    alphabeta_trace: dict[str, Any],
    output_png_path: Path | str,
    *,
    dpi: int = 300,
) -> Path:
    """Render a 300-DPI side-by-side figure comparing Minimax vs Alpha-Beta on a DEC-029 case."""
    import matplotlib.pyplot as plt

    out_path = Path(output_png_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(15.5, 7.6), dpi=dpi)
    title = minimax_trace.get("title_vi") or minimax_trace.get("case_id", "DEC-029 Tactical Tree")

    for ax, trace, accent in (
        (ax_l, minimax_trace, "#1d4ed8"),
        (ax_r, alphabeta_trace, "#047857"),
    ):
        ax.set_xlim(0, 100)
        ax.set_ylim(0, 100)
        ax.axis("off")

        alg = trace["algorithm"]
        sm = trace["summary_metrics"]
        root = trace["focused_tree"]
        def short(action: str) -> str:
            return action.split("#")[0].replace(";carry=0", " (tách)").replace("->", "→")

        pv_str = "  /  ".join(short(a) for a in trace["principal_variation"][:4])

        header = (
            f"{alg} (depth={trace['target_depth']})\n"
            f"Best: {short(trace['best_action'])} | Score: {trace['best_score']:+.4f}\n"
            f"Visited: {sm['nodes_visited']:,} | Leaves: {sm['leaf_evaluations']:,} | "
            f"Compound nodes: {sm['compound_continuation_nodes']:,} | Cutoffs: {sm['beta_cutoffs']:,}"
        )
        ax.text(
            50,
            92,
            header,
            ha="center",
            va="center",
            fontsize=8.8,
            fontweight="bold",
            color="white",
            bbox=dict(boxstyle="round,pad=0.5", facecolor=accent, edgecolor="#0f172a", lw=1.6),
        )

        def returned_value(node):
            # A fail-low child may have no local cutoff if all its MIN replies cut off.
            # Display the returned number, which can be a bound, not an exact branch value.
            return f"{node['score']:+.4f}"

        def sample(node, count):
            def priority(child):
                return (not child.get("is_best"), child["action"] != trace.get("witness_action"),
                        not child.get("triggered_cutoff"), not child.get("cutoff"), child["order_index"])
            chosen = sorted(node.get("children", []), key=priority)[:count]
            return sorted(chosen, key=lambda c: c["order_index"])

        children = sample(root, 4)
        n_c = len(children)
        if n_c == 0:
            continue
        xs = [14 + i * (72 / max(n_c - 1, 1)) if n_c > 1 else 50 for i in range(n_c)]
        y_mid = 56
        y_bot = 20

        for cx, ch in zip(xs, children):
            is_best = ch.get("is_best", False)
            same_turn = ch.get("same_turn_compound", False)
            role_lbl = "MAX (Tổ hợp)" if same_turn else ch.get("role", "MIN")
            act_short = short(ch["action"]).replace("@", "\n").replace("red_", "")
            box_fc = "#dcfce7" if is_best else ("#fef3c7" if same_turn else "#f1f5f9")
            edge_c = "#15803d" if is_best else ("#d97706" if same_turn else "#64748b")

            ax.annotate(
                "",
                xy=(cx, y_mid + 8),
                xytext=(50, 84),
                arrowprops=dict(arrowstyle="->", lw=2.2 if is_best else 1.1, color=edge_c),
            )
            cutoff_mark = "\n[β≤α]" if ch.get("cutoff") else ""
            ax.text(
                cx,
                y_mid,
                f"{act_short}{' ★' if is_best else ''}\n[{role_lbl}]\n{returned_value(ch)}{cutoff_mark}",
                ha="center",
                va="center",
                fontsize=7.6,
                fontweight="bold" if is_best else "normal",
                bbox=dict(boxstyle="round,pad=0.4", facecolor=box_fc, edgecolor=edge_c, lw=1.6 if is_best else 1.0),
            )

            sub_children = sample(ch, 2)
            for s_idx, sub in enumerate(sub_children):
                sx = cx + (s_idx - 0.5) * 11 if len(sub_children) == 2 else cx
                s_best = is_best and sub.get("is_best", False)
                s_act = short(sub["action"]).split("@")[-1].replace("→", "\n→").replace(" (tách)", "*")
                s_cut = " ✂" if sub.get("triggered_cutoff") else ""
                ax.annotate(
                    "",
                    xy=(sx, y_bot + 6),
                    xytext=(cx, y_mid - 8),
                    arrowprops=dict(
                        arrowstyle="->",
                        lw=1.7 if s_best else 0.9,
                        color="#15803d" if s_best else "#94a3b8",
                        linestyle="solid" if s_best else "--",
                    ),
                )
                ax.text(
                    sx,
                    y_bot,
                    f"{s_act}{s_cut}\n{returned_value(sub)}",
                    ha="center",
                    va="center",
                    fontsize=6.9,
                    bbox=dict(
                        boxstyle="round,pad=0.3",
                        facecolor="#f0fdf4" if s_best else "#f8fafc",
                        edgecolor="#22c55e" if s_best else "#cbd5e1",
                    ),
                )

            if ch.get("cutoff"):
                pruned_cnt = ch["cutoff"]["pruned_remaining_count"]
                ax.text(
                    cx,
                    7,
                    f"✂ Đã cắt bỏ {pruned_cnt} nhánh con",
                    ha="center",
                    va="center",
                    fontsize=7.2,
                    color="#b91c1c",
                    fontweight="bold",
                )

        ax.text(
            50,
            2,
            f"PV: {pv_str}\nMột số nhánh được chọn. Điểm trả về của Alpha–Beta có thể là cận.",
            ha="center",
            va="center",
            fontsize=7.5,
            style="italic",
            color="#334155",
        )

    mm_leaves = max(1, minimax_trace["summary_metrics"]["leaf_evaluations"])
    ab_leaves = alphabeta_trace["summary_metrics"]["leaf_evaluations"]
    saved_pct = 100.0 * (1.0 - ab_leaves / mm_leaves)
    fig.suptitle(
        f"{title}\nDEC-029 · d={minimax_trace['target_depth']} · Điểm gốc Minimax và Alpha–Beta "
        f"({minimax_trace['best_score']:+.4f}, {alphabeta_trace['best_score']:+.4f}) | "
        f"Alpha–Beta giảm {saved_pct:.2f}% số lần chấm lá ({mm_leaves:,} → {ab_leaves:,})",
        fontsize=11,
        fontweight="bold",
        y=0.99,
    )
    fig.tight_layout(rect=[0, 0, 1, 0.93])
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    return out_path


def export_dec029_tree_trace_suite(
    evaluator: CCHEFEvaluator,
    output_dir: Path | str,
    *,
    mode: str = "both",
    depth: int = 2,
) -> list[dict[str, Any]]:
    """Export JSON traces (and comparison PNGs when `mode in ('both', 'alphabeta')`) for all 4 signature cases."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = build_dec029_signature_tree_cases()
    summary_rows: list[dict[str, Any]] = []

    for case in cases:
        meta = {
            "case_id": case.case_id,
            "title_vi": case.title_vi,
            "mechanic_tag": case.mechanic_tag,
            "description_vi": case.description_vi,
            "setup_actions": list(case.setup_actions),
            "witness_action": case.witness_action,
        }
        mm_trace = trace_dec029_search_tree_d2(
            case.state, evaluator, alpha_beta=False, depth=depth, case_meta=meta
        )
        ab_trace = (
            trace_dec029_search_tree_d2(
                case.state, evaluator, alpha_beta=True, move_ordering=True, depth=depth, case_meta=meta
            )
            if mode in ("both", "alphabeta")
            else None
        )

        if mode in ("both", "minimax"):
            mm_path = out_dir / f"minimax_d{depth}__{case.case_id}.json"
            mm_path.write_text(json.dumps(mm_trace, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        if ab_trace is not None:
            ab_path = out_dir / f"alphabeta_d{depth}__{case.case_id}.json"
            ab_path.write_text(json.dumps(ab_trace, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            png_path = out_dir / f"compare_tree_d{depth}__{case.case_id}.png"
            plot_dec029_tree_comparison(mm_trace, ab_trace, png_path)

        mm_leaves = mm_trace["summary_metrics"]["leaf_evaluations"]
        ab_leaves = ab_trace["summary_metrics"]["leaf_evaluations"] if ab_trace else None
        summary_rows.append({
            "case_id": case.case_id,
            "mechanic_tag": case.mechanic_tag,
            "title_vi": case.title_vi,
            "minimax_best_action": mm_trace["best_action"],
            "minimax_best_score": mm_trace["best_score"],
            "minimax_nodes_visited": mm_trace["summary_metrics"]["nodes_visited"],
            "minimax_leaf_evaluations": mm_leaves,
            "minimax_compound_nodes": mm_trace["summary_metrics"]["compound_continuation_nodes"],
            **(
                {
                    "alphabeta_best_action": ab_trace["best_action"],
                    "alphabeta_best_score": ab_trace["best_score"],
                    "score_exact_match": mm_trace["root_value"] == ab_trace["root_value"],
                    "alphabeta_nodes_visited": ab_trace["summary_metrics"]["nodes_visited"],
                    "alphabeta_leaf_evaluations": ab_leaves,
                    "alphabeta_beta_cutoffs": ab_trace["summary_metrics"]["beta_cutoffs"],
                    "leaf_reduction_pct": round(100.0 * (1.0 - ab_leaves / max(1, mm_leaves)), 2),
                }
                if ab_trace is not None
                else {}
            ),
        })
    return summary_rows


__all__ = [
    "TacticalTreeCase",
    "build_dec029_signature_tree_cases",
    "export_dec029_tree_trace_suite",
    "plot_dec029_tree_comparison",
    "replay_dec029_setup",
    "trace_dec029_search_tree_d2",
]
