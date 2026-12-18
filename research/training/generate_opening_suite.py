"""Generate and lock the 100-position balanced DEC-029 Opening Suite (Fishtest-style).

Each opening in `dec029_opening_suite_100.json`:
- Originates from the authoritative DEC-029 initial setup via verified legal actions.
- Completes 1 or 2 full rounds (2 or 4 completed turns, so Red and Blue have moved
  equally, `compound_turn is None`, and `current_player == Player.RED`).
- Satisfies strict balance filters: `game_status == ONGOING`, neither Commander in
  check, `|raw_M| <= 10.0`, and `|h6_score_red| <= 0.12`.
- Is deduplicated by canonical board hash and stratified across 4 Commander-Chess
  tactical opening families:
  1. `transport_engineer`  (Công binh / vận tải chở quân & triển khai tuyến sông)
  2. `naval_coastal`       (Cơ động Hải quân & hành lang bờ biển / cửa sông)
  3. `ford_crossing`       (Bộ binh / Xe tăng tiếp cận ngầm vượt sông)
  4. `central_air_defense` (Cao xạ / Tên lửa / Máy bay kiểm soát không phận & trung tâm)
"""

from __future__ import annotations

import argparse
from hashlib import blake2b, sha256
import json
import math
import os
from pathlib import Path
import random
import sys
from typing import Any

os.environ.setdefault("COMMANDER_CHESS_ENGINE", "cpp")
os.environ.setdefault("COMMANDER_CHESS_SEARCH", os.environ["COMMANDER_CHESS_ENGINE"])
os.environ.setdefault("COMMANDER_CHESS_EVALUATOR", os.environ["COMMANDER_CHESS_SEARCH"])

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _SCRIPT_DIR.parent.parent
for _p in (_PROJECT_ROOT / "packages", _PROJECT_ROOT / "research" / "experiments"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from commander_game_engine import native_backend
from commander_game_engine.actions import ActionType, TurnCommand
from commander_game_engine.engine import apply_action, apply_turn_command, preview_action
from commander_game_engine.game_state import GameState, GameStatus, PieceType, Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions
from commander_game_engine.native_backend import decode_state, encode_state
from commander_game_engine.rules import is_commander_in_check

from agents import native_search
from agents.base import format_action_str
from agents.evaluation import CCHEFEvaluator
from agents.native_search import cchef_config
from common.config import load_experiment_config

FAMILIES: tuple[str, ...] = (
    "transport_engineer",
    "naval_coastal",
    "ford_crossing",
    "central_air_defense",
)


def _activate_cpp_if_available() -> None:
    if os.environ.get("COMMANDER_CHESS_ENGINE") == "python":
        return
    try:
        import commander_game_engine_native as native
    except ImportError:
        return
    native_backend._native = native
    native_backend.ENGINE_BACKEND = "cpp"
    native_search.SEARCH_BACKEND = "cpp"
    native_search.EVALUATOR_BACKEND = "cpp"


def canonical_opening_hash(state: GameState) -> str:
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
    ct_tok = (
        (ct.root_transport_id, tuple(ct.origin), ct.actions_used, tuple(sorted(ct.acted_piece_ids)))
        if ct is not None
        else None
    )
    payload = repr((state.current_player.value, state.game_status.value, ct_tok, pieces)).encode("utf-8")
    return blake2b(payload, digest_size=12).hexdigest()


def _classify_opening_family(state: GameState, initial: GameState, actions_str: list[str]) -> str:
    # 1. Check transport / boarding or engineer river-line mobilization.
    for pid, p in state.pieces.items():
        if p.carried_by is not None:
            return "transport_engineer"
        init_p = initial.pieces.get(pid)
        if p.piece_type == PieceType.ENGINEER and init_p and p.position != init_p.position:
            return "transport_engineer"
    if any("board" in a or "engineer" in a for a in actions_str):
        return "transport_engineer"

    # 2. Check naval / coastal corridor movement.
    for pid, p in state.pieces.items():
        init_p = initial.pieces.get(pid)
        if p.piece_type == PieceType.NAVY and init_p and p.position != init_p.position:
            return "naval_coastal"

    # 3. Check ford approach by ground combat units (rows 4..7 near cols 4..8).
    for pid, p in state.pieces.items():
        init_p = initial.pieces.get(pid)
        if (
            p.piece_type in (PieceType.TANK, PieceType.INFANTRY, PieceType.MILITIA)
            and init_p
            and p.position is not None
            and p.position != init_p.position
            and 4 <= p.position[0] <= 7
        ):
            return "ford_crossing"

    return "central_air_defense"


def _family_action_bonus(act: Any, state: GameState, target_family: str) -> float:
    pid = getattr(act, "piece_id", "") or ""
    piece = state.pieces.get(pid)
    atype = getattr(act, "action_type", None)
    end = getattr(act, "end", None)

    if target_family == "transport_engineer":
        if atype in (ActionType.BOARD, ActionType.PICKUP):
            return 0.08
        if piece and piece.piece_type == PieceType.ENGINEER:
            return 0.06
    elif target_family == "naval_coastal":
        if piece and piece.piece_type == PieceType.NAVY:
            return 0.08
    elif target_family == "ford_crossing":
        if piece and piece.piece_type in (PieceType.TANK, PieceType.INFANTRY, PieceType.MILITIA):
            if end is not None and 4 <= end[0] <= 7 and 4 <= end[1] <= 8:
                return 0.07
            return 0.03
    elif target_family == "central_air_defense":
        if piece and piece.piece_type in (PieceType.ANTI_AIRCRAFT, PieceType.MISSILE, PieceType.AIRCRAFT, PieceType.ARTILLERY):
            return 0.07
    return 0.0


def _sample_guided_action(
    state: GameState,
    legal: list[Any],
    evaluator: CCHEFEvaluator,
    rng: random.Random,
    *,
    target_family: str,
    top_k: int = 10,
    temperature: float = 0.06,
) -> Any:
    if len(legal) == 1:
        return legal[0]
    curr = state.current_player
    side_idx = 0 if curr == Player.RED else 1

    candidates: list[tuple[Any, GameState, float]] = []
    for act in legal:
        res = preview_action(state, act)
        if not res.accepted or res.state is None or res.terminal:
            continue
        bonus = _family_action_bonus(act, state, target_family)
        candidates.append((act, res.state, bonus))

    if not candidates:
        return rng.choice(legal)

    scored: list[tuple[float, Any]] = []
    if native_backend.ENGINE_BACKEND == "cpp" and native_search.EVALUATOR_BACKEND == "cpp":
        import commander_game_engine_native as native

        batch = [encode_state(st) for _, st, _ in candidates]
        res_batch = native.evaluate_cchef_batch(batch, side_idx, cchef_config(evaluator))
        for (act, _, bonus), entry in zip(candidates, res_batch):
            scored.append((float(entry[0]) + bonus, act))
    else:
        for act, st, bonus in candidates:
            sc, _, _ = evaluator.evaluate_state(st, curr)
            scored.append((float(sc) + bonus, act))

    scored.sort(key=lambda item: item[0], reverse=True)
    best = scored[0][0]
    shortlist = [item for item in scored[:top_k] if (best - item[0]) <= 0.18] or scored[:1]
    logits = [(sc - best) / max(1e-3, temperature) for sc, _ in shortlist]
    max_l = max(logits)
    weights = [math.exp(max(-20.0, l - max_l)) for l in logits]
    return rng.choices([act for _, act in shortlist], weights=weights, k=1)[0]


def _eval_red_balance(state: GameState, evaluator: CCHEFEvaluator) -> tuple[float, float, bool]:
    if native_backend.ENGINE_BACKEND == "cpp" and native_search.EVALUATOR_BACKEND == "cpp":
        import commander_game_engine_native as native

        total, raw, _, _, is_term = native.evaluate_cchef(encode_state(state), 0, cchef_config(evaluator))
        return float(total), float(raw[0]), bool(is_term)
    rep = evaluator.evaluate_breakdown(state, Player.RED)
    return float(rep.total_score), float(rep.raw_components["M"]), bool(rep.is_terminal)


def generate_opening_suite(
    *,
    output_path: Path = Path("research/datasets/openings/dec029_opening_suite_100.json"),
    num_openings: int = 100,
    max_abs_score: float = 0.12,
    max_abs_material: float = 10.0,
    seed: int = 20261211,
) -> dict[str, Any]:
    """Generate `num_openings` unique, balanced, replay-verified DEC-029 opening positions."""
    _activate_cpp_if_available()
    cfg09 = load_experiment_config("09_test_heuristic_agent")
    rules_version = str(cfg09["rules_version"])
    evaluator = CCHEFEvaluator(cfg09["reference_evaluator"])
    initial = create_initial_state()
    initial_hash = canonical_opening_hash(initial)

    rng = random.Random(seed)
    seen_hashes: set[str] = {initial_hash}
    by_family: dict[str, list[dict[str, Any]]] = {fam: [] for fam in FAMILIES}
    quota_per_family = math.ceil(num_openings / len(FAMILIES))

    attempts = 0
    max_attempts = num_openings * 60
    while sum(len(v) for v in by_family.values()) < num_openings and attempts < max_attempts:
        attempts += 1
        # Prioritize under-filled families first.
        unfilled = [fam for fam in FAMILIES if len(by_family[fam]) < quota_per_family]
        target_fam = rng.choice(unfilled if unfilled else list(FAMILIES))
        # Target turn_number = 3 (2 completed turns: 1 Red + 1 Blue) or 5 (4 completed turns: 2 Red + 2 Blue).
        target_turn_number = 3 if (attempts % 2 == 1) else 5

        state = create_initial_state()
        actions_log: list[str] = []
        guard = 0
        valid_rollout = True
        while state.turn_number < target_turn_number and guard < 24:
            if state.game_status != GameStatus.ONGOING:
                valid_rollout = False
                break
            legal = generate_legal_actions(state)
            if not legal:
                valid_rollout = False
                break
            act = _sample_guided_action(state, legal, evaluator, rng, target_family=target_fam)
            actions_log.append(format_action_str(act))
            res = apply_turn_command(state, act) if isinstance(act, TurnCommand) else apply_action(state, act)
            if not res.accepted or res.state is None or res.terminal:
                valid_rollout = False
                break
            state = res.state
            guard += 1

        if not valid_rollout:
            continue
        if state.game_status != GameStatus.ONGOING or state.compound_turn is not None:
            continue
        if state.current_player != Player.RED or state.turn_number != target_turn_number:
            continue
        if is_commander_in_check(state, Player.RED) or is_commander_in_check(state, Player.BLUE):
            continue

        sh = canonical_opening_hash(state)
        if sh in seen_hashes:
            continue

        score_red, raw_m, is_term = _eval_red_balance(state, evaluator)
        if is_term or abs(score_red) > max_abs_score or abs(raw_m) > max_abs_material:
            continue

        actual_fam = _classify_opening_family(state, initial, actions_log)
        bucket_fam = actual_fam if len(by_family[actual_fam]) < quota_per_family else target_fam
        if sum(len(v) for v in by_family.values()) >= num_openings:
            break

        seen_hashes.add(sh)
        by_family[bucket_fam].append({
            "family": actual_fam,
            "prefix_completed_turns": target_turn_number - 1,
            "hand_off_turn_number": state.turn_number,
            "side_to_move": state.current_player.value,
            "state_hash": sh,
            "h6_score_red": round(score_red, 6),
            "raw_material_diff": round(raw_m, 2),
            "prefix_actions": actions_log,
            "state_json": json.dumps(encode_state(state), separators=(",", ":")),
        })

    # Interleave across families so any prefix slice (e.g., first 10 or 50 openings) is balanced across all 4 families.
    interleaved: list[dict[str, Any]] = []
    max_len = max((len(v) for v in by_family.values()), default=0)
    for idx in range(max_len):
        for fam in FAMILIES:
            if idx < len(by_family[fam]) and len(interleaved) < num_openings:
                interleaved.append(by_family[fam][idx])

    if len(interleaved) < num_openings:
        raise RuntimeError(f"Chỉ sinh được {len(interleaved)}/{num_openings} thế khai cuộc cân bằng.")

    openings_out: list[dict[str, Any]] = []
    family_counts: dict[str, int] = {}
    for i, item in enumerate(interleaved, start=1):
        oid = f"dec029_open_{i:03d}"
        fam = item["family"]
        family_counts[fam] = family_counts.get(fam, 0) + 1
        openings_out.append({"opening_id": oid, **item})

    openings_digest = sha256(
        json.dumps([o["state_hash"] for o in openings_out], separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    payload = {
        "suite_id": f"dec029_balanced_{num_openings}",
        "rules_version": rules_version,
        "seed": seed,
        "num_openings": len(openings_out),
        "max_abs_score": max_abs_score,
        "max_abs_material": max_abs_material,
        "family_distribution": family_counts,
        "openings_sha256": openings_digest,
        "openings": openings_out,
    }

    out_path = _PROJECT_ROOT / output_path if not Path(output_path).is_absolute() else Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"output_path": str(out_path), **{k: v for k, v in payload.items() if k != "openings"}}


def decode_opening_entry(entry: dict[str, Any]) -> GameState:
    """Decode an opening entry's `state_json` back into an immutable `GameState`."""
    pieces, player, status, turn, count, compound, scores, terminal = json.loads(entry["state_json"])
    pieces = [
        (pid, kind, color, tuple(pos) if pos is not None else None, parent, cargo, hero)
        for pid, kind, color, pos, parent, cargo, hero in pieces
    ]
    if compound is not None:
        root, origin, used, acted = compound
        compound = (root, tuple(origin), used, acted)
    return decode_state((pieces, player, status, turn, count, compound, scores, terminal))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output_path",
        type=Path,
        default=Path("research/datasets/openings/dec029_opening_suite_100.json"),
    )
    parser.add_argument("--num_openings", type=int, default=100)
    parser.add_argument("--max_abs_score", type=float, default=0.12)
    parser.add_argument("--max_abs_material", type=float, default=10.0)
    parser.add_argument("--seed", type=int, default=20261211)
    args = parser.parse_args()
    summary = generate_opening_suite(
        output_path=args.output_path,
        num_openings=args.num_openings,
        max_abs_score=args.max_abs_score,
        max_abs_material=args.max_abs_material,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
