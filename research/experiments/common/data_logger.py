"""Lưu biên bản ván đấu, bảng CSV (`moves`, `games`, `pair_results`), cấu hình JSON và hỗ trợ Weights & Biases (wandb)."""

from __future__ import annotations

from collections import defaultdict
import csv
import json
import os
from pathlib import Path
import re
from typing import Any, Callable, Sequence
import warnings

from .config import prepare_run_directory
from .imports import HAS_WANDB, PROJECT_ROOT, RUNS_DIR, load_dotenv, pd, wandb
from .match_runner import MatchResult
from .reproducibility import capture_reproducibility_metadata


def sanitize_path_segment(name: str) -> str:
    """Chuẩn hóa tên agent/chế độ thành tên thư mục an toàn trên Windows/Linux."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name).strip()).strip("._-")
    return cleaned or "unknown"


def matchup_subdir_name(
    match: MatchResult,
    *,
    include_budget_mode: bool = False,
    canonical_pair: bool = True,
) -> str:
    """Sinh tên thư mục phân loại cặp đấu (`<agent_a>_vs_<agent_b>` hoặc `<mode>__<agent_a>_vs_<agent_b>`)."""
    if canonical_pair and getattr(match, "slot_a_side", None) == "blue":
        first, second = match.blue_agent, match.red_agent
    else:
        first, second = match.red_agent, match.blue_agent
    pair_seg = f"{sanitize_path_segment(first)}_vs_{sanitize_path_segment(second)}"
    if include_budget_mode:
        mode_seg = sanitize_path_segment(getattr(match, "budget_mode", "default") or "default")
        return f"{mode_seg}__{pair_seg}"
    return pair_seg


def match_outcome_bucket(match: MatchResult) -> str:
    """Phân loại kết quả ván cờ theo góc nhìn bên cầm Quân Đỏ đi trước."""
    if match.result_status == "completed":
        if match.winner == "red":
            return "do_thang"
        if match.winner == "blue":
            return "do_thua"
        if match.winner == "draw":
            return "hoa"
    if match.result_status == "truncated" or match.reason == "MAX_MOVES_EXCEEDED":
        return "cham_tran"
    return "timeout_hoac_loi"


def match_side_order_folder(match: MatchResult) -> str:
    """Tên thư mục gọn, rõ bên cầm Quân Đỏ đi trước và bên cầm Quân Xanh đi sau (an toàn Windows MAX_PATH)."""
    red_seg = sanitize_path_segment(match.red_agent)[:28]
    blue_seg = sanitize_path_segment(match.blue_agent)[:28]
    return f"Do_{red_seg}__Xanh_{blue_seg}"


def _fs_path(path: Path) -> Path:
    """Bọc tiền tố extended-length `\\\\?\\` trên Windows nếu đường dẫn gần chạm ngưỡng 260 ký tự."""
    resolved = path.resolve()
    raw = str(resolved)
    if os.name == "nt" and len(raw) >= 240 and not raw.startswith("\\\\?\\"):
        return Path("\\\\?\\" + raw)
    return path


class ExperimentLogger:
    """Quản lý lưu trữ kết quả thực nghiệm có phân cấp thư mục tường minh `01..05` tại `research/results/`."""

    METADATA_SUBDIR = "01_metadata"
    TABLES_SUBDIR = "02_tables"
    FIGURES_SUBDIR = "03_figures"
    TREES_SUBDIR = "04_tree_traces"
    RECORDS_SUBDIR = "05_records"
    STANDARD_OUTCOME_BUCKETS = ("do_thang", "do_thua", "hoa", "cham_tran")
    _METADATA_JSON_NAMES = frozenset({
        "resolved_config.json",
        "config.json",
        "environment.json",
        "run_environment.json",
        "run_manifest.json",
    })

    def __init__(
        self,
        run_dir: Path | str,
        *,
        allow_overwrite: bool = False,
        structured_layout: bool | None = None,
    ) -> None:
        self.run_dir = Path(run_dir)
        self.allow_overwrite = allow_overwrite
        if structured_layout is None:
            structured_layout = self.run_dir.parent.name != "checkpoints"
        self.structured_layout = bool(structured_layout)
        self.run_dir.mkdir(parents=True, exist_ok=True)

    @property
    def metadata_dir(self) -> Path:
        d = (self.run_dir / self.METADATA_SUBDIR) if self.structured_layout else self.run_dir
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def tables_dir(self) -> Path:
        d = (self.run_dir / self.TABLES_SUBDIR) if self.structured_layout else self.run_dir
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def figures_dir(self) -> Path:
        d = self.run_dir / (self.FIGURES_SUBDIR if self.structured_layout else "figures")
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def trees_dir(self) -> Path:
        d = self.run_dir / (self.TREES_SUBDIR if self.structured_layout else "tree_traces")
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def records_dir(self) -> Path:
        d = self.run_dir / (self.RECORDS_SUBDIR if self.structured_layout else "game_records")
        d.mkdir(parents=True, exist_ok=True)
        return d

    @classmethod
    def from_config(
        cls,
        config: dict[str, Any],
        *,
        run_tag: str | None = None,
    ) -> "ExperimentLogger":
        run_dir = prepare_run_directory(config, run_tag=run_tag, create=True)
        return cls(run_dir, allow_overwrite=bool(config.get("allow_overwrite", False)), structured_layout=True)

    def resolve_relative_filename(self, filename: str) -> str:
        norm = str(filename).replace("\\", "/").lstrip("/")
        if not self.structured_layout:
            return norm
        first_seg = norm.split("/", 1)[0]
        if first_seg in {
            self.METADATA_SUBDIR,
            self.TABLES_SUBDIR,
            self.FIGURES_SUBDIR,
            self.TREES_SUBDIR,
            self.RECORDS_SUBDIR,
            "checkpoints",
        }:
            return norm
        if norm.startswith("pair_manifests/"):
            return f"{self.METADATA_SUBDIR}/{norm}"
        if norm.startswith("figures/"):
            return f"{self.FIGURES_SUBDIR}/{norm[len('figures/'):]}"
        if norm.startswith("tree_traces/"):
            return f"{self.TREES_SUBDIR}/{norm[len('tree_traces/'):]}"
        if norm.startswith("game_records/"):
            return f"{self.RECORDS_SUBDIR}/{norm[len('game_records/'):]}"
        if "/" not in norm:
            if norm in self._METADATA_JSON_NAMES:
                return f"{self.METADATA_SUBDIR}/{norm}"
            if norm.endswith((".csv", ".json", ".jsonl")):
                return f"{self.TABLES_SUBDIR}/{norm}"
        return norm

    def resolve_path(self, filename: str) -> Path:
        return self.run_dir / self.resolve_relative_filename(filename)

    def _check_target(self, filename: str) -> Path:
        routed = self.resolve_relative_filename(filename)
        target = _fs_path(self.run_dir / routed)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and not self.allow_overwrite:
            raise FileExistsError(f"Không ghi đè file kết quả đã tồn tại (`allow_overwrite=false`): {target}")
        return target

    def save_json(self, filename: str, payload: Any) -> Path:
        target = self._check_target(filename)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return target

    def save_jsonl(self, filename: str, records: Sequence[dict[str, Any]]) -> Path:
        target = self._check_target(filename)
        with target.open("w", encoding="utf-8") as fp:
            for item in records:
                fp.write(json.dumps(item, ensure_ascii=False) + "\n")
        return target

    def save_csv(self, filename: str, rows: Sequence[dict[str, Any]] | pd.DataFrame) -> Path:
        target = self._check_target(filename)
        if isinstance(rows, pd.DataFrame):
            rows.to_csv(target, index=False, encoding="utf-8")
            return target
        rows_list = list(rows)
        if not rows_list:
            target.write_text("", encoding="utf-8")
            return target
        fieldnames = list(rows_list[0].keys())
        with target.open("w", newline="", encoding="utf-8") as fp:
            writer = csv.DictWriter(fp, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows_list)
        return target

    def save_resolved_config(self, config: dict[str, Any], filename: str = "resolved_config.json") -> Path:
        return self.save_json(filename, config)

    def save_config_json(self, config: dict[str, Any], filename: str = "config.json") -> Path:
        return self.save_json(filename, config)

    def save_environment_json(
        self,
        config: dict[str, Any] | None = None,
        filename: str = "environment.json",
        *,
        extra: dict[str, Any] | None = None,
    ) -> Path:
        payload = capture_reproducibility_metadata(config, extra=extra)
        return self.save_json(filename, payload)

    def save_match_summaries(self, matches: Sequence[MatchResult], filename: str = "matches.csv") -> Path:
        rows = [m.to_summary_dict() for m in matches]
        return self.save_csv(filename, rows)

    def save_game_records(
        self,
        matches: Sequence[MatchResult],
        *,
        run_id: str = "",
        subdir: str = "05_records",
        pair_subdir: str | None = None,
        group_by_matchup: bool = True,
        include_budget_mode: bool = True,
        subdir_fn: Callable[[MatchResult], str] | None = None,
        start_index: int = 1,
        stratify_side_and_outcome: bool = True,
    ) -> list[Path]:
        """Lưu biên bản từng ván vào `05_game_records/<cặp_đấu>/<phe_cầm_Đỏ_đi_trước>/{do_thang,do_thua,hoa,cham_tran}/`.

        Bên trong mỗi thư mục phe cầm Đỏ đi trước, luôn khởi tạo sẵn đủ 4 thư mục kết quả
        (`do_thang`, `do_thua`, `hoa`, `cham_tran`) để người đọc tra cứu trực quan ngay lập tức.
        """
        raw_base = subdir.replace("\\", "/").strip("/") or self.RECORDS_SUBDIR
        if self.structured_layout:
            if raw_base == "game_records":
                base_subdir = self.RECORDS_SUBDIR
            elif raw_base.startswith("game_records/"):
                base_subdir = f"{self.RECORDS_SUBDIR}/{raw_base[len('game_records/'):]}"
            else:
                base_subdir = raw_base
        else:
            base_subdir = raw_base

        fixed_extra = ""
        if pair_subdir is not None:
            fixed_parts = [sanitize_path_segment(p) for p in pair_subdir.replace("\\", "/").split("/") if p and p not in (".", "..")]
            fixed_extra = "/".join(fixed_parts)

        has_custom_subpath = "/" in base_subdir
        folder_counters: dict[str, int] = defaultdict(lambda: int(start_index) - 1)
        initialized_side_dirs: set[str] = set()
        saved_paths: list[Path] = []

        for m in matches:
            if subdir_fn is not None:
                raw_extra = str(subdir_fn(m)).replace("\\", "/")
                extra_parts = [sanitize_path_segment(p) for p in raw_extra.split("/") if p and p not in (".", "..")]
                extra = "/".join(extra_parts)
            elif fixed_extra:
                extra = fixed_extra
            elif group_by_matchup and not has_custom_subpath:
                extra = matchup_subdir_name(m, include_budget_mode=include_budget_mode)
            else:
                extra = ""

            pair_root = f"{base_subdir}/{extra}" if extra else base_subdir
            if stratify_side_and_outcome:
                side_dir = f"{pair_root}/{match_side_order_folder(m)}"
                if side_dir not in initialized_side_dirs:
                    initialized_side_dirs.add(side_dir)
                    for bucket_name in self.STANDARD_OUTCOME_BUCKETS:
                        _fs_path(self.run_dir / side_dir / bucket_name).mkdir(parents=True, exist_ok=True)
                outcome_bucket = match_outcome_bucket(m)
                folder = f"{side_dir}/{outcome_bucket}"
            else:
                outcome_bucket = match_outcome_bucket(m)
                folder = pair_root

            folder_counters[folder] += 1
            idx = folder_counters[folder]
            open_id = getattr(m, "opening_id", None)
            if open_id:
                short_op = sanitize_path_segment(str(open_id).replace("dec029_open_", "op"))
                open_tag = f"_{short_op}"
            else:
                open_tag = ""
            seed_tag = f"_s{m.seed}" if m.seed is not None else ""
            rel_path = f"{folder}/g{idx:04d}{open_tag}{seed_tag}.json"
            m.game_record_path = self.resolve_relative_filename(rel_path)

            record = {
                "run_id": run_id or m.run_id or "",
                "game_id": m.match_id,
                "seed": m.seed,
                "opening_id": open_id or "standard_start",
                "opening_family": getattr(m, "opening_family", None) or "standard",
                "opening_prefix_turns": int(getattr(m, "opening_prefix_turns", 0) or 0),
                "budget_mode": m.budget_mode,
                "red_first_agent": m.red_agent,
                "blue_second_agent": m.blue_agent,
                "agent_red": m.red_agent,
                "agent_blue": m.blue_agent,
                "red_config_id": m.red_config_id,
                "blue_config_id": m.blue_config_id,
                "outcome_bucket": outcome_bucket,
                "winner": m.winner,
                "result_status": m.result_status,
                "termination_reason": m.reason,
                "turn_count": m.turn_count,
                "total_decisions": m.total_decisions or m.action_count,
                "total_atomic_actions": m.total_atomic_actions,
                "duration_sec": round(float(m.duration_sec or (m.duration_ms / 1000.0)), 6),
                "red_game_points": m.red_game_points,
                "blue_game_points": m.blue_game_points,
                "final_scores": m.final_scores,
                "error": m.error,
                "error_side": m.error_side,
                "moves": [mv.to_dict() for mv in m.moves],
            }
            saved_paths.append(self.save_json(rel_path, record))
        return saved_paths

    def save_games_csv(
        self,
        matches: Sequence[MatchResult],
        *,
        run_id: str = "",
        filename: str = "games.csv",
    ) -> Path:
        """Xuất `games.csv` theo đúng schema chuẩn (phân biệt `result_status` & đường dẫn replay)."""
        rows: list[dict[str, Any]] = []
        for m in matches:
            rows.append(
                {
                    "run_id": run_id or m.run_id or "",
                    "game_id": m.match_id,
                    "seed": m.seed,
                    "opening_id": getattr(m, "opening_id", None) or "standard_start",
                    "opening_family": getattr(m, "opening_family", None) or "standard",
                    "budget_mode": m.budget_mode,
                    "agent_red": m.red_agent,
                    "agent_blue": m.blue_agent,
                    "red_config_id": m.red_config_id or "",
                    "blue_config_id": m.blue_config_id or "",
                    "winner": m.winner if m.winner is not None else "",
                    "result_status": m.result_status,
                    "termination_reason": m.reason,
                    "total_decisions": m.total_decisions or m.action_count,
                    "total_atomic_actions": m.total_atomic_actions,
                    "duration_sec": round(float(m.duration_sec or (m.duration_ms / 1000.0)), 6),
                    "red_game_points": "" if m.red_game_points is None else m.red_game_points,
                    "blue_game_points": "" if m.blue_game_points is None else m.blue_game_points,
                    "game_record_path": m.game_record_path or "",
                    "error": m.error or "",
                }
            )
        return self.save_csv(filename, rows)

    def save_moves_csv(
        self,
        matches: Sequence[MatchResult],
        *,
        run_id: str = "",
        filename: str = "moves.csv",
    ) -> Path:
        """Xuất `moves.csv` theo đúng schema; để trống `nodes_visited`/`simulations` khi không áp dụng."""
        columns = [
            "run_id",
            "game_id",
            "decision_index",
            "turn_number",
            "side",
            "agent_name",
            "agent_config_id",
            "state_hash",
            "legal_action_count",
            "action_type",
            "selected_action",
            "decision_time_ms",
            "rule_triggered",
            "heuristic_score",
            "heuristic_components",
            "nodes_visited",
            "simulations",
            "valid_action",
            "over_budget",
            "error",
            "completed_depth",
            "cchef_calls",
            "search_transitions",
            "tt_hits",
            "quiescence_nodes",
            "search_researches",
            "see_calls",
            "search_budget_exceeded",
        ]
        target = self._check_target(filename)
        with target.open("w", newline="", encoding="utf-8") as fp:
            writer = csv.DictWriter(fp, fieldnames=columns)
            writer.writeheader()
            for m in matches:
                resolved_run_id = run_id or m.run_id or ""
                for mv in m.moves:
                    default_agent = m.red_agent if mv.player == "red" else m.blue_agent
                    default_cfg = (m.red_config_id if mv.player == "red" else m.blue_config_id) or ""
                    h_comps = mv.heuristic_components
                    h_comps_str = json.dumps(h_comps, ensure_ascii=False) if isinstance(h_comps, dict) else ""
                    writer.writerow(
                        {
                            "run_id": resolved_run_id,
                            "game_id": m.match_id,
                            "decision_index": mv.step_index,
                            "turn_number": mv.turn_number,
                            "side": mv.player,
                            "agent_name": mv.agent_name or default_agent,
                            "agent_config_id": mv.agent_config_id or default_cfg,
                            "state_hash": mv.state_hash,
                            "legal_action_count": mv.legal_action_count,
                            "action_type": mv.action_type,
                            "selected_action": mv.selected_action,
                            "decision_time_ms": round(float(mv.decision_time_ms), 4),
                            "rule_triggered": mv.rule_triggered or "",
                            "heuristic_score": "" if mv.heuristic_score is None else round(float(mv.heuristic_score), 4),
                            "heuristic_components": h_comps_str,
                            "nodes_visited": "" if mv.nodes_visited is None else mv.nodes_visited,
                            "simulations": "" if mv.simulations is None else mv.simulations,
                            "valid_action": mv.valid_action,
                            "over_budget": mv.over_budget,
                            "error": mv.error or "",
                            "completed_depth": mv.metadata.get("completed_depth"),
                            "cchef_calls": mv.metadata.get("cchef_calls"),
                            "search_transitions": mv.metadata.get("search_transitions"),
                            "tt_hits": mv.metadata.get("tt_hits"),
                            "quiescence_nodes": mv.metadata.get("quiescence_nodes"),
                            "search_researches": mv.metadata.get("search_researches"),
                            "see_calls": mv.metadata.get("see_calls"),
                            "search_budget_exceeded": mv.metadata.get("budget_exceeded"),
                        }
                    )
        return target

    def save_pair_results_csv(
        self,
        pair_df: pd.DataFrame,
        filename: str = "pair_results.csv",
    ) -> Path:
        return self.save_csv(filename, pair_df)

    def merge_csvs(
        self,
        filename: str,
        input_paths: Sequence[Path | str],
    ) -> Path:
        """Gộp nhiều file CSV cùng schema theo kiểu streaming (O(1) RAM) vào `filename`."""
        target = self._check_target(filename)
        return merge_csv_files(input_paths, target)

    def save_match_transcripts(self, matches: Sequence[MatchResult], filename: str = "transcripts.jsonl") -> Path:
        records = []
        for m in matches:
            records.append(
                {
                    **m.to_summary_dict(),
                    "moves": [mv.to_dict() for mv in m.moves],
                }
            )
        return self.save_jsonl(filename, records)


def merge_csv_files(
    input_paths: Sequence[Path | str],
    output_path: Path | str,
) -> Path:
    """Gộp nhiều file CSV cùng header theo kiểu streaming, không nạp cả bảng vào RAM."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    expected_header: str | None = None
    wrote_header = False

    with out.open("w", encoding="utf-8", newline="") as dst:
        for p in input_paths:
            src_path = Path(p)
            if not src_path.exists() or src_path.stat().st_size == 0:
                continue
            with src_path.open("r", encoding="utf-8", newline="") as src:
                header_raw = src.readline()
                if not header_raw:
                    continue
                header_norm = header_raw.rstrip("\r\n")
                if not header_norm:
                    continue
                if expected_header is None:
                    expected_header = header_norm
                elif header_norm != expected_header:
                    raise ValueError(
                        f"Header CSV không khớp khi gộp `{src_path}`: "
                        f"kỳ vọng {expected_header!r}, nhận được {header_norm!r}."
                    )
                if not wrote_header:
                    dst.write(header_raw if header_raw.endswith("\n") else f"{header_norm}\n")
                    wrote_header = True
                last_chunk_ended_nl = True
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)
                    last_chunk_ended_nl = chunk.endswith("\n")
                if not last_chunk_ended_nl:
                    dst.write("\n")
    return out


def init_wandb_run(
    config: dict[str, Any] | None = None,
    *,
    project: str | None = None,
    name: str | None = None,
    group: str | None = None,
    job_type: str = "experiment",
    tags: list[str] | None = None,
    mode: str | None = None,
    enabled: bool = True,
    wandb_dir: Path | str | None = None,
) -> Any | None:
    """Khởi tạo phiên theo dõi `wandb` an toàn từ cấu hình thực nghiệm (mặc định lưu log tại `research/runs/`)."""
    if not enabled or mode == "disabled":
        return None

    cfg = config or {}
    project_name = project if project is not None else cfg.get("wandb_project")
    if not isinstance(project_name, str) or not project_name.strip():
        raise ValueError("Thiếu cấu hình wandb_project khi bật tracking.")

    load_dotenv(PROJECT_ROOT / ".env")
    if not HAS_WANDB or wandb is None:
        warnings.warn(
            "Thư viện `wandb` chưa được cài trong `.venv`. "
            "Hãy thêm `wandb` vào `research/requirements.txt` và cài bằng `pip install wandb`.",
            RuntimeWarning,
            stacklevel=2,
        )
        return None

    resolved_dir = Path(wandb_dir or cfg.get("resolved_wandb_dir") or RUNS_DIR)
    resolved_dir.mkdir(parents=True, exist_ok=True)

    init_kwargs: dict[str, Any] = {
        "project": project_name.strip(),
        "name": name or cfg.get("experiment_id"),
        "group": group or cfg.get("wandb_group") or cfg.get("agent_a"),
        "job_type": job_type,
        "config": cfg,
        "dir": str(resolved_dir),
    }
    if tags:
        init_kwargs["tags"] = tags
    if mode:
        init_kwargs["mode"] = mode

    return wandb.init(**init_kwargs)


def _ensure_wandb_media_tmp() -> None:
    """Đảm bảo thư mục `MEDIA_TMP` của `wandb` tồn tại nếu Windows/Temp bị dọn trong phiên chạy dài."""
    try:
        from wandb.sdk.data_types import _private as _wb_private

        media_tmp = getattr(_wb_private, "MEDIA_TMP", None)
        tmp_name = getattr(media_tmp, "name", None)
        if tmp_name:
            Path(tmp_name).mkdir(parents=True, exist_ok=True)
    except Exception:
        pass


def log_wandb_metrics(run: Any | None, metrics: dict[str, Any], *, step: int | None = None) -> None:
    """Ghi metric lên `wandb` nếu phiên run đang hoạt động."""
    if run is None:
        return
    try:
        if step is None:
            run.log(metrics)
        else:
            run.log(metrics, step=step)
    except Exception as exc:
        warnings.warn(f"Lỗi tạm thời khi log metric W&B (bỏ qua để không gián đoạn thực nghiệm): {exc}", RuntimeWarning, stacklevel=2)


def log_wandb_table(run: Any | None, key: str, df: pd.DataFrame) -> None:
    """Đẩy bảng DataFrame kết quả lên `wandb.Table` nếu phiên run đang hoạt động."""
    if run is None or wandb is None:
        return
    _ensure_wandb_media_tmp()
    try:
        run.log({key: wandb.Table(dataframe=df)})
    except FileNotFoundError:
        _ensure_wandb_media_tmp()
        try:
            run.log({key: wandb.Table(dataframe=df)})
        except Exception as exc:
            warnings.warn(f"Không thể ghi `wandb.Table` ({key}) do lỗi thư mục tạm: {exc}", RuntimeWarning, stacklevel=2)
    except Exception as exc:
        warnings.warn(f"Lỗi tạm thời khi log `wandb.Table` ({key}): {exc}", RuntimeWarning, stacklevel=2)


def finish_wandb_run(run: Any | None) -> None:
    """Đóng phiên `wandb` sạch sẽ."""
    if run is not None:
        try:
            run.finish()
        except Exception as exc:
            warnings.warn(f"Lỗi khi đóng phiên `wandb`: {exc}", RuntimeWarning, stacklevel=2)


__all__ = [
    "ExperimentLogger",
    "finish_wandb_run",
    "init_wandb_run",
    "log_wandb_metrics",
    "log_wandb_table",
    "match_outcome_bucket",
    "match_side_order_folder",
    "matchup_subdir_name",
    "merge_csv_files",
    "sanitize_path_segment",
]
