"""Repeat the DEC-028 decision-time comparison in separate backend processes."""

import argparse
from dataclasses import asdict
from enum import Enum
import hashlib
import json
import math
import os
from pathlib import Path
import random
import statistics
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]


def encode(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, set):
        return sorted(value)
    raise TypeError(type(value))


def measure(samples, depth=2, max_nodes=5000):
    from agents.alpha_beta_agent import AlphaBetaAgent
    from agents.minimax_agent import MinimaxAgent
    from agents.native_search import EVALUATOR_BACKEND, SEARCH_BACKEND
    from commander_game_engine.engine import apply_action
    from commander_game_engine.initial_setup import create_initial_state
    from commander_game_engine.move_generator import generate_legal_actions
    from commander_game_engine.native_backend import ENGINE_BACKEND

    positions = [create_initial_state()]
    state = positions[0]
    rng = random.Random(2026)
    trace = []
    for index in range(24):
        actions = generate_legal_actions(state)
        result = apply_action(state, rng.choice(actions))
        if not result.accepted:
            raise RuntimeError("An action from the legal list was rejected")
        trace.append((repr(actions), repr(result)))
        state = result.state
        if index == 11:
            positions.append(state)
    output = {
        "backend": ENGINE_BACKEND,
        "search_backend": SEARCH_BACKEND,
        "evaluator_backend": EVALUATOR_BACKEND,
        "trace_sha256": hashlib.sha256(repr(trace).encode()).hexdigest(),
        "config": {"depth": depth, "max_nodes": max_nodes, "candidate_k": 3},
        "position_seed": 2026,
        "agent_seed": 42,
        "agents": {},
    }
    for agent_type in (MinimaxAgent, AlphaBetaAgent):
        durations = []
        decisions = []
        for position in positions:
            actions = generate_legal_actions(position)
            for repeat in range(samples + 1):
                agent = agent_type(seed=42, config=output["config"].copy())
                start = time.perf_counter()
                action, metadata = agent._choose_action(position, actions)
                duration = (time.perf_counter() - start) * 1000
                signature = (
                    asdict(action), metadata["heuristic_score"], metadata["nodes_visited"],
                    metadata["budget_exceeded"], metadata.get("pruning_cutoffs"),
                )
                if repeat == 0:
                    decisions.append(signature)
                else:
                    if signature != decisions[-1]:
                        raise RuntimeError(f"Unstable decision for {agent_type.__name__}")
                    durations.append(duration)
        output["agents"][agent_type.__name__] = {
            "samples_ms": durations,
            "median_ms": statistics.median(durations),
            "p95_ms": statistics.quantiles(durations, n=100, method="inclusive")[94],
            "signature": decisions,
        }
    return output


def compare(samples, output_dir, depth, max_nodes, kind):
    measured = {}
    variants = ("python", "cpp")
    for backend in variants:
        expected = {
            "engine": (backend, "python", "python"),
            "search": ("cpp", backend, "python"),
            "evaluator": ("cpp", "cpp", backend),
        }[kind]
        env = dict(os.environ, COMMANDER_CHESS_ENGINE=expected[0],
                   COMMANDER_CHESS_SEARCH=expected[1], COMMANDER_CHESS_EVALUATOR=expected[2],
                   COMMANDER_CHESS_GEOMETRY="python",
                   PYTHONHASHSEED="2026", PYTHONPATH=str(ROOT / "packages"))
        process = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--worker", "--samples", str(samples),
             "--depth", str(depth), "--max-nodes", str(max_nodes)],
            cwd=ROOT, env=env, check=True, capture_output=True, encoding="utf-8",
        )
        measured[backend] = json.loads(process.stdout)
        actual = (measured[backend]["backend"], measured[backend]["search_backend"],
                  measured[backend]["evaluator_backend"])
        if actual != expected:
            raise RuntimeError(f"Expected engine/search {expected}, measured {actual}")
        (output_dir / f"{backend}.json").write_text(process.stdout, encoding="utf-8")
    python, cpp = measured["python"], measured["cpp"]
    if python["trace_sha256"] != cpp["trace_sha256"]:
        raise RuntimeError("Game trace differs across backends")
    for name, reference in python["agents"].items():
        actual = cpp["agents"][name]
        for observed, expected in zip(actual["signature"], reference["signature"]):
            same_decision = observed[0] == expected[0] and observed[2:] == expected[2:]
            if not same_decision or not math.isclose(observed[1], expected[1], rel_tol=1e-9, abs_tol=1e-10):
                raise RuntimeError(f"Decision differs across backends for {name}: {observed} != {expected}")
        print(f'{name}: {reference["median_ms"]:.2f} -> {actual["median_ms"]:.2f} ms '
              f'({reference["median_ms"] / actual["median_ms"]:.2f}x)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", default=3, type=int, help="Measured repetitions per position")
    parser.add_argument("--depth", default=2, type=int, help="Search depth for both backends")
    parser.add_argument("--max-nodes", default=5000, type=int, help="Node budget for both backends")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--compare-search", action="store_const", dest="kind", const="search",
                       help="Fix the C++ engine and Python evaluator and compare search backends")
    modes.add_argument("--compare-evaluator", action="store_const", dest="kind", const="evaluator",
                       help="Fix the C++ engine and search and compare CCHEF backends")
    parser.set_defaults(kind="engine")
    parser.add_argument("--output-dir", type=Path, help="Directory for the two raw JSON reports")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.samples < 1:
        parser.error("--samples must be positive")
    if options.depth < 1:
        parser.error("--depth must be positive")
    if options.max_nodes < 1:
        parser.error("--max-nodes must be positive")
    if options.worker:
        print(json.dumps(measure(options.samples, options.depth, options.max_nodes), default=encode))
    else:
        directory = options.output_dir
        if directory is None:
            directory = ROOT / "build" / f"benchmark-{options.kind}-backends"
        directory.mkdir(parents=True, exist_ok=True)
        compare(options.samples, directory, options.depth, options.max_nodes, options.kind)


if __name__ == "__main__":
    main()
