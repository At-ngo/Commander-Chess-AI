"""Kiểm tra cấu hình, chạy smoke hoặc thực thi notebook benchmark."""

import argparse
import json
import os
from pathlib import Path
import sys
import time

from common.config import list_experiments, load_experiment_config
from common.imports import EXPERIMENTS_DIR, PROJECT_ROOT
from common.metrics import summarize_pair_results
from common.notebook_run import prepare_notebook_run


HTML_REPORTS_DIR = PROJECT_ROOT / "research" / "results" / "html_reports"


def _export_executed_notebook_and_html(
    notebook,
    *,
    experiment_id: str,
    run_dir: Path | None,
    html_dir: Path = HTML_REPORTS_DIR,
) -> tuple[Path | None, Path, Path]:
    """Lưu bản sao notebook đã chạy có full output và xuất báo cáo .html vào thư mục riêng."""
    import nbformat
    from nbconvert import HTMLExporter

    executed_nb_path: Path | None = None
    run_tag = "executed"
    if run_dir is not None and run_dir.is_dir():
        run_tag = run_dir.name
        exec_dir = run_dir / "06_executed_notebook"
        exec_dir.mkdir(parents=True, exist_ok=True)
        executed_nb_path = exec_dir / f"executed_{experiment_id}.ipynb"
        nbformat.write(notebook, str(executed_nb_path))

    exporter = HTMLExporter()
    exporter.exclude_input_prompt = False
    html_body, _ = exporter.from_notebook_node(notebook)

    html_dir.mkdir(parents=True, exist_ok=True)
    versioned_html = html_dir / f"{experiment_id}__{run_tag}.html"
    latest_html = html_dir / f"{experiment_id}__latest.html"
    versioned_html.write_text(html_body, encoding="utf-8")
    latest_html.write_text(html_body, encoding="utf-8")
    return executed_nb_path, versioned_html, latest_html


def _execute_with_progress(notebook, *, cwd: str, label: str) -> None:
    """Chạy notebook và in tiến trình từng cell (số thứ tự, tiêu đề, thời gian) ra terminal."""
    from nbclient import NotebookClient

    code_cells = [i for i, c in enumerate(notebook.cells) if c.cell_type == "code"]
    total = len(code_cells)
    state = {"done": 0, "t_cell": 0.0}
    t0 = time.perf_counter()

    def _title(cell) -> str:
        for line in cell.source.splitlines():
            line = line.strip()
            if line:
                return line[:90]
        return "(cell rong)"

    def on_start(cell, cell_index, **_):
        if cell.cell_type != "code":
            return
        state["t_cell"] = time.perf_counter()
        print(
            f"[{label}] Cell {state['done'] + 1}/{total} dang chay | tong {time.perf_counter() - t0:7.1f}s | {_title(cell)}",
            flush=True,
        )

    def on_done(cell, cell_index, execute_reply, **_):
        if cell.cell_type != "code":
            return
        state["done"] += 1
        took = time.perf_counter() - state["t_cell"]
        print(f"[{label}]   -> xong cell {state['done']}/{total} sau {took:.1f}s", flush=True)
        for out in cell.get("outputs", []):
            if out.get("output_type") == "stream" and out.get("name") == "stdout":
                text = "".join(out.get("text", "")).strip().splitlines()
                for line in text[-8:]:
                    print(f"[{label}]      | {line[:200]}", flush=True)

    client = NotebookClient(notebook, timeout=None, kernel_name="python3")
    client.on_cell_start = on_start
    client.on_cell_executed = on_done
    client.execute(cwd=cwd)
    print(f"[{label}] HOAN TAT {total} cell trong {time.perf_counter() - t0:.1f}s", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment_id", nargs="?", choices=list_experiments())
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--smoke", action="store_true")
    action.add_argument("--run", action="store_true")
    action.add_argument(
        "--export-setup-html",
        action="store_true",
        help="Chạy và xuất báo cáo HTML cho 6 notebook kiểm định nền EXP-01..06 vào research/results/html_reports/.",
    )
    parser.add_argument("--resume", metavar="RUN_ID")
    args = parser.parse_args()
    if args.resume and not args.run:
        parser.error("--resume cần --run")

    if args.export_setup_html:
        import nbformat
        from nbclient import NotebookClient

        venv_bin = str(Path(sys.executable).resolve().parent)
        os.environ["PATH"] = venv_bin + os.pathsep + os.environ.get("PATH", "")
        HTML_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        for idx in range(1, 7):
            nb_path = next(EXPERIMENTS_DIR.glob(f"{idx:02d}_*.ipynb"))
            nb = nbformat.read(nb_path, as_version=4)
            _execute_with_progress(nb, cwd=str(PROJECT_ROOT), label=nb_path.stem)
            _, _, latest_html = _export_executed_notebook_and_html(
                nb, experiment_id=nb_path.stem, run_dir=None, html_dir=HTML_REPORTS_DIR
            )
            print(f"HTML exported: {latest_html}")
        return

    if not args.experiment_id:
        parser.error("Cần truyền experiment_id (hoặc dùng --export-setup-html).")

    config = load_experiment_config(args.experiment_id)
    if args.check:
        print(json.dumps(config, indent=2, ensure_ascii=True))
        return
    if config.get("status") != "active":
        parser.error("Thực nghiệm chưa mở để chạy.")
    if args.resume and not config.get("resume_supported"):
        parser.error("Thực nghiệm chưa hỗ trợ resume.")
    if args.smoke:
        config, logger, run_pair = prepare_notebook_run(
            args.experiment_id, overrides={"games_per_pair": 2, "run_kind": "smoke"},
        )
        if config.get("cchef_stage") == "tuning":
            from common.texel import fit_h6_corpus

            report = fit_h6_corpus(
                PROJECT_ROOT / Path(config["texel_corpus_manifest"]), config["reference_evaluator"],
                rules_version=config["rules_version"],
            )
            logger.save_json("H6_texel_fit.json", report)
            print(logger.run_dir)
            return
        a, b = config["agent_a"], config["agent_b"]
        run_id = logger.run_dir.name
        matches = run_pair(
            a, b, games_per_pair=config["games_per_pair"], side_balance=config["side_balance"],
            seeds=config["seeds"], max_turns=config["max_turns"], agent_configs=config["agent_configs"],
            config_a=config["selected_evaluator"]["evaluator"] if config.get("cchef_stage") == "test" else None,
            draw_on_max_turns=config["draw_on_max_turns"], run_id=run_id, show_progress=False,
        )
        logger.save_games_csv(matches)
        logger.save_moves_csv(matches)
        logger.save_pair_results_csv(summarize_pair_results(
            matches, run_id=run_id, agent_a=a, agent_b=b, budget_mode="default", seed=config["seed"],
        ))
        print(logger.run_dir)
        return

    try:
        import nbformat
        from nbclient import NotebookClient
        import nbconvert  # noqa: F401
    except ImportError:
        parser.error("Cài phụ thuộc với python -m pip install -r research/requirements.txt.")

    output_root = Path(config["resolved_output_dir"])
    existing_runs = {p.name for p in output_root.iterdir() if p.is_dir()} if output_root.is_dir() else set()

    os.environ["COMMANDER_CHESS_RUN"] = "1"
    os.environ["COMMANDER_CHESS_RESUME_ID"] = args.resume or ""
    venv_bin = str(Path(sys.executable).resolve().parent)
    os.environ["PATH"] = venv_bin + os.pathsep + os.environ.get("PATH", "")
    notebook = nbformat.read(EXPERIMENTS_DIR / f"{args.experiment_id}.ipynb", as_version=4)
    _execute_with_progress(notebook, cwd=str(EXPERIMENTS_DIR), label=args.experiment_id)

    active_run_dir: Path | None = None
    if args.resume:
        candidate = output_root / args.resume
        if candidate.is_dir():
            active_run_dir = candidate
    elif output_root.is_dir():
        new_runs = [p for p in output_root.iterdir() if p.is_dir() and p.name not in existing_runs]
        if new_runs:
            active_run_dir = max(new_runs, key=lambda p: p.stat().st_mtime)

    exec_nb_path, versioned_html, latest_html = _export_executed_notebook_and_html(
        notebook,
        experiment_id=args.experiment_id,
        run_dir=active_run_dir,
        html_dir=HTML_REPORTS_DIR,
    )
    print(f"Results dir  : {active_run_dir or output_root}")
    if exec_nb_path is not None:
        print(f"Executed nb  : {exec_nb_path}")
    print(f"HTML report  : {versioned_html}")
    print(f"HTML latest  : {latest_html}")


if __name__ == "__main__":
    main()
