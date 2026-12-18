"""Comprehensive verification of the restructured DEC-029 experiment architecture.

Tests:
1. 100-position balanced DEC-029 Opening Suite integrity & Fishtest-style paired
   color-swapped handoff in `run_head_to_head` (eliminating duplicate deterministic games).
2. Structured `01..05` run directory layout and `05_game_records` stratification by
   who played Red first vs Blue second and 4 outcome buckets (`do_thang`, `do_thua`,
   `hoa`, `cham_tran`).
3. DEC-029 `depth = 2` Minimax vs Alpha-Beta Search-Tree JSON Tracer & 300-DPI
   comparison plots on 4 signature Commander-Chess tactical cases (including `CompoundTurn`).
4. Split Main (`07..11`) and Research (`08..11_research`) YAML configs & notebooks.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import pandas as pd
import pytest

_ROOT = Path(__file__).resolve().parent.parent
for _p in (_ROOT / "packages", _ROOT / "research" / "experiments", _ROOT / "research" / "training"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from commander_game_engine import native_backend
from agents import native_search
from agents.dec029_tree_tracer import export_dec029_tree_trace_suite
from agents.evaluation import CCHEFEvaluator
from common.config import load_experiment_config
from common.data_logger import ExperimentLogger
from common.match_runner import MatchResult
from common.tournament import load_opening_suite, run_head_to_head


@pytest.fixture(autouse=True)
def _enable_cpp(monkeypatch: pytest.MonkeyPatch) -> None:
    native = pytest.importorskip("commander_game_engine_native")
    monkeypatch.setattr(native_backend, "_native", native, raising=False)
    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")
    monkeypatch.setattr(native_search, "SEARCH_BACKEND", "cpp")
    monkeypatch.setattr(native_search, "EVALUATOR_BACKEND", "cpp")


def test_dec029_100_opening_suite_and_paired_handoff() -> None:
    suite_rel = "research/datasets/openings/dec029_opening_suite_100.json"
    openings = load_opening_suite(suite_rel, expected_rules_version="DEC-029")
    assert openings is not None and len(openings) == 100
    assert len({o["state_hash"] for o in openings}) == 100
    assert {o["family"] for o in openings} == {
        "transport_engineer",
        "naval_coastal",
        "ford_crossing",
        "central_air_defense",
    }
    for entry in openings:
        assert entry["side_to_move"] == "red"
        assert abs(float(entry["h6_score_red"])) <= 0.12
        assert abs(float(entry["raw_material_diff"])) <= 10.0

    ref_ev = load_experiment_config("09_test_heuristic_agent")["reference_evaluator"]
    ab_cfg = {"depth": 2, "max_nodes": 5000, "move_ordering": True, "tie_breaking": "deterministic", "evaluator_config": ref_ev}
    mm_cfg = {"depth": 1, "max_nodes": 2000, "tie_breaking": "deterministic", "evaluator_config": ref_ev}

    matches = run_head_to_head(
        "alphabeta",
        "minimax",
        games_per_pair=4,
        side_balance=True,
        max_turns=6,
        config_a=ab_cfg,
        config_b=mm_cfg,
        agent_a_label="AlphaBeta_d2",
        agent_b_label="Minimax_d1",
        opening_suite=openings[:2],
        show_progress=False,
        max_workers=1,
    )
    assert len(matches) == 4
    # Pair 0 (games 0 & 1) uses opening 1 with swapped Red/Blue agents.
    assert matches[0].opening_id == "dec029_open_001" and matches[1].opening_id == "dec029_open_001"
    assert matches[0].red_agent == "AlphaBeta_d2" and matches[1].red_agent == "Minimax_d1"
    # Pair 1 (games 2 & 3) uses opening 2 and produces a distinct board trajectory from Pair 0!
    assert matches[2].opening_id == "dec029_open_002" and matches[3].opening_id == "dec029_open_002"
    assert matches[0].moves[0].state_hash != matches[2].moves[0].state_hash


def test_structured_01_to_05_layout_and_red_blue_outcome_folders(tmp_path: Path) -> None:
    run_dir = tmp_path / "11_test_alphabeta_agent" / "run_demo"
    logger = ExperimentLogger(run_dir, allow_overwrite=True, structured_layout=True)

    logger.save_resolved_config({"experiment_id": "11_test_alphabeta_agent", "rules_version": "DEC-029"})
    assert (run_dir / "01_metadata" / "resolved_config.json").is_file()

    def _dummy_match(idx: int, red: str, blue: str, slot_a: str, status: str, winner: str | None, reason: str) -> MatchResult:
        return MatchResult(
            match_id=f"m_{idx}",
            red_agent=red,
            blue_agent=blue,
            seed=2026 + idx,
            winner=winner,
            reason=reason,
            completed=(status == "completed"),
            turn_count=42,
            action_count=84,
            final_scores={"red": 50, "blue": 30},
            duration_ms=120.0,
            result_status=status,
            slot_a_side=slot_a,
            opening_id=f"dec029_open_{idx:03d}",
            opening_family="ford_crossing",
            opening_prefix_turns=2,
        )

    matches = [
        _dummy_match(1, "AlphaBeta_d3", "Minimax_d2", "red", "completed", "red", "CHECKMATE"),
        _dummy_match(2, "AlphaBeta_d3", "Minimax_d2", "red", "completed", "blue", "COMMANDER_CAPTURED"),
        _dummy_match(3, "Minimax_d2", "AlphaBeta_d3", "blue", "completed", "draw", "STALEMATE"),
        _dummy_match(4, "Minimax_d2", "AlphaBeta_d3", "blue", "truncated", None, "MAX_MOVES_EXCEEDED"),
    ]
    saved = logger.save_game_records(matches, run_id="run_demo")
    assert len(saved) == 4
    games_csv = logger.save_games_csv(matches, run_id="run_demo")
    assert games_csv == run_dir / "02_tables" / "games.csv"

    pair_base = run_dir / "05_records" / "default__AlphaBeta_d3_vs_Minimax_d2"
    ab_red_dir = pair_base / "Do_AlphaBeta_d3__Xanh_Minimax_d2"
    mm_red_dir = pair_base / "Do_Minimax_d2__Xanh_AlphaBeta_d3"

    for side_dir in (ab_red_dir, mm_red_dir):
        for bucket in ("do_thang", "do_thua", "hoa", "cham_tran"):
            assert (side_dir / bucket).is_dir()

    assert len(list((ab_red_dir / "do_thang").glob("*.json"))) == 1
    assert len(list((ab_red_dir / "do_thua").glob("*.json"))) == 1
    assert len(list((mm_red_dir / "hoa").glob("*.json"))) == 1
    assert len(list((mm_red_dir / "cham_tran").glob("*.json"))) == 1

    df = pd.read_csv(games_csv)
    assert list(df["opening_id"]) == [f"dec029_open_{i:03d}" for i in range(1, 5)]
    for rel_path in df["game_record_path"]:
        assert (run_dir / rel_path).is_file()


def test_dec029_depth2_tree_tracer_json_and_plots(tmp_path: Path) -> None:
    ref_ev = load_experiment_config("09_test_heuristic_agent")["reference_evaluator"]
    evaluator = CCHEFEvaluator(ref_ev)
    trees_dir = tmp_path / "04_tree_traces"

    rows = export_dec029_tree_trace_suite(evaluator, trees_dir, mode="both", depth=2)
    assert len(rows) == 4

    by_id = {r["case_id"]: r for r in rows}
    assert by_id["case_01_compound_transport_deployment"]["minimax_compound_nodes"] > 0

    for row in rows:
        cid = row["case_id"]
        assert row["score_exact_match"] is True
        assert row["alphabeta_leaf_evaluations"] < row["minimax_leaf_evaluations"]
        assert row["alphabeta_beta_cutoffs"] > 0

        mm_json = trees_dir / f"minimax_d2__{cid}.json"
        ab_json = trees_dir / f"alphabeta_d2__{cid}.json"
        cmp_png = trees_dir / f"compare_tree_d2__{cid}.png"
        assert mm_json.is_file() and mm_json.stat().st_size < 150_000
        assert ab_json.is_file() and ab_json.stat().st_size < 150_000
        assert cmp_png.is_file() and cmp_png.stat().st_size > 5_000


def test_all_nine_main_and_research_configs_and_notebooks_valid() -> None:
    active_ids = [
        "07_test_random_agent",
        "08_test_rules_agent",
        "08_test_rules_agent_research",
        "09_test_heuristic_agent",
        "09_test_heuristic_agent_research",
        "10_test_minimax_agent",
        "10_test_minimax_agent_research",
        "11_test_alphabeta_agent",
        "11_test_alphabeta_agent_research",
    ]
    exp_dir = _ROOT / "research" / "experiments"
    for eid in active_ids:
        cfg = load_experiment_config(eid)
        assert cfg["status"] == "active"
        assert cfg["opening_suite_path"] == "research/datasets/openings/dec029_opening_suite_100.json"
        assert "stress_games_per_pair" not in cfg
        if eid == "08_test_rules_agent":
            assert all(p[0] != "stress" for p in cfg["pairs"]) and len(cfg["pairs"]) == 4
        if eid == "08_test_rules_agent_research":
            assert len(cfg["pairs"]) == 2

        nb_path = exp_dir / f"{eid}.ipynb"
        assert nb_path.is_file(), f"Missing notebook {nb_path}"
        nb = json.loads(nb_path.read_text(encoding="utf-8"))
        for idx, cell in enumerate(nb["cells"]):
            if cell["cell_type"] == "code":
                ast.parse("".join(cell["source"]), filename=f"{nb_path.name}:cell_{idx}")
