"""Tổ chức giải đấu đối đầu trực tiếp và Round-robin có cân bằng Đỏ/Xanh và đa tiến trình."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
from typing import Any, Sequence
import warnings

from commander_game_engine.native_backend import decode_state

from .agent_factory import (
    create_agent,
    is_custom_registered,
    normalize_agent_name,
    resolve_agent_config_id,
)
from .config import DEFAULT_SEED, PROJECT_ROOT
from .imports import EXPERIMENTS_DIR, PACKAGES_DIR, tqdm
from .match_runner import MatchResult, run_match

_OPENING_SUITE_CACHE: dict[str, list[dict[str, Any]]] = {}


def load_opening_suite(
    suite_source: Sequence[dict[str, Any]] | Path | str | None,
    *,
    expected_rules_version: str | None = None,
) -> list[dict[str, Any]] | None:
    """Load and verify a Fishtest-style paired opening suite JSON manifest."""
    if suite_source is None:
        return None
    if not isinstance(suite_source, (str, Path)):
        return list(suite_source)

    path = Path(suite_source)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    cache_key = str(path.resolve())
    if cache_key not in _OPENING_SUITE_CACHE:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if expected_rules_version and payload.get("rules_version") != expected_rules_version:
            raise ValueError(
                f"Opening suite `{path}` dùng luật {payload.get('rules_version')}, "
                f"không khớp {expected_rules_version}."
            )
        openings = payload.get("openings")
        if not isinstance(openings, list) or not openings:
            raise ValueError(f"Opening suite `{path}` không có danh sách `openings` hợp lệ.")
        expected_sha = payload.get("openings_sha256")
        if expected_sha:
            actual_sha = sha256(
                json.dumps([o["state_hash"] for o in openings], separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            if actual_sha != expected_sha:
                raise ValueError(f"Checksum `openings_sha256` không khớp trong `{path}`.")
        _OPENING_SUITE_CACHE[cache_key] = openings
    return _OPENING_SUITE_CACHE[cache_key]


def _decode_opening_state_json(state_json: str) -> Any:
    pieces, player, status, turn, count, compound, scores, terminal = json.loads(state_json)
    pieces = [
        (pid, kind, color, tuple(pos) if pos is not None else None, parent, cargo, hero)
        for pid, kind, color, pos, parent, cargo, hero in pieces
    ]
    if compound is not None:
        root, origin, used, acted = compound
        compound = (root, tuple(origin), used, acted)
    return decode_state((pieces, player, status, turn, count, compound, scores, terminal))


@dataclass
class TournamentResult:
    """Tổng hợp kết quả các trận trong giải đấu."""

    agent_names: list[str]
    games_per_pair: int
    side_balance: bool
    base_seed: int
    matches: list[MatchResult] = field(default_factory=list)
    pair_matches: dict[tuple[str, str], list[MatchResult]] = field(default_factory=dict)


def _select_game_seed(idx: int, *, side_balance: bool, base_seed: int, seeds: Sequence[int] | None) -> int:
    """Xác định seed cho ván `idx`; khi `side_balance=True`, mỗi cặp Đỏ/Xanh chia sẻ cùng một seed."""
    slot_idx = idx // 2 if side_balance else idx
    if seeds:
        pool = list(seeds)
        return int(pool[slot_idx % len(pool)]) + (slot_idx // len(pool)) * 1000
    return int(base_seed) + slot_idx


def _disable_worker_tracking() -> None:
    os.environ["WANDB_MODE"] = "disabled"
    os.environ["WANDB_DISABLED"] = "true"
    os.environ["WANDB_SILENT"] = "true"


def _run_head_to_head_worker(task: dict[str, Any]) -> tuple[int, MatchResult]:
    """Tạo cặp agent riêng cho từng ván, rồi trả kết quả cho tiến trình chính."""
    red_key = task["red_key"]
    blue_key = task["blue_key"]
    game_seed = task["game_seed"]
    same_seed_self_play = task["same_seed_self_play"]

    agent_red = create_agent(
        red_key,
        config=task["red_cfg"],
        seed=game_seed,
        instance_name=task["red_label"],
    )
    blue_seed = game_seed if not same_seed_self_play else game_seed + 10000
    agent_blue = create_agent(
        blue_key,
        config=task["blue_cfg"],
        seed=blue_seed,
        instance_name=task["blue_label"],
    )
    init_state = _decode_opening_state_json(task["opening_state_json"]) if task.get("opening_state_json") else None
    match = run_match(
        agent_red,
        agent_blue,
        seed=game_seed,
        max_turns=task["max_turns"],
        move_timeout_ms=task["move_timeout_ms"],
        strict_timeout=task["strict_timeout"],
        draw_on_max_turns=task["draw_on_max_turns"],
        record_moves=task["record_moves"],
        initial_state=init_state,
        match_id=task["match_id"],
        run_id=task["run_id"],
        budget_mode=task["budget_mode"],
        red_config_id=task["red_config_id"],
        blue_config_id=task["blue_config_id"],
        slot_a_side=task["slot_a_side"],
        opening_id=task.get("opening_id"),
        opening_family=task.get("opening_family"),
        opening_prefix_turns=int(task.get("opening_prefix_turns") or 0),
    )
    return task["idx"], match


def _ensure_worker_pythonpath() -> None:
    """Bảo đảm tiến trình con `spawn` trên Windows luôn tìm thấy `packages/` và giới hạn luồng BLAS/OMP."""
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("MKL_NUM_THREADS", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")
    existing = os.environ.get("PYTHONPATH", "")
    parts = [p for p in existing.split(os.pathsep) if p] if existing else []
    changed = False
    for p in (str(PACKAGES_DIR), str(EXPERIMENTS_DIR)):
        if p not in parts:
            parts.insert(0, p)
            changed = True
    if changed:
        os.environ["PYTHONPATH"] = os.pathsep.join(parts)


def run_head_to_head(
    agent_a_name: str,
    agent_b_name: str,
    *,
    games_per_pair: int = 200,
    side_balance: bool = True,
    base_seed: int = DEFAULT_SEED,
    seeds: Sequence[int] | None = None,
    max_turns: int = 300,
    budget_mode: str = "default",
    move_timeout_ms: float | None = None,
    strict_timeout: bool = False,
    draw_on_max_turns: bool = False,
    agent_configs: dict[str, dict[str, Any]] | None = None,
    config_a: dict[str, Any] | None = None,
    config_b: dict[str, Any] | None = None,
    agent_a_label: str | None = None,
    agent_b_label: str | None = None,
    record_moves: bool = True,
    run_id: str | None = None,
    show_progress: bool = True,
    max_workers: int = 1,
    opening_suite: Sequence[dict[str, Any]] | Path | str | None = None,
) -> list[MatchResult]:
    """Chạy một cặp đấu gồm `games_per_pair` ván, tự động đảo bên Đỏ/Xanh nếu `side_balance=True`."""
    if games_per_pair <= 0:
        raise ValueError("`games_per_pair` phải lớn hơn 0.")

    name_a = normalize_agent_name(agent_a_name)
    name_b = normalize_agent_name(agent_b_name)
    label_a = agent_a_label or name_a
    label_b = agent_b_label or name_b

    cfg_map = agent_configs or {}
    resolved_cfg_a = deepcopy(config_a if config_a is not None else cfg_map.get(name_a))
    resolved_cfg_b = deepcopy(config_b if config_b is not None else cfg_map.get(name_b))

    cfg_id_a = resolve_agent_config_id(name_a, resolved_cfg_a)
    cfg_id_b = resolve_agent_config_id(name_b, resolved_cfg_b)
    openings = load_opening_suite(opening_suite)

    tasks: list[dict[str, Any]] = []
    for idx in range(games_per_pair):
        swap_sides = side_balance and (idx % 2 == 1)
        game_seed = _select_game_seed(idx, side_balance=side_balance, base_seed=base_seed, seeds=seeds)
        pair_slot = idx // 2 if side_balance else idx
        opening_entry = openings[pair_slot % len(openings)] if openings else None

        if swap_sides:
            red_key, blue_key = name_b, name_a
            red_label, blue_label = label_b, label_a
            red_cfg, blue_cfg = resolved_cfg_b, resolved_cfg_a
            red_cid, blue_cid = cfg_id_b, cfg_id_a
            slot_a_side = "blue"
        else:
            red_key, blue_key = name_a, name_b
            red_label, blue_label = label_a, label_b
            red_cfg, blue_cfg = resolved_cfg_a, resolved_cfg_b
            red_cid, blue_cid = cfg_id_a, cfg_id_b
            slot_a_side = "red"

        tasks.append(
            {
                "idx": idx,
                "red_key": red_key,
                "blue_key": blue_key,
                "red_label": red_label,
                "blue_label": blue_label,
                "red_cfg": red_cfg,
                "blue_cfg": blue_cfg,
                "red_config_id": red_cid,
                "blue_config_id": blue_cid,
                "slot_a_side": slot_a_side,
                "game_seed": game_seed,
                "same_seed_self_play": (red_key == blue_key and red_cid == blue_cid),
                "max_turns": max_turns,
                "budget_mode": budget_mode,
                "move_timeout_ms": move_timeout_ms,
                "strict_timeout": strict_timeout,
                "draw_on_max_turns": draw_on_max_turns,
                "record_moves": record_moves,
                "run_id": run_id,
                "match_id": f"{red_label}_vs_{blue_label}_g{idx + 1:04d}_s{game_seed}",
                "opening_id": opening_entry["opening_id"] if opening_entry else None,
                "opening_family": opening_entry.get("family") if opening_entry else None,
                "opening_prefix_turns": int(opening_entry.get("prefix_completed_turns", 0)) if opening_entry else 0,
                "opening_state_json": opening_entry["state_json"] if opening_entry else None,
            }
        )

    use_parallel = max_workers > 1 and not (is_custom_registered(name_a) or is_custom_registered(name_b))
    if max_workers > 1 and not use_parallel:
        warnings.warn(
            "Tác tử tùy biến trong `_CUSTOM_REGISTRY` có thể không pickle được qua `ProcessPoolExecutor`; tự động chuyển về chạy tuần tự.",
            RuntimeWarning,
            stacklevel=2,
        )

    ordered_results: list[MatchResult | None] = [None] * games_per_pair
    desc = f"{label_a} vs {label_b} [{budget_mode}]"

    if use_parallel:
        _ensure_worker_pythonpath()
        worker_count = min(int(max_workers), games_per_pair)
        mp_ctx = multiprocessing.get_context("spawn")
        try:
            with ProcessPoolExecutor(max_workers=worker_count, mp_context=mp_ctx,
                                     initializer=_disable_worker_tracking) as executor:
                futures = [executor.submit(_run_head_to_head_worker, task) for task in tasks]
                for fut in tqdm(as_completed(futures), total=len(tasks), desc=desc, disable=not show_progress):
                    idx, res = fut.result()
                    ordered_results[idx] = res
        except (BrokenProcessPool, PermissionError) as exc:
            remaining = [task for task in tasks if ordered_results[task["idx"]] is None]
            use_threads = os.environ.get("COMMANDER_CHESS_ENGINE") == "cpp"
            fallback = f"{worker_count} luồng" if use_threads else "1 worker"
            warnings.warn(
                f"Không thể tiếp tục ProcessPoolExecutor ({type(exc).__name__}); "
                f"chạy {len(remaining)} ván chưa nhận kết quả bằng {fallback}.",
                RuntimeWarning,
                stacklevel=2,
            )
            if use_threads and remaining:
                with ThreadPoolExecutor(max_workers=worker_count) as executor:
                    futures = [executor.submit(_run_head_to_head_worker, task) for task in remaining]
                    for fut in tqdm(as_completed(futures), total=len(remaining), desc=desc, disable=not show_progress):
                        idx, res = fut.result()
                        ordered_results[idx] = res
            else:
                for task in tqdm(remaining, desc=desc, disable=not show_progress):
                    idx, res = _run_head_to_head_worker(task)
                    ordered_results[idx] = res
    else:
        for task in tqdm(tasks, total=len(tasks), desc=desc, disable=not show_progress):
            idx, res = _run_head_to_head_worker(task)
            ordered_results[idx] = res

    return [r for r in ordered_results if r is not None]


def run_round_robin(
    agent_names: list[str],
    *,
    games_per_pair: int = 200,
    side_balance: bool = True,
    base_seed: int = DEFAULT_SEED,
    seeds: Sequence[int] | None = None,
    max_turns: int = 300,
    budget_mode: str = "default",
    move_timeout_ms: float | None = None,
    strict_timeout: bool = False,
    draw_on_max_turns: bool = False,
    agent_configs: dict[str, dict[str, Any]] | None = None,
    record_moves: bool = True,
    run_id: str | None = None,
    show_progress: bool = True,
    max_workers: int = 1,
) -> TournamentResult:
    """Tổ chức giải đấu vòng tròn (mỗi cặp đấu đủ `games_per_pair` ván, đảo màu Đỏ/Xanh)."""
    normalized = [normalize_agent_name(n) for n in agent_names]
    if len(set(normalized)) < 2:
        raise ValueError("Round-robin cần ít nhất 2 tác tử phân biệt.")

    all_matches: list[MatchResult] = []
    pair_matches: dict[tuple[str, str], list[MatchResult]] = {}

    pair_offset = 0
    for i in range(len(normalized)):
        for j in range(i + 1, len(normalized)):
            a_name, b_name = normalized[i], normalized[j]
            matches = run_head_to_head(
                a_name,
                b_name,
                games_per_pair=games_per_pair,
                side_balance=side_balance,
                base_seed=base_seed + pair_offset * 1000,
                seeds=seeds,
                max_turns=max_turns,
                budget_mode=budget_mode,
                move_timeout_ms=move_timeout_ms,
                strict_timeout=strict_timeout,
                draw_on_max_turns=draw_on_max_turns,
                agent_configs=agent_configs,
                record_moves=record_moves,
                run_id=run_id,
                show_progress=show_progress,
                max_workers=max_workers,
            )
            pair_matches[(a_name, b_name)] = matches
            all_matches.extend(matches)
            pair_offset += 1

    return TournamentResult(
        agent_names=normalized,
        games_per_pair=games_per_pair,
        side_balance=side_balance,
        base_seed=base_seed,
        matches=all_matches,
        pair_matches=pair_matches,
    )


__all__ = [
    "TournamentResult",
    "run_head_to_head",
    "run_round_robin",
]
