"""End-to-end verification of DEC-029 Texel corpus generation, fitting, and promotion."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys

import pandas as pd
import pytest
import yaml

_ROOT = Path(__file__).resolve().parent.parent
for _p in (_ROOT / "packages", _ROOT / "research" / "experiments", _ROOT / "research" / "training"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from commander_game_engine import native_backend
from commander_game_engine.engine import apply_action
from commander_game_engine.game_state import GameStatus, Piece, PieceType, Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions
from commander_game_engine.native_backend import encode_state

from agents import native_search
from agents.evaluation import CCHEFEvaluator
from agents.evaluation.weights import FEATURE_NAMES
from common.config import load_experiment_config
from common.pst_candidates import make_pst_candidates
from common.texel import fit_h6_corpus, fit_minimax_corpus, fit_pst_corpus, minimax_profile
import generate_texel_corpus as gtc


@pytest.fixture(autouse=True)
def _use_cpp_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    native = pytest.importorskip("commander_game_engine_native")
    monkeypatch.setattr(native_backend, "_native", native, raising=False)
    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")
    monkeypatch.setattr(native_search, "SEARCH_BACKEND", "cpp")
    monkeypatch.setattr(native_search, "EVALUATOR_BACKEND", "cpp")


def _make_near_terminal_position(red_wins: bool, offset_col: int) -> tuple[float, list[dict]]:
    """Construct 8 genuinely distinct legal DEC-029 ongoing states via real engine moves."""
    state = create_initial_state()
    legal0 = generate_legal_actions(state)
    state = apply_action(state, legal0[(offset_col * 3) % len(legal0)]).state
    legal1 = generate_legal_actions(state)
    state = apply_action(state, legal1[(offset_col * 5 + 1) % len(legal1)]).state

    ev = CCHEFEvaluator(load_experiment_config("09_test_heuristic_agent")["reference_evaluator"])
    is_term, raw_map, phase_ratios = gtc._evaluate_raw_red(state, ev)
    assert not is_term and state.game_status == GameStatus.ONGOING

    red_result = 1.0 if red_wins else 0.0
    row = {
        "game_id": f"g_{offset_col:03d}",
        "state_hash": gtc.canonical_state_hash(state),
        "result_status": "completed",
        "red_result": red_result,
        **raw_map,
        **phase_ratios,
        "state_json": json.dumps(encode_state(state), separators=(",", ":")),
    }
    return red_result, [row]


def test_end_to_end_static_pst_minimax_leaf_and_yaml_promotion(tmp_path: Path) -> None:
    """Verify EXP-09 static/PST Texel -> EXP-10 Minimax PV-leaf Texel -> YAML promotion."""
    exp09_cfg = load_experiment_config("09_test_heuristic_agent")
    rules_version = exp09_cfg["rules_version"]
    reference_ev = exp09_cfg["reference_evaluator"]

    # 1. Build paired completed games and verify split + hash deduplication contract.
    completed_games = []
    for idx in range(8):
        red_result, rows = _make_near_terminal_position(red_wins=(idx % 3 != 0), offset_col=idx)
        completed_games.append({
            "game_id": f"g_{idx:03d}",
            "pair_group": idx // 2,
            "status": "completed",
            "red_result": red_result,
            "rows": rows,
        })

    splits = gtc._assign_pair_splits(completed_games, seed=2026, val_ratio=0.25, test_ratio=0.0)
    fit_df, test_df, _ = gtc._dedup_and_split_rows(completed_games, splits)
    assert test_df.empty
    assert set(fit_df["split"]) == {"tuning", "validation"}
    assert not (
        set(fit_df.loc[fit_df["split"].eq("tuning"), "state_hash"])
        & set(fit_df.loc[fit_df["split"].eq("validation"), "state_hash"])
    )

    static_csv = tmp_path / "static_samples.csv"
    fit_df.to_csv(static_csv, index=False)
    static_manifest_path = tmp_path / "static_manifest.json"
    static_manifest_path.write_text(
        json.dumps({
            "rules_version": rules_version,
            "perspective": "red",
            "sample_kind": "static",
            "samples_csv": static_csv.name,
            "samples_sha256": sha256(static_csv.read_bytes()).hexdigest(),
        }),
        encoding="utf-8",
    )

    # 2. EXP-09: Fit H6 weights and 1/2-phase PST multipliers on the static corpus.
    h6_report = fit_h6_corpus(static_manifest_path, reference_ev, rules_version=rules_version)
    assert abs(sum(h6_report["candidate_evaluator"]["weights"].values()) - 1.0) < 1e-8

    pst_cands = make_pst_candidates(h6_report["candidate_evaluator"], None, rules_version=rules_version)
    pst1_report = fit_pst_corpus(static_manifest_path, pst_cands["H6_PST_1phase"], rules_version=rules_version)
    assert "midgame" in pst1_report["multipliers"]

    cand_configs_path = tmp_path / "candidate_configs.json"
    cand_configs_path.write_text(
        json.dumps({
            "H6_texel": {
                "candidate_id": "H6_texel",
                "rules_version": rules_version,
                "source_run_id": "exp09_unit_run",
                "evaluator": {
                    **h6_report["candidate_evaluator"],
                    "agent_config_id": "H6_texel",
                    "weight_config_id": "H6_texel",
                },
            }
        }),
        encoding="utf-8",
    )

    # 3. EXP-10: Extract exact Minimax PV-leaf corpus using EXP-09 candidate & fit leaf Texel.
    leaf_out = gtc.generate_minimax_leaf_corpus(
        static_manifest_path=static_manifest_path,
        output_dir=tmp_path / "leaf_corpus",
        candidate_configs_path=cand_configs_path,
        candidate_id="H6_texel",
        workers=1,
        chunk_size=4,
        seed=2026,
    )
    leaf_manifest_path = Path(leaf_out["manifest_path"])
    assert leaf_manifest_path.is_file()

    exp10_cfg = load_experiment_config("10_test_minimax_agent")
    mm_search_cfg = {
        **deepcopy(exp10_cfg["agent_configs"]["minimax"]),
        **deepcopy(exp10_cfg["search_agent"]),
        "evaluator_config": json.loads(cand_configs_path.read_text(encoding="utf-8"))["H6_texel"]["evaluator"],
    }
    assert leaf_out["search_profile"] == minimax_profile(mm_search_cfg)

    leaf_fit_report = fit_minimax_corpus(leaf_manifest_path, mm_search_cfg, rules_version=rules_version)
    assert leaf_fit_report["sample_kind"] == "minimax_leaf"
    assert abs(sum(leaf_fit_report["candidate_evaluator"]["weights"].values()) - 1.0) < 1e-8

    exp10_run_dir = tmp_path / "exp10_texel_run01"
    exp10_run_dir.mkdir()
    leaf_fit_report["selected_evaluator_from_exp09"] = json.loads(
        cand_configs_path.read_text(encoding="utf-8")
    )["H6_texel"]
    exp10_artifact = exp10_run_dir / "minimax_texel_candidate.json"
    exp10_artifact.write_text(json.dumps(leaf_fit_report), encoding="utf-8")

    # 4. Promote EXP-10 search-leaf evaluator into a copy of experiment_config.yaml for EXP-10 & EXP-11.
    src_yaml = _ROOT / "research" / "experiments" / "common" / "experiment_config.yaml"
    tmp_yaml = tmp_path / "experiment_config.yaml"
    shutil.copyfile(src_yaml, tmp_yaml)

    promoted = gtc.promote_evaluator_to_yaml(
        exp10_artifact,
        yaml_path=tmp_yaml,
        cchef_stage="test",
        minimax_stage="benchmark",
    )
    assert promoted["candidate_id"] == "H6_texel_minimax_leaf_texel"
    assert promoted["source_run_id"] == "exp10_texel_run01"

    parsed_yaml = yaml.safe_load(tmp_yaml.read_text(encoding="utf-8"))
    assert parsed_yaml["selected_evaluator"]["candidate_id"] == "H6_texel_minimax_leaf_texel"
    assert parsed_yaml["experiments"]["09_test_heuristic_agent"]["cchef_stage"] == "test"
    assert parsed_yaml["experiments"]["10_test_minimax_agent"]["minimax_stage"] == "benchmark"
    assert set(parsed_yaml["selected_evaluator"]["evaluator"]["weights"].keys()) == set(FEATURE_NAMES)


def test_single_selfplay_game_simulation_respects_dec029_contract() -> None:
    """Smoke test one short DEC-029 self-play worker call on C++ native backend."""
    exp09_cfg = load_experiment_config("09_test_heuristic_agent")
    ref_ev = exp09_cfg["reference_evaluator"]
    presets = gtc._teacher_presets(ref_ev)["fast_ab_d2"]
    r_spec, b_spec = presets[0][0:2], presets[0][2:4]

    out = gtc._simulate_static_game({
        "game_id": "smoke_sp_0",
        "pair_group": 0,
        "seed": 2026,
        "opening_seed": 2026,
        "reference_evaluator": ref_ev,
        "red_spec": r_spec,
        "blue_spec": b_spec,
        "min_opening_turns": 1,
        "max_opening_turns": 2,
        "opening_top_k": 5,
        "opening_temperature": 0.1,
        "max_turns": 6,
        "max_samples_per_game": 4,
        "quiet_only": True,
    })
    assert out["status"] in {"completed", "truncated"}
    if out["status"] == "truncated":
        assert out["rows"] == []
