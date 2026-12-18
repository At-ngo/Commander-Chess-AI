"""Generate DEC-029 Texel tuning corpora (static & Minimax PV-leaf) and promote evaluators.

Workflow supported for research experiments EXP-09 -> EXP-10 -> EXP-11:
1. `static` mode (before EXP-09 tuning):
   Runs multi-process C++ self-play games under DEC-029 with controlled opening
   diversification, paired color-swapped game grouping (preventing prefix leakage
   across splits), strict exclusion of truncated/incomplete games, quiet-turn
   sampling, and global `state_hash` deduplication. Writes:
   - `static_samples.csv` (`tuning` + `validation`, compatible with both H6/H7
     `texel_corpus_manifest` and 1/2-phase `pst_texel_corpus_manifest`)
   - `heldout_test_samples.csv` (kept outside the fitting CSV as required by `texel.py`)
   - `static_manifest.json` (SHA-256 verified)
   - `generation_summary.json`

2. `minimax_leaf` mode (after EXP-09 tuning, before EXP-10 `texel_validation`):
   Reads sampled root positions from `static_manifest.json`, loads the approved
   EXP-09 evaluator, traces the exact C++ Minimax Principal Variation (`depth -> 0`,
   handling compound turns) under `10_test_minimax_agent`'s `MINIMAX_BASE_CFG`,
   evaluates raw CCHEF features at each reached non-terminal PV leaf from Red's
   perspective, and writes `minimax_leaf_samples.csv` + `minimax_leaf_manifest.json`
   with the exact `common.texel.minimax_profile(...)` signature.

3. `promote` mode:
   Promotes a selected candidate from EXP-09 (`candidate_configs.json`) or from
   EXP-10 (`minimax_texel_candidate.json`) into `selected_evaluator` inside
   `research/experiments/common/experiment_config.yaml` so EXP-10 benchmark and
   EXP-11 share the exact locked evaluator without confounding variables.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from copy import deepcopy
from hashlib import blake2b, sha256
import json
import math
import multiprocessing
import os
from pathlib import Path
import random
import sys
import time
from typing import Any

# Force C++ native backend before importing engine or agent packages.
os.environ.setdefault("COMMANDER_CHESS_ENGINE", "cpp")
os.environ.setdefault("COMMANDER_CHESS_SEARCH", os.environ["COMMANDER_CHESS_ENGINE"])
os.environ.setdefault("COMMANDER_CHESS_EVALUATOR", os.environ["COMMANDER_CHESS_SEARCH"])
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _SCRIPT_DIR.parent.parent
_PACKAGES_DIR = _PROJECT_ROOT / "packages"
_EXPERIMENTS_DIR = _PROJECT_ROOT / "research" / "experiments"
for _p in (_PACKAGES_DIR, _EXPERIMENTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import pandas as pd
import yaml

from commander_game_engine import native_backend
from commander_game_engine.actions import TurnCommand
from commander_game_engine.engine import apply_action, apply_turn_command, preview_action
from commander_game_engine.game_state import GameState, GameStatus, PieceType, Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions
from commander_game_engine.native_backend import decode_state, encode_state
from commander_game_engine.rules import is_commander_in_check

from agents import native_search
from agents.alpha_beta_agent import AlphaBetaAgent
from agents.base import BaseAgent, format_action_str
from agents.evaluation import CCHEFEvaluator
from agents.evaluation.weights import FEATURE_NAMES, compute_observable_phase
from agents.heuristic_agent import HeuristicAgent
from agents.minimax_agent import MinimaxAgent
from agents.native_search import cchef_config
from agents.rule_based_agent import RuleBasedAgent
from common.config import load_experiment_config
from common.texel import minimax_profile


def _ensure_cpp_backend_if_available() -> bool:
    """Activate native C++ engine/search/evaluator even if modules were imported earlier."""
    if os.environ.get("COMMANDER_CHESS_ENGINE") == "python":
        return False
    try:
        import commander_game_engine_native as native
    except ImportError:
        return False
    if not getattr(native, "supports_profiled_search", False):
        return False
    native_backend._native = native
    native_backend.ENGINE_BACKEND = "cpp"
    native_search.SEARCH_BACKEND = "cpp"
    native_search.EVALUATOR_BACKEND = "cpp"
    return True

CSV_COLUMNS: tuple[str, ...] = (
    "split",
    "game_id",
    "state_hash",
    "result_status",
    "red_result",
    *FEATURE_NAMES,
    "opening",
    "middlegame",
    "endgame",
    "state_json",
)

_AB_FAST_PROFILE = {
    "iterative_deepening": True,
    "transposition_table": True,
    "killer_history": True,
    "pvs": True,
}


def canonical_state_hash(state: GameState) -> str:
    """Order-independent canonical state hash capturing all rule- & eval-relevant fields."""
    pieces = tuple(
        sorted(
            (
                p.id,
                p.piece_type.value,
                p.owner.value,
                p.position[0] if p.position is not None else -1,
                p.position[1] if p.position is not None else -1,
                p.carried_by or "",
                tuple(p.cargo),
                int(p.is_heroic),
            )
            for p in state.pieces.values()
        )
    )
    ct = state.compound_turn
    ct_token = (
        (ct.root_transport_id, tuple(ct.origin), ct.actions_used, tuple(sorted(ct.acted_piece_ids)))
        if ct is not None
        else None
    )
    payload = repr((state.current_player.value, state.game_status.value, ct_token, pieces)).encode("utf-8")
    return blake2b(payload, digest_size=12).hexdigest()


def _evaluate_raw_red(state: GameState, evaluator: CCHEFEvaluator) -> tuple[bool, dict[str, float], dict[str, float]]:
    """Compute raw `(M..T)` from Red's perspective and observable phase ratios."""
    phase = compute_observable_phase(
        state,
        opening_material_threshold=evaluator.opening_material_threshold,
        endgame_material_threshold=evaluator.endgame_material_threshold,
    )
    phase_ratios = {
        "opening": float(phase["opening"]),
        "middlegame": float(phase["middlegame"]),
        "endgame": float(phase["endgame"]),
    }
    if native_backend.ENGINE_BACKEND == "cpp" and native_search.EVALUATOR_BACKEND == "cpp":
        import commander_game_engine_native as native

        _, raw_vals, _, _, is_terminal = native.evaluate_cchef(
            encode_state(state), 0, cchef_config(evaluator)
        )
        raw_map = {feat: float(raw_vals[idx]) for idx, feat in enumerate(FEATURE_NAMES)}
        return bool(is_terminal), raw_map, phase_ratios

    report = evaluator.evaluate_breakdown(state, Player.RED)
    raw_map = {feat: float(report.raw_components[feat]) for feat in FEATURE_NAMES}
    return bool(report.is_terminal), raw_map, phase_ratios


def _teacher_presets(reference_ev: dict[str, Any]) -> dict[str, list[tuple[str, dict[str, Any], str, dict[str, Any]]]]:
    ab_d2 = {
        "depth": 2,
        "max_nodes": 25000,
        "candidate_k": None,
        "move_ordering": True,
        "tie_breaking": "random",
        "search_profile": dict(_AB_FAST_PROFILE),
        "evaluator_config": deepcopy(reference_ev),
    }
    ab_d3 = {
        "depth": 3,
        "max_nodes": 50000,
        "candidate_k": None,
        "move_ordering": True,
        "tie_breaking": "random",
        "search_profile": dict(_AB_FAST_PROFILE),
        "evaluator_config": deepcopy(reference_ev),
    }
    mm_d2 = {
        "depth": 2,
        "max_nodes": 25000,
        "candidate_k": None,
        "tie_breaking": "random",
        "search_profile": {"iterative_deepening": True, "transposition_table": True},
        "evaluator_config": deepcopy(reference_ev),
    }
    heur_h6 = {
        **deepcopy(reference_ev),
        "evaluation_backend": native_backend.ENGINE_BACKEND,
        "tie_breaking": "random",
    }
    rules_a = {"ruleset_name": "Ruleset_A", "enable_check_rule": False, "tie_breaking": "random"}
    return {
        "fast_ab_d2": [
            ("alphabeta", ab_d2, "alphabeta", ab_d2),
            ("alphabeta", ab_d2, "heuristic", heur_h6),
        ],
        "balanced_dec029": [
            ("alphabeta", ab_d2, "alphabeta", ab_d2),
            ("alphabeta", ab_d3, "minimax", mm_d2),
            ("alphabeta", ab_d2, "heuristic", heur_h6),
            ("heuristic", heur_h6, "rules", rules_a),
        ],
        "deep_ab_d3": [
            ("alphabeta", ab_d3, "alphabeta", ab_d3),
            ("alphabeta", ab_d3, "alphabeta", ab_d2),
        ],
    }


def _build_agent(kind: str, cfg: dict[str, Any], seed: int, label: str) -> BaseAgent:
    k = kind.lower()
    if k == "alphabeta":
        return AlphaBetaAgent(name=label, seed=seed, config=cfg)
    if k == "minimax":
        return MinimaxAgent(name=label, seed=seed, config=cfg)
    if k == "heuristic":
        return HeuristicAgent(name=label, seed=seed, config=cfg)
    if k == "rules":
        return RuleBasedAgent(name=label, seed=seed, config=cfg)
    raise ValueError(f"Unsupported agent type: {kind}")


def _choose_opening_action(
    state: GameState,
    legal_actions: list[Any],
    evaluator: CCHEFEvaluator,
    rng: random.Random,
    *,
    top_k: int = 8,
    temperature: float = 0.08,
    uniform_prob: float = 0.15,
) -> Any:
    """Sample a diverse, non-blundering opening action using fast C++ batch evaluation."""
    if len(legal_actions) == 1:
        return legal_actions[0]
    if rng.random() < uniform_prob:
        return rng.choice(legal_actions)

    curr = state.current_player
    side_idx = 0 if curr == Player.RED else 1
    next_states: list[tuple[Any, GameState]] = []
    for act in legal_actions:
        res = preview_action(state, act)
        if not res.accepted or res.state is None:
            continue
        if res.terminal:
            if res.winner == curr:
                return act
            continue
        next_states.append((act, res.state))

    if not next_states:
        return rng.choice(legal_actions)

    scored: list[tuple[float, Any]] = []
    if native_backend.ENGINE_BACKEND == "cpp" and native_search.EVALUATOR_BACKEND == "cpp":
        import commander_game_engine_native as native

        encoded_batch = [encode_state(st) for _, st in next_states]
        batch_scores = native.evaluate_cchef_batch(encoded_batch, side_idx, cchef_config(evaluator))
        for (act, _), entry in zip(next_states, batch_scores):
            scored.append((float(entry[0]), act))
    else:
        for act, st in next_states:
            sc, _, _ = evaluator.evaluate_state(st, curr)
            scored.append((float(sc), act))

    scored.sort(key=lambda item: item[0], reverse=True)
    best_sc = scored[0][0]
    shortlist = [item for item in scored[: max(2, top_k)] if (best_sc - item[0]) <= 0.25] or scored[:1]
    temp = max(1e-3, float(temperature))
    logits = [(sc - best_sc) / temp for sc, _ in shortlist]
    max_l = max(logits)
    weights = [math.exp(max(-20.0, l - max_l)) for l in logits]
    return rng.choices([act for _, act in shortlist], weights=weights, k=1)[0]


def _has_carried_air_defense(state: GameState) -> bool:
    for p in state.pieces.values():
        if p.carried_by is not None and p.piece_type in (PieceType.ANTI_AIRCRAFT, PieceType.MISSILE):
            return True
    return False


def _simulate_static_game(task: dict[str, Any]) -> dict[str, Any]:
    """Play one DEC-029 self-play game and return quiet non-terminal sampled states."""
    _ensure_cpp_backend_if_available()
    game_id = str(task["game_id"])
    pair_group = int(task["pair_group"])
    seed = int(task["seed"])
    opening_seed = int(task["opening_seed"])
    rng_open = random.Random(opening_seed)
    evaluator = CCHEFEvaluator(task["reference_evaluator"])

    red_kind, red_cfg = task["red_spec"]
    blue_kind, blue_cfg = task["blue_spec"]
    agents = {
        Player.RED: _build_agent(red_kind, red_cfg, seed=seed, label=f"R_{red_kind}"),
        Player.BLUE: _build_agent(blue_kind, blue_cfg, seed=seed + 10007, label=f"B_{blue_kind}"),
    }

    n_open_turns = rng_open.randint(int(task["min_opening_turns"]), int(task["max_opening_turns"]))
    max_turns = int(task["max_turns"])
    max_steps = max(max_turns * 6, 120)
    max_samples = int(task["max_samples_per_game"])
    quiet_only = bool(task["quiet_only"])

    state = create_initial_state()
    candidates: list[GameState] = []
    seen_in_game: set[str] = set()
    carried_aa_seen = False
    step_idx = 0

    while state.game_status == GameStatus.ONGOING:
        if state.turn_number > max_turns or step_idx >= max_steps:
            break
        legal = generate_legal_actions(state)
        if not legal:
            break

        if _has_carried_air_defense(state):
            carried_aa_seen = True

        # Sample candidate static states after opening diversification at clean turn boundaries.
        if state.turn_number > n_open_turns and state.compound_turn is None:
            in_check = is_commander_in_check(state, state.current_player)
            if (not quiet_only) or (not in_check):
                sh = canonical_state_hash(state)
                if sh not in seen_in_game:
                    seen_in_game.add(sh)
                    candidates.append(state)

        if state.turn_number <= n_open_turns:
            act = _choose_opening_action(
                state,
                legal,
                evaluator,
                rng_open,
                top_k=int(task["opening_top_k"]),
                temperature=float(task["opening_temperature"]),
            )
        else:
            act = agents[state.current_player].select_action(state, legal).action

        res = apply_turn_command(state, act) if isinstance(act, TurnCommand) else apply_action(state, act)
        if not res.accepted or res.state is None:
            return {"game_id": game_id, "pair_group": pair_group, "status": "error", "rows": []}
        state = res.state
        step_idx += 1

    if state.game_status == GameStatus.RED_WIN:
        red_result = 1.0
    elif state.game_status == GameStatus.BLUE_WIN:
        red_result = 0.0
    elif state.game_status == GameStatus.DRAW:
        red_result = 0.5
    else:
        return {
            "game_id": game_id,
            "pair_group": pair_group,
            "status": "truncated",
            "turns": state.turn_number,
            "carried_aa_seen": carried_aa_seen,
            "rows": [],
        }

    # Uniformly stride across the game's valid quiet turns so long games do not dominate.
    if len(candidates) > max_samples > 0:
        indices = [int(round(i * (len(candidates) - 1) / (max_samples - 1))) for i in range(max_samples)]
        selected_states = [candidates[idx] for idx in sorted(set(indices))]
    else:
        selected_states = candidates

    rows: list[dict[str, Any]] = []
    for sampled_state in selected_states:
        is_term, raw_map, phase_ratios = _evaluate_raw_red(sampled_state, evaluator)
        if is_term or sampled_state.game_status != GameStatus.ONGOING:
            continue
        rows.append({
            "game_id": game_id,
            "state_hash": canonical_state_hash(sampled_state),
            "result_status": "completed",
            "red_result": red_result,
            **raw_map,
            **phase_ratios,
            "state_json": json.dumps(encode_state(sampled_state), separators=(",", ":")),
        })

    return {
        "game_id": game_id,
        "pair_group": pair_group,
        "status": "completed",
        "red_result": red_result,
        "turns": state.turn_number,
        "carried_aa_seen": carried_aa_seen,
        "rows": rows,
    }


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _assign_pair_splits(
    completed_games: list[dict[str, Any]],
    *,
    seed: int,
    val_ratio: float = 0.15,
    test_ratio: float = 0.10,
) -> dict[int, str]:
    """Assign paired color-swapped games together to `tuning`, `validation`, or `test`."""
    groups: dict[int, set[float]] = {}
    for g in completed_games:
        if g["rows"]:
            groups.setdefault(int(g["pair_group"]), set()).add(float(g["red_result"]))

    group_ids = sorted(groups.keys())
    rng = random.Random(seed)
    rng.shuffle(group_ids)

    n_groups = len(group_ids)
    if n_groups < 2:
        raise RuntimeError("Cần ít nhất 2 nhóm ván hoàn tất để chia tập tuning và validation.")

    n_test = int(round(n_groups * test_ratio)) if test_ratio > 0 and n_groups >= 6 else 0
    n_val = max(1, int(round(n_groups * val_ratio)))
    if n_val + n_test >= n_groups:
        n_test = 0
        n_val = 1
    n_tune = n_groups - n_val - n_test

    assignment: dict[int, str] = {}
    for gid in group_ids[:n_tune]:
        assignment[gid] = "tuning"
    for gid in group_ids[n_tune : n_tune + n_val]:
        assignment[gid] = "validation"
    for gid in group_ids[n_tune + n_val :]:
        assignment[gid] = "test"

    # Ensure `tuning` contains at least two distinct outcomes as asserted by `texel.py`.
    tune_outcomes = set().union(*(groups[g] for g, sp in assignment.items() if sp == "tuning"))
    if len(tune_outcomes) < 2:
        for g, sp in list(assignment.items()):
            if sp != "tuning" and (groups[g] - tune_outcomes):
                swap_tune = next(tg for tg, tsp in assignment.items() if tsp == "tuning")
                assignment[g], assignment[swap_tune] = "tuning", sp
                break
    return assignment


def _dedup_and_split_rows(
    games_with_rows: list[dict[str, Any]],
    group_splits: dict[int, str],
) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """Attach split labels and strictly prevent any `state_hash` collision across or within splits."""
    buckets: dict[str, list[dict[str, Any]]] = {"tuning": [], "validation": [], "test": []}
    for g in games_with_rows:
        sp = group_splits.get(int(g["pair_group"]))
        if sp is None:
            continue
        for row in g["rows"]:
            buckets[sp].append({"split": sp, **row})

    global_seen: set[str] = set()
    dropped_dups = 0
    cleaned: dict[str, list[dict[str, Any]]] = {"tuning": [], "validation": [], "test": []}
    # Keep first occurrence in priority order tuning -> validation -> test so zero hash overlaps exist.
    for sp in ("tuning", "validation", "test"):
        for row in buckets[sp]:
            sh = str(row["state_hash"])
            if sh in global_seen:
                dropped_dups += 1
                continue
            global_seen.add(sh)
            cleaned[sp].append(row)

    fit_rows = cleaned["tuning"] + cleaned["validation"]
    fit_df = pd.DataFrame(fit_rows, columns=list(CSV_COLUMNS)) if fit_rows else pd.DataFrame(columns=list(CSV_COLUMNS))
    test_df = (
        pd.DataFrame(cleaned["test"], columns=list(CSV_COLUMNS))
        if cleaned["test"]
        else pd.DataFrame(columns=list(CSV_COLUMNS))
    )
    return fit_df, test_df, dropped_dups


def generate_static_corpus(
    *,
    output_dir: Path,
    num_games: int = 400,
    preset: str = "balanced_dec029",
    workers: int = 8,
    batch_size: int = 40,
    max_turns: int = 240,
    min_opening_turns: int = 2,
    max_opening_turns: int = 5,
    opening_top_k: int = 8,
    opening_temperature: float = 0.08,
    max_samples_per_game: int = 24,
    quiet_only: bool = True,
    val_ratio: float = 0.15,
    test_ratio: float = 0.10,
    seed: int = 2026,
    resume: bool = True,
) -> dict[str, Any]:
    """Run DEC-029 self-play and emit a `texel.py`-verified static & PST corpus."""
    _ensure_cpp_backend_if_available()
    exp09_cfg = load_experiment_config("09_test_heuristic_agent")
    rules_version = str(exp09_cfg["rules_version"])
    reference_ev = deepcopy(exp09_cfg["reference_evaluator"])
    matchups = _teacher_presets(reference_ev)[preset]

    output_dir = Path(output_dir)
    shard_dir = output_dir / "shards_static"
    shard_dir.mkdir(parents=True, exist_ok=True)

    num_batches = math.ceil(num_games / batch_size)
    mp_ctx = multiprocessing.get_context("spawn" if sys.platform == "win32" else "fork")
    t0 = time.perf_counter()

    for b_idx in range(num_batches):
        shard_file = shard_dir / f"batch_{b_idx:04d}.json"
        if resume and shard_file.is_file():
            print(f"[RESUME-SKIP] Static batch {b_idx + 1}/{num_batches}", flush=True)
            continue

        start_i = b_idx * batch_size
        end_i = min(num_games, start_i + batch_size)
        tasks = []
        for gid in range(start_i, end_i):
            pair_group = gid // 2
            r_k, r_c, b_k, b_c = matchups[pair_group % len(matchups)]
            if gid % 2 == 1:
                r_k, r_c, b_k, b_c = b_k, b_c, r_k, r_c
            tasks.append({
                "game_id": f"sp_{gid:05d}",
                "pair_group": pair_group,
                "seed": seed + gid * 37,
                "opening_seed": seed + pair_group * 101,
                "reference_evaluator": reference_ev,
                "red_spec": (r_k, r_c),
                "blue_spec": (b_k, b_c),
                "min_opening_turns": min_opening_turns,
                "max_opening_turns": max_opening_turns,
                "opening_top_k": opening_top_k,
                "opening_temperature": opening_temperature,
                "max_turns": max_turns,
                "max_samples_per_game": max_samples_per_game,
                "quiet_only": quiet_only,
            })

        tb = time.perf_counter()
        results: list[dict[str, Any]] = []
        if workers > 1:
            try:
                with ProcessPoolExecutor(max_workers=min(workers, len(tasks)), mp_context=mp_ctx) as pool:
                    futures = [pool.submit(_simulate_static_game, t) for t in tasks]
                    for fut in as_completed(futures):
                        results.append(fut.result())
            except BrokenProcessPool:
                for t in tasks[len(results) :]:
                    results.append(_simulate_static_game(t))
        else:
            for t in tasks:
                results.append(_simulate_static_game(t))

        results.sort(key=lambda item: item["game_id"])
        shard_file.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
        done_cnt = sum(1 for r in results if r["status"] == "completed")
        row_cnt = sum(len(r["rows"]) for r in results)
        print(
            f"[Static Batch {b_idx + 1}/{num_batches}] {time.perf_counter() - tb:.1f}s | "
            f"completed={done_cnt}/{len(tasks)} | sampled_positions={row_cnt}",
            flush=True,
        )

    all_results: list[dict[str, Any]] = []
    for sf in sorted(shard_dir.glob("batch_*.json")):
        all_results.extend(json.loads(sf.read_text(encoding="utf-8")))

    completed = [r for r in all_results if r["status"] == "completed" and r["rows"]]
    if len(completed) < 2:
        raise RuntimeError(
            f"Chỉ có {len(completed)}/{len(all_results)} ván hoàn tất có mẫu. "
            "Hãy tăng --num_games hoặc --max_turns."
        )

    group_splits = _assign_pair_splits(completed, seed=seed, val_ratio=val_ratio, test_ratio=test_ratio)
    fit_df, test_df, dropped_dups = _dedup_and_split_rows(completed, group_splits)
    if set(fit_df["split"]) != {"tuning", "validation"}:
        raise RuntimeError("Không tạo đủ hai tập tuning và validation không rỗng.")

    samples_csv = output_dir / "static_samples.csv"
    fit_df.to_csv(samples_csv, index=False)
    csv_sha = _file_sha256(samples_csv)

    if not test_df.empty:
        test_df.to_csv(output_dir / "heldout_test_samples.csv", index=False)

    manifest = {
        "rules_version": rules_version,
        "perspective": "red",
        "sample_kind": "static",
        "samples_csv": samples_csv.name,
        "samples_sha256": csv_sha,
        "generator": {
            "preset": preset,
            "seed": seed,
            "num_games_scheduled": len(all_results),
            "num_games_completed": len(completed),
            "num_games_truncated": sum(1 for r in all_results if r["status"] == "truncated"),
            "num_games_error": sum(1 for r in all_results if r["status"] == "error"),
            "games_with_carried_air_defense": sum(1 for r in completed if r.get("carried_aa_seen")),
            "quiet_only": quiet_only,
            "max_samples_per_game": max_samples_per_game,
            "dropped_duplicate_hashes": dropped_dups,
            "tuning_games": int(fit_df.loc[fit_df["split"].eq("tuning"), "game_id"].nunique()),
            "validation_games": int(fit_df.loc[fit_df["split"].eq("validation"), "game_id"].nunique()),
            "heldout_test_games": int(test_df["game_id"].nunique()) if not test_df.empty else 0,
            "tuning_rows": int(fit_df["split"].eq("tuning").sum()),
            "validation_rows": int(fit_df["split"].eq("validation").sum()),
            "heldout_test_rows": int(len(test_df)),
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        },
    }
    manifest_path = output_dir / "static_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"manifest_path": str(manifest_path), **manifest}


def _decode_state_json(state_json: str) -> GameState:
    pieces, player, status, turn, count, compound, scores, terminal = json.loads(state_json)
    pieces = [
        (pid, kind, color, tuple(pos) if pos is not None else None, parent, cargo, hero)
        for pid, kind, color, pos, parent, cargo, hero in pieces
    ]
    if compound is not None:
        root, origin, used, acted = compound
        compound = (root, tuple(origin), used, acted)
    state = decode_state((pieces, player, status, turn, count, compound, scores, terminal))
    return state


def _trace_minimax_pv_leaf(
    root_state: GameState,
    base_minimax_cfg: dict[str, Any],
    seed: int,
) -> GameState | None:
    """Trace exact Minimax Principal Variation down `depth -> 0` (respecting compound turns)."""
    remaining_depth = int(base_minimax_cfg["depth"])
    state = root_state
    guard = 0

    while remaining_depth > 0 and state.game_status == GameStatus.ONGOING and guard < 16:
        legal = generate_legal_actions(state)
        if not legal:
            return None
        step_cfg = {**base_minimax_cfg, "depth": remaining_depth}
        agent = MinimaxAgent(name="PVLeafExtractor", seed=seed + guard * 17, config=step_cfg)
        act = agent.select_action(state, legal).action
        prev_player = state.current_player
        res = apply_turn_command(state, act) if isinstance(act, TurnCommand) else apply_action(state, act)
        if not res.accepted or res.state is None or res.terminal:
            return None
        state = res.state
        if state.current_player != prev_player:
            remaining_depth -= 1
        guard += 1

    if remaining_depth != 0 or state.game_status != GameStatus.ONGOING:
        return None
    return state


def _extract_leaf_chunk(task: dict[str, Any]) -> list[dict[str, Any]]:
    _ensure_cpp_backend_if_available()
    minimax_cfg = task["minimax_cfg"]
    evaluator = CCHEFEvaluator(minimax_cfg["evaluator_config"])
    out_rows: list[dict[str, Any]] = []

    for idx, item in enumerate(task["items"]):
        root_state = _decode_state_json(item["state_json"])
        leaf_state = _trace_minimax_pv_leaf(root_state, minimax_cfg, seed=int(task["seed"]) + idx * 13)
        if leaf_state is None:
            continue
        is_term, raw_map, phase_ratios = _evaluate_raw_red(leaf_state, evaluator)
        if is_term:
            continue
        out_rows.append({
            "split": item["split"],
            "game_id": item["game_id"],
            "state_hash": canonical_state_hash(leaf_state),
            "result_status": "completed",
            "red_result": float(item["red_result"]),
            **raw_map,
            **phase_ratios,
            "state_json": json.dumps(encode_state(leaf_state), separators=(",", ":")),
        })
    return out_rows


def _load_evaluator_for_leaf(
    *,
    candidate_configs_path: Path | None,
    candidate_id: str | None,
) -> dict[str, Any]:
    if candidate_configs_path is not None:
        candidates = json.loads(Path(candidate_configs_path).read_text(encoding="utf-8"))
        chosen_id = candidate_id or next(iter(candidates.keys()))
        if chosen_id not in candidates:
            raise KeyError(f"Không tìm thấy `{chosen_id}` trong {candidate_configs_path}: {list(candidates)}")
        return deepcopy(candidates[chosen_id]["evaluator"])

    exp10_cfg = load_experiment_config("10_test_minimax_agent")
    selected = exp10_cfg.get("selected_evaluator")
    if isinstance(selected, dict) and isinstance(selected.get("evaluator"), dict):
        return deepcopy(selected["evaluator"])
    raise ValueError(
        "Chưa có `selected_evaluator` trong experiment_config.yaml. "
        "Hãy truyền `--candidate_configs <run_dir>/candidate_configs.json` hoặc chạy `promote` trước."
    )


def generate_minimax_leaf_corpus(
    *,
    static_manifest_path: Path,
    output_dir: Path | None = None,
    candidate_configs_path: Path | None = None,
    candidate_id: str | None = None,
    workers: int = 8,
    chunk_size: int = 32,
    max_source_rows: int | None = None,
    seed: int = 2026,
) -> dict[str, Any]:
    """Extract Minimax PV leaves matching `common.texel.minimax_profile(MINIMAX_BASE_CFG)`."""
    static_manifest_path = Path(static_manifest_path)
    static_manifest = json.loads(static_manifest_path.read_text(encoding="utf-8"))
    source_csv = static_manifest_path.parent / static_manifest["samples_csv"]
    source_df = pd.read_csv(
        source_csv,
        usecols=["split", "game_id", "red_result", "state_json"],
        dtype={"split": "string", "game_id": "string", "state_json": "string"},
    )
    if max_source_rows is not None and len(source_df) > max_source_rows > 0:
        # Stratified subsample preserving both splits and outcome diversity.
        parts = []
        for sp, grp in source_df.groupby("split", sort=False):
            quota = max(2, int(round(max_source_rows * len(grp) / len(source_df))))
            parts.append(grp.iloc[:: max(1, len(grp) // quota)][:quota])
        source_df = pd.concat(parts, ignore_index=True)

    exp10_cfg = load_experiment_config("10_test_minimax_agent")
    rules_version = str(exp10_cfg["rules_version"])
    evaluator_cfg = _load_evaluator_for_leaf(
        candidate_configs_path=candidate_configs_path,
        candidate_id=candidate_id,
    )
    minimax_base_cfg: dict[str, Any] = {
        **deepcopy(exp10_cfg["agent_configs"]["minimax"]),
        **deepcopy(exp10_cfg["search_agent"]),
        "evaluator_config": evaluator_cfg,
    }
    expected_profile = minimax_profile(minimax_base_cfg)

    records = source_df.to_dict(orient="records")
    chunks = [records[i : i + chunk_size] for i in range(0, len(records), chunk_size)]
    tasks = [
        {"items": ch, "minimax_cfg": minimax_base_cfg, "seed": seed + c_idx * 1009}
        for c_idx, ch in enumerate(chunks)
    ]

    t0 = time.perf_counter()
    mp_ctx = multiprocessing.get_context("spawn" if sys.platform == "win32" else "fork")
    raw_rows: list[dict[str, Any]] = []
    if workers > 1 and len(tasks) > 1:
        try:
            with ProcessPoolExecutor(max_workers=min(workers, len(tasks)), mp_context=mp_ctx) as pool:
                futures = [pool.submit(_extract_leaf_chunk, t) for t in tasks]
                for done_i, fut in enumerate(as_completed(futures), 1):
                    raw_rows.extend(fut.result())
                    if done_i % max(1, len(tasks) // 5) == 0 or done_i == len(tasks):
                        print(f"[Minimax Leaf] {done_i}/{len(tasks)} chunks ({len(raw_rows)} leaves)", flush=True)
        except BrokenProcessPool:
            raw_rows.clear()
            for t in tasks:
                raw_rows.extend(_extract_leaf_chunk(t))
    else:
        for t in tasks:
            raw_rows.extend(_extract_leaf_chunk(t))

    # Strictly enforce zero duplicate `state_hash` across or within `tuning` and `validation`.
    seen_hashes: set[str] = set()
    dropped_dups = 0
    dedup_rows: list[dict[str, Any]] = []
    for sp in ("tuning", "validation"):
        for row in raw_rows:
            if row["split"] != sp:
                continue
            sh = str(row["state_hash"])
            if sh in seen_hashes:
                dropped_dups += 1
                continue
            seen_hashes.add(sh)
            dedup_rows.append(row)

    leaf_df = pd.DataFrame(dedup_rows, columns=list(CSV_COLUMNS))
    if set(leaf_df["split"]) != {"tuning", "validation"}:
        raise RuntimeError("Corpus lá Minimax không đủ cả hai tập tuning và validation.")

    out_dir = Path(output_dir) if output_dir is not None else static_manifest_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    leaf_csv = out_dir / "minimax_leaf_samples.csv"
    leaf_df.to_csv(leaf_csv, index=False)
    leaf_sha = _file_sha256(leaf_csv)

    leaf_manifest = {
        "rules_version": rules_version,
        "perspective": "red",
        "sample_kind": "minimax_leaf",
        "search_profile": expected_profile,
        "samples_csv": leaf_csv.name,
        "samples_sha256": leaf_sha,
        "source_static_manifest": str(static_manifest_path),
        "source_static_sha256": static_manifest["samples_sha256"],
        "generator": {
            "source_rows": len(source_df),
            "extracted_leaf_rows": len(leaf_df),
            "dropped_duplicate_hashes": dropped_dups,
            "tuning_games": int(leaf_df.loc[leaf_df["split"].eq("tuning"), "game_id"].nunique()),
            "validation_games": int(leaf_df.loc[leaf_df["split"].eq("validation"), "game_id"].nunique()),
            "tuning_rows": int(leaf_df["split"].eq("tuning").sum()),
            "validation_rows": int(leaf_df["split"].eq("validation").sum()),
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        },
    }
    manifest_out = out_dir / "minimax_leaf_manifest.json"
    manifest_out.write_text(json.dumps(leaf_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"manifest_path": str(manifest_out), **leaf_manifest}


def build_selection_from_artifact(
    artifact_path: Path,
    *,
    candidate_id: str | None = None,
) -> dict[str, Any]:
    """Normalize an EXP-09 `candidate_configs.json` or EXP-10 `minimax_texel_candidate.json` entry."""
    artifact_path = Path(artifact_path)
    payload = json.loads(artifact_path.read_text(encoding="utf-8"))

    # Case 1: EXP-10 `minimax_texel_candidate.json`
    if "candidate_evaluator" in payload and "sample_kind" in payload:
        parent_sel = payload.get("selected_evaluator_from_exp09") or {}
        base_id = parent_sel.get("candidate_id", "H6_texel")
        cid = candidate_id or f"{base_id}_minimax_leaf_texel"
        run_id = artifact_path.parent.name
        ev = deepcopy(payload["candidate_evaluator"])
        ev["agent_config_id"] = cid
        ev["weight_config_id"] = cid
        return {
            "candidate_id": cid,
            "rules_version": payload["rules_version"],
            "source_run_id": run_id,
            "evaluator": ev,
        }

    # Case 2: EXP-09 `candidate_configs.json`
    chosen = candidate_id or next(iter(payload.keys()))
    if chosen not in payload:
        raise KeyError(f"Không có ứng viên `{chosen}` trong {artifact_path}: {list(payload.keys())}")
    return deepcopy(payload[chosen])


def promote_evaluator_to_yaml(
    artifact_path: Path,
    *,
    candidate_id: str | None = None,
    yaml_path: Path | None = None,
    cchef_stage: str | None = None,
    minimax_stage: str | None = None,
) -> dict[str, Any]:
    """Update `selected_evaluator` (and optional stage flags) in `experiment_config.yaml`."""
    selection = build_selection_from_artifact(artifact_path, candidate_id=candidate_id)
    CCHEFEvaluator(selection["evaluator"])  # Validate before writing YAML.

    target_yaml = Path(yaml_path) if yaml_path is not None else (_EXPERIMENTS_DIR / "common" / "experiment_config.yaml")
    text = target_yaml.read_text(encoding="utf-8")

    block_yaml = yaml.safe_dump(
        {"selected_evaluator": selection},
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).rstrip()

    lines = text.splitlines()
    start_idx = next((i for i, line in enumerate(lines) if line.startswith("selected_evaluator:")), None)
    if start_idx is None:
        raise ValueError(f"Không tìm thấy khóa `selected_evaluator:` trong {target_yaml}")
    end_idx = start_idx + 1
    while end_idx < len(lines):
        nxt = lines[end_idx]
        if nxt and not nxt[0].isspace() and not nxt.lstrip().startswith("#"):
            break
        if nxt.lstrip().startswith("#") and end_idx > start_idx + 1:
            break
        end_idx += 1

    # Preserve blank line before `experiments:`
    has_trailing_blank = end_idx > start_idx and lines[end_idx - 1].strip() == ""
    replacement_lines = block_yaml.splitlines() + ([""] if has_trailing_blank else [])
    lines[start_idx:end_idx] = replacement_lines

    cur_exp: str | None = None
    patched_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if line.startswith("  ") and not line.startswith("    ") and stripped.endswith(":"):
            cur_exp = stripped[:-1]
        if cchef_stage is not None and stripped.startswith("cchef_stage:") and cur_exp == "09_test_heuristic_agent":
            patched_lines.append(f"    cchef_stage: {cchef_stage}")
            continue
        if minimax_stage is not None and stripped.startswith("minimax_stage:") and cur_exp in (
            "10_test_minimax_agent",
            "10_test_minimax_agent_research",
        ):
            patched_lines.append(f"    minimax_stage: {minimax_stage}")
            continue
        patched_lines.append(line)

    target_yaml.write_text("\n".join(patched_lines) + "\n", encoding="utf-8")
    return selection


def _build_cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_static = sub.add_parser("static", help="Generate static & PST Texel corpus from DEC-029 self-play.")
    p_static.add_argument("--output_dir", type=Path, default=Path("research/datasets/texel/dec029_v1"))
    p_static.add_argument("--num_games", type=int, default=400)
    p_static.add_argument("--preset", choices=["fast_ab_d2", "balanced_dec029", "deep_ab_d3"], default="balanced_dec029")
    p_static.add_argument("--workers", type=int, default=8)
    p_static.add_argument("--batch_size", type=int, default=40)
    p_static.add_argument("--max_turns", type=int, default=240)
    p_static.add_argument("--min_opening_turns", type=int, default=2)
    p_static.add_argument("--max_opening_turns", type=int, default=5)
    p_static.add_argument("--opening_top_k", type=int, default=8)
    p_static.add_argument("--opening_temperature", type=float, default=0.08)
    p_static.add_argument("--max_samples_per_game", type=int, default=24)
    p_static.add_argument("--include_in_check", action="store_true")
    p_static.add_argument("--val_ratio", type=float, default=0.15)
    p_static.add_argument("--test_ratio", type=float, default=0.10)
    p_static.add_argument("--seed", type=int, default=2026)
    p_static.add_argument("--no_resume", action="store_true")

    p_leaf = sub.add_parser("minimax_leaf", help="Extract Minimax PV-leaf Texel corpus for EXP-10.")
    p_leaf.add_argument("--static_manifest", type=Path, required=True)
    p_leaf.add_argument("--output_dir", type=Path, default=None)
    p_leaf.add_argument("--candidate_configs", type=Path, default=None)
    p_leaf.add_argument("--candidate_id", type=str, default=None)
    p_leaf.add_argument("--workers", type=int, default=8)
    p_leaf.add_argument("--chunk_size", type=int, default=32)
    p_leaf.add_argument("--max_source_rows", type=int, default=None)
    p_leaf.add_argument("--seed", type=int, default=2026)

    p_prom = sub.add_parser("promote", help="Promote EXP-09 or EXP-10 Texel candidate into experiment_config.yaml.")
    p_prom.add_argument("--artifact", type=Path, required=True)
    p_prom.add_argument("--candidate_id", type=str, default=None)
    p_prom.add_argument("--yaml_path", type=Path, default=None)
    p_prom.add_argument("--cchef_stage", choices=["tuning", "test"], default=None)
    p_prom.add_argument("--minimax_stage", choices=["benchmark", "texel_validation"], default=None)

    return parser


def main() -> None:
    args = _build_cli().parse_args()
    if args.command == "static":
        report = generate_static_corpus(
            output_dir=args.output_dir,
            num_games=args.num_games,
            preset=args.preset,
            workers=args.workers,
            batch_size=args.batch_size,
            max_turns=args.max_turns,
            min_opening_turns=args.min_opening_turns,
            max_opening_turns=args.max_opening_turns,
            opening_top_k=args.opening_top_k,
            opening_temperature=args.opening_temperature,
            max_samples_per_game=args.max_samples_per_game,
            quiet_only=not args.include_in_check,
            val_ratio=args.val_ratio,
            test_ratio=args.test_ratio,
            seed=args.seed,
            resume=not args.no_resume,
        )
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif args.command == "minimax_leaf":
        report = generate_minimax_leaf_corpus(
            static_manifest_path=args.static_manifest,
            output_dir=args.output_dir,
            candidate_configs_path=args.candidate_configs,
            candidate_id=args.candidate_id,
            workers=args.workers,
            chunk_size=args.chunk_size,
            max_source_rows=args.max_source_rows,
            seed=args.seed,
        )
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif args.command == "promote":
        sel = promote_evaluator_to_yaml(
            args.artifact,
            candidate_id=args.candidate_id,
            yaml_path=args.yaml_path,
            cchef_stage=args.cchef_stage,
            minimax_stage=args.minimax_stage,
        )
        print(json.dumps({"promoted_selected_evaluator": sel["candidate_id"], "source_run_id": sel["source_run_id"]}, indent=2))


if __name__ == "__main__":
    main()
