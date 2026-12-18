"""Khởi tạo run từ YAML và ghi cấu hình thực tế của từng cặp."""

from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from .agent_factory import normalize_agent_name, resolve_agent_config_id
from .config import DEFAULT_AGENT_CONFIGS, deep_merge, load_experiment_config
from .data_logger import ExperimentLogger
from .imports import EXPERIMENTS_DIR, PACKAGES_DIR, PROJECT_ROOT
from .tournament import _select_game_seed, load_opening_suite, run_head_to_head
from commander_game_engine.move_generator import GEOMETRY_BACKEND
from commander_game_engine.native_backend import ENGINE_BACKEND
from agents.native_search import EVALUATOR_BACKEND, SEARCH_BACKEND


def _geometry_metadata():
    metadata = {"backend": "cpp" if ENGINE_BACKEND == "cpp" else GEOMETRY_BACKEND,
                "engine": ENGINE_BACKEND, "search": SEARCH_BACKEND, "evaluator": EVALUATOR_BACKEND}
    if metadata["backend"] == "cpp":
        import commander_game_engine_native

        binary = Path(commander_game_engine_native.__file__)
        metadata["binary_sha256"] = sha256(binary.read_bytes()).hexdigest()
    return metadata


def _fingerprint(config, geometry):
    digest = sha256(json.dumps(config, sort_keys=True).encode())
    digest.update(json.dumps(geometry, sort_keys=True).encode())
    sources = sorted(PACKAGES_DIR.rglob("*.py"))
    sources += sorted((EXPERIMENTS_DIR / "common").glob("*.py"))
    sources.append(EXPERIMENTS_DIR / f"{config['experiment_id']}.ipynb")
    for source in sources:
        digest.update(source.name.encode())
        digest.update(sha256(source.read_bytes()).digest())
    return digest.hexdigest()


def _logged_pair(logger, a, b, *, pair_id=None, default_opening_suite=None, **options):
    suite_source = options.pop("opening_suite", default_opening_suite)
    openings = load_opening_suite(suite_source)
    configs = options.get("agent_configs") or {}
    resolved = {}
    for side, name in (("a", a), ("b", b)):
        key = normalize_agent_name(name)
        override = options.get(f"config_{side}")
        resolved[side] = deep_merge(
            DEFAULT_AGENT_CONFIGS.get(key, {}),
            override if override is not None else (configs.get(key) or {}),
        )
    balanced = options["side_balance"]
    same_config = (
        normalize_agent_name(a) == normalize_agent_name(b)
        and resolve_agent_config_id(a, resolved["a"]) == resolve_agent_config_id(b, resolved["b"])
    )
    schedule = []
    for index in range(options["games_per_pair"]):
        seed = _select_game_seed(
            index, side_balance=balanced, base_seed=options["base_seed"], seeds=options.get("seeds"),
        )
        pair_slot = index // 2 if balanced else index
        opening_entry = openings[pair_slot % len(openings)] if openings else None
        schedule.append({
            "game_index": index + 1,
            "slot_a_side": "blue" if balanced and index % 2 else "red",
            "game_seed": seed, "red_seed": seed, "blue_seed": seed + 10000 if same_config else seed,
            "opening_id": opening_entry["opening_id"] if opening_entry else "standard_start",
            "opening_family": opening_entry.get("family", "standard") if opening_entry else "standard",
        })
    spec = {
        "pair_id": pair_id, "agent_a": a, "agent_b": b, "agent_configs": resolved,
        "options": {key: value for key, value in options.items()
                    if key not in {"agent_configs", "config_a", "config_b"}},
        "schedule": schedule,
    }
    token = sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
    filename = f"pair_manifests/{token}.json"
    if not logger.resolve_path(filename).exists():
        logger.save_json(filename, spec)
    return run_head_to_head(a, b, **options, opening_suite=openings)


def prepare_notebook_run(experiment_id, resume_id=None, *, overrides=None):
    config = load_experiment_config(experiment_id, overrides=overrides)
    if config.get("status") != "active":
        raise ValueError(f"{experiment_id} chưa mở để chạy.")
    stage = config.get("cchef_stage")
    if stage is not None and stage not in ("tuning", "test"):
        raise ValueError("cchef_stage phải là tuning hoặc test.")
    if config.get("requires_selected_evaluator") or stage == "test":
        selection = config.get("selected_evaluator")
        if not isinstance(selection, dict):
            raise ValueError("Chưa duyệt CCHEF. Chọn ứng viên từ kết quả Texel EXP-09 trước khi chạy.")
        if selection.get("rules_version") != config["rules_version"]:
            raise ValueError("Ứng viên CCHEF đã chọn phải dùng cùng phiên bản luật với run.")
        if not all(isinstance(selection.get(k), str) and selection[k].strip()
                   for k in ("candidate_id", "source_run_id")):
            raise ValueError("Cần mã ứng viên và run tuning nguồn trong selected_evaluator.")
        evaluator = selection.get("evaluator")
        if not isinstance(evaluator, dict) or not {"variant", "weights", "scales", "enabled_features"} <= evaluator.keys():
            raise ValueError("selected_evaluator cần cấu hình CCHEF đầy đủ từ candidate_configs.json.")
        from agents.evaluation import CCHEFEvaluator

        CCHEFEvaluator(evaluator)
    if stage == "tuning":
        if not config.get("texel_corpus_manifest"):
            raise ValueError("Texel EXP-09 cần texel_corpus_manifest của các ván self-play DEC-029 đã hoàn tất.")
        for key in ("texel_corpus_manifest", "pst_tables_path", "pst_texel_corpus_manifest"):
            if config.get(key):
                input_path = PROJECT_ROOT / config[key]
                config[f"{key}_sha256"] = sha256(input_path.read_bytes()).hexdigest()
    minimax_stage = config.get("minimax_stage", "benchmark")
    if minimax_stage not in ("benchmark", "texel_validation"):
        raise ValueError("minimax_stage phải là benchmark hoặc texel_validation.")
    if minimax_stage == "texel_validation":
        if not config.get("texel_leaf_corpus_manifest"):
            raise ValueError("Texel EXP-10 cần manifest của corpus lá Minimax.")
        manifest = PROJECT_ROOT / config["texel_leaf_corpus_manifest"]
        config["texel_leaf_corpus_manifest_sha256"] = sha256(manifest.read_bytes()).hexdigest()
        runs = [
            {_select_game_seed(i, side_balance=config["side_balance"], base_seed=config["seed"], seeds=pool)
             for i in range(count)}
            for pool, count in (
                (config["texel_validation_seeds"], config["games_per_pair"]),
                (config["seeds"], config["games_per_pair"]),
                (config["ablation_seeds"], config["ablation_games_per_pair"]),
            )
        ]
        if runs[0] & (runs[1] | runs[2]):
            raise ValueError("Seed validation Texel EXP-10 trùng lịch benchmark hoặc ablation.")
    if config.get("opening_suite_path"):
        suite_path = PROJECT_ROOT / config["opening_suite_path"]
        load_opening_suite(suite_path, expected_rules_version=config["rules_version"])
        config["opening_suite_sha256"] = sha256(suite_path.read_bytes()).hexdigest()
    geometry = _geometry_metadata()
    fingerprint = _fingerprint(config, geometry)
    if resume_id:
        if not config.get("resume_supported"):
            raise ValueError(f"{experiment_id} chưa hỗ trợ resume.")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", resume_id):
            raise ValueError("run_id không hợp lệ.")
        path = Path(config["resolved_output_dir"]) / resume_id
        manifest = path / ExperimentLogger.METADATA_SUBDIR / "run_manifest.json"
        if not manifest.is_file():
            manifest = path / "run_manifest.json"
        if not manifest.is_file():
            raise FileNotFoundError(f"Thiếu manifest để resume {resume_id}.")
        if json.loads(manifest.read_text(encoding="utf-8")).get("fingerprint") != fingerprint:
            raise ValueError("Cấu hình, mã nguồn hoặc backend đã thay đổi kể từ khi tạo run.")
        logger = ExperimentLogger(path, allow_overwrite=True, structured_layout=True)
    else:
        logger = ExperimentLogger.from_config(config, run_tag=uuid4().hex)
        logger.save_json("run_manifest.json", {
            "fingerprint": fingerprint,
            "candidate_geometry": geometry,
            "run_id": logger.run_dir.name,
            "layout": {
                "metadata": ExperimentLogger.METADATA_SUBDIR,
                "tables": ExperimentLogger.TABLES_SUBDIR,
                "figures": ExperimentLogger.FIGURES_SUBDIR,
                "trees": ExperimentLogger.TREES_SUBDIR,
                "game_records": ExperimentLogger.RECORDS_SUBDIR,
            },
            "artifacts": {
                "pairs": f"{ExperimentLogger.METADATA_SUBDIR}/pair_manifests/",
                "games": f"{ExperimentLogger.TABLES_SUBDIR}/games.csv",
                "moves": f"{ExperimentLogger.TABLES_SUBDIR}/moves.csv",
                "summary": f"{ExperimentLogger.TABLES_SUBDIR}/pair_results.csv",
            },
        })
        logger.save_resolved_config(config)
        logger.save_environment_json(config, filename="run_environment.json")
    return config, logger, partial(
        _logged_pair,
        logger,
        base_seed=config["seed"],
        default_opening_suite=config.get("opening_suite_path"),
    )


def open_notebook_run(experiment_id):
    if os.environ.get("COMMANDER_CHESS_RUN") != "1":
        raise RuntimeError("Chưa bật thực nghiệm. Đặt COMMANDER_CHESS_RUN=1 hoặc dùng run_benchmark.py --run.")
    return prepare_notebook_run(experiment_id, os.environ.get("COMMANDER_CHESS_RESUME_ID"))
