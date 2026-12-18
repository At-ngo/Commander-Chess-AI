"""Fit CCHEF weights from a locked static or Minimax-leaf corpus."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize, minimize_scalar
from scipy.special import expit

from agents.evaluation import CCHEFEvaluator
from agents.evaluation.pst import pst_phase
from agents.evaluation.weights import FEATURE_NAMES
from commander_game_engine.game_state import Player
from commander_game_engine.native_backend import decode_state


def minimax_profile(search_config: dict) -> dict:
    """Identity of the frozen evaluator and shortlist used to sample leaves."""
    evaluator_bytes = json.dumps(search_config["evaluator_config"], sort_keys=True).encode()
    return {
        "depth": search_config["depth"],
        "max_nodes": search_config["max_nodes"],
        "candidate_k": search_config["candidate_k"],
        "tie_breaking": search_config["tie_breaking"],
        "search_profile": search_config.get("search_profile"),
        "evaluator_sha256": sha256(evaluator_bytes).hexdigest(),
    }


def fit_h6_corpus(manifest_path: Path, baseline: dict, *, rules_version: str) -> dict:
    if baseline["variant"] != "H6":
        raise ValueError("Bộ fit tĩnh EXP-09 hiện áp dụng cho H6.")
    return _fit_corpus(manifest_path, baseline, rules_version=rules_version)


def fit_minimax_corpus(manifest_path: Path, search_config: dict, *, rules_version: str) -> dict:
    return _fit_corpus(
        manifest_path, search_config["evaluator_config"],
        rules_version=rules_version, search_profile=minimax_profile(search_config),
    )


def _load_corpus(manifest_path, columns, *, rules_version, search_profile=None):
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["rules_version"] != rules_version or manifest["perspective"] != "red":
        raise ValueError("Corpus Texel phải dùng đúng phiên bản luật và góc nhìn Đỏ.")
    sample_kind = "minimax_leaf" if search_profile is not None else "static"
    if manifest.get("sample_kind", "static") != sample_kind:
        raise ValueError(f"Corpus phải khai báo sample_kind={sample_kind}.")
    if search_profile is not None and manifest.get("search_profile") != search_profile:
        raise ValueError("Corpus lá phải dùng đúng evaluator và cấu hình Minimax đối chứng.")

    samples = manifest_path.parent / manifest["samples_csv"]
    with samples.open("rb") as stream:
        digest = sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != manifest["samples_sha256"]:
        raise ValueError("Checksum corpus Texel không khớp manifest.")

    identifiers = ["split", "game_id", "state_hash", "result_status", "red_result"]
    rows = pd.read_csv(samples, usecols=[*identifiers, *columns], dtype={"game_id": "string", "state_hash": "string"})
    if set(rows["split"]) != {"tuning", "validation"} or not rows["result_status"].eq("completed").all():
        raise ValueError("Corpus fit cần ván hoàn tất ở hai tập tuning/validation.")
    if rows[["game_id", "state_hash"]].isna().any().any() or not rows["red_result"].isin([0.0, 0.5, 1.0]).all():
        raise ValueError("Thiếu mã ván/hash hoặc nhãn thắng, hòa, thua không hợp lệ.")
    if not rows.groupby("game_id")["red_result"].nunique().eq(1).all():
        raise ValueError("Các thế trong cùng một ván phải mang cùng kết quả.")
    training = rows[rows["split"].eq("tuning")]
    validation = rows[rows["split"].eq("validation")]
    if set(training["game_id"]) & set(validation["game_id"]):
        raise ValueError("Ván đấu trùng giữa tuning và validation.")
    if set(training["state_hash"]) & set(validation["state_hash"]):
        raise ValueError("Thế cờ trùng giữa tuning và validation.")
    if training["red_result"].nunique() < 2:
        raise ValueError("Tập tuning cần có nhiều hơn một loại kết quả.")

    return training, validation, digest.hexdigest(), sample_kind


def _fit_corpus(manifest_path, baseline, *, rules_version, search_profile=None):
    evaluator = CCHEFEvaluator(baseline)
    if evaluator.weight_normalization == "none":
        raise ValueError("Texel yêu cầu evaluator chuẩn hóa tổng trọng số bằng 1.")
    active = evaluator.enabled_features
    phases = ("opening", "middlegame", "endgame")
    phased = evaluator.variant == "H7"
    columns = [*FEATURE_NAMES, *phases] if phased else list(FEATURE_NAMES)
    training, validation, digest, sample_kind = _load_corpus(
        manifest_path, columns, rules_version=rules_version, search_profile=search_profile,
    )

    scales = np.array([evaluator.scales[key] for key in active], dtype=float)
    weights = np.array([evaluator.effective_weights[key] for key in active], dtype=float)

    def arrays(frame):
        raw = frame[list(active)].to_numpy(dtype=float)
        if not np.isfinite(raw).all():
            raise ValueError("Corpus Texel chứa điểm thành phần không hữu hạn.")
        per_game = 1.0 / frame.groupby("game_id", sort=False)["red_result"].transform("size").to_numpy()
        modifiers = None
        if phased:
            ratios = frame[list(phases)].to_numpy(dtype=float)
            if not np.isfinite(ratios).all() or (ratios < 0).any() or not np.allclose(ratios.sum(axis=1), 1):
                raise ValueError("Tỷ lệ opening/middlegame/endgame phải không âm và có tổng bằng 1.")
            phase_weights = [[evaluator.phase_modifiers[phase][f] for f in active] for phase in phases]
            modifiers = ratios @ np.array(phase_weights)
        return np.clip(raw / scales, -1.0, 1.0), frame["red_result"].to_numpy(), per_game, modifiers

    def loss(data, w, slope):
        features, target, per_game, modifiers = data
        if modifiers is None:
            score = features @ w
        else:
            effective = modifiers * w
            total = effective.sum(axis=1)
            if (total <= 0).any():
                return 1.0
            score = (features * effective).sum(axis=1) / total
        return float(np.average((expit(slope * score) - target) ** 2, weights=per_game))

    tuning_data, validation_data = arrays(training), arrays(validation)
    calibration = minimize_scalar(lambda slope: loss(tuning_data, weights, slope), bounds=(0, 100), method="bounded")
    if not calibration.success:
        raise RuntimeError(f"Hiệu chỉnh hệ số logistic thất bại: {calibration.message}")
    slope = float(calibration.x)
    fit = minimize(
        lambda candidate: loss(tuning_data, candidate, slope), weights, method="SLSQP",
        bounds=[(0.0, 1.0)] * len(active),
        constraints={"type": "eq", "fun": lambda candidate: candidate.sum() - 1.0},
        options={"ftol": 1e-10, "maxiter": 500},
    )
    if not fit.success:
        raise RuntimeError(f"Texel fit thất bại: {fit.message}")
    candidate_weights = fit.x / fit.x.sum()
    candidate = deepcopy(baseline)
    candidate["weights"] = dict.fromkeys(FEATURE_NAMES, 0.0)
    candidate["weights"].update(zip(active, candidate_weights.tolist()))

    features, _, per_game, modifiers = validation_data
    candidate_validation_loss = loss(validation_data, candidate_weights, slope)

    feature_ablation = {}
    if search_profile is None:
        for index, feature in enumerate(active):
            without = candidate_weights.copy()
            without[index] = 0.0
            remaining = without.sum()
            feature_ablation[feature] = (
                loss(validation_data, without / remaining, slope) - candidate_validation_loss
                if remaining > 1e-12 else None
            )
    def mean_abs_contribution(w):
        used = w
        if modifiers is not None:
            used = modifiers * w
            used = used / used.sum(axis=1, keepdims=True)
        values = np.average(np.abs(features * used), axis=0, weights=per_game)
        result = dict.fromkeys(FEATURE_NAMES, 0.0)
        result.update(zip(active, values.tolist()))
        return result

    return {
        "rules_version": rules_version,
        "sample_kind": sample_kind,
        "search_profile": search_profile,
        "samples_sha256": digest,
        "logistic_slope": slope,
        "tuning_games": int(training["game_id"].nunique()),
        "validation_games": int(validation["game_id"].nunique()),
        "tuning_rows": len(training),
        "validation_rows": len(validation),
        "baseline_validation_loss": loss(validation_data, weights, slope),
        "candidate_validation_loss": candidate_validation_loss,
        "validation_loss_delta_without_feature": feature_ablation,
        "baseline_validation_mean_abs_contribution": mean_abs_contribution(weights),
        "candidate_validation_mean_abs_contribution": mean_abs_contribution(candidate_weights),
        "candidate_evaluator": candidate,
    }


def fit_pst_corpus(manifest_path: Path, baseline: dict, *, rules_version: str) -> dict:
    """Fit a multiplier per piece type and phase while keeping cell shapes and CCHEF fixed."""
    training, validation, digest, _ = _load_corpus(
        manifest_path, ["state_json"], rules_version=rules_version,
    )
    evaluator = CCHEFEvaluator(baseline)
    _, midgame, endgame = evaluator.pst
    two_phase = baseline["pst"].get("endgame") is not None
    kinds = tuple(midgame)
    initial = np.ones(len(kinds) * (2 if two_phase else 1))
    base_without_pst = deepcopy(baseline)
    for phase in ("midgame", "endgame"):
        if phase in base_without_pst["pst"]:
            base_without_pst["pst"][phase] = {
                kind.value: [0.0] * 132 for kind in kinds
            }
    without_pst = CCHEFEvaluator(base_without_pst)
    scale = evaluator.scales["P"]

    def arrays(frame):
        design, raw_position, other_score, position_weight = [], [], [], []
        for state_json in frame["state_json"]:
            pieces, player, status, turn, count, compound, scores, terminal = json.loads(state_json)
            pieces = [(pid, kind, color, tuple(pos) if pos is not None else None, parent, cargo, hero)
                      for pid, kind, color, pos, parent, cargo, hero in pieces]
            if compound is not None:
                root, origin, used, acted = compound
                compound = (root, tuple(origin), used, acted)
            state = decode_state((pieces, player, status, turn, count, compound, scores, terminal))
            state.validate_structure()
            report = without_pst.evaluate_breakdown(state, Player.RED)
            if report.is_terminal:
                raise ValueError("Corpus PST phải chứa thế tĩnh chưa kết thúc từ ván đã hoàn tất.")
            phase = pst_phase(state) if two_phase else 1.0
            mid = dict.fromkeys(kinds, 0.0)
            end = dict.fromkeys(kinds, 0.0)
            for piece in state.pieces.values():
                kind = piece.piece_type
                if piece.carried_by is not None or piece.position is None or kind not in mid:
                    continue
                y, x = piece.position
                red = piece.owner == Player.RED
                square = (y if red else 11 - y) * 11 + x
                sign = 1 if red else -1
                mid[kind] += sign * phase * midgame[kind][square]
                if two_phase:
                    end[kind] += sign * (1.0 - phase) * endgame[kind][square]
            design.append([*mid.values(), *end.values()] if two_phase else list(mid.values()))
            raw_position.append(report.raw_components["P"])
            weight = report.weights_used["P"]
            other_score.append(report.total_score - weight * report.normalized_components["P"])
            position_weight.append(weight)
        per_game = 1.0 / frame.groupby("game_id", sort=False)["red_result"].transform("size").to_numpy()
        return (np.asarray(design), np.asarray(raw_position), np.asarray(other_score),
                np.asarray(position_weight), frame["red_result"].to_numpy(), per_game)

    def loss(data, multipliers, slope):
        design, raw_p, other, weight, target, per_game = data
        score = other + weight * np.clip((raw_p + design @ multipliers) / scale, -1.0, 1.0)
        return float(np.average((expit(slope * score) - target) ** 2, weights=per_game))

    tuning, held = arrays(training), arrays(validation)
    calibration = minimize_scalar(lambda slope: loss(tuning, initial, slope), bounds=(0, 100), method="bounded")
    if not calibration.success:
        raise RuntimeError(f"Hiệu chỉnh hệ số logistic PST thất bại: {calibration.message}")
    slope = float(calibration.x)
    fit = minimize(
        lambda v: loss(tuning, v, slope) + 0.001 * np.mean((v - 1.0) ** 2),
        initial, bounds=[(0.0, 3.0)] * len(initial), method="L-BFGS-B",
    )
    if not fit.success:
        raise RuntimeError(f"Fit PST Texel thất bại: {fit.message}")
    candidate = deepcopy(baseline)
    multipliers = {}
    for index, phase in enumerate(("midgame", "endgame") if two_phase else ("midgame",)):
        values = fit.x[index * len(kinds):(index + 1) * len(kinds)]
        multipliers[phase] = dict(zip((kind.value for kind in kinds), values.tolist()))
        candidate["pst"][phase] = {
            kind: [value * multipliers[phase][kind] for value in row]
            for kind, row in baseline["pst"][phase].items()
        }
    return {
        "rules_version": rules_version, "samples_sha256": digest, "logistic_slope": slope,
        "tuning_games": int(training["game_id"].nunique()),
        "validation_games": int(validation["game_id"].nunique()),
        "multipliers": multipliers,
        "baseline_validation_loss": loss(held, initial, slope),
        "candidate_validation_loss": loss(held, fit.x, slope),
        "candidate_evaluator": candidate,
    }
