"""Initial role-based PSTs for the DEC-029 ablation."""

from copy import deepcopy
import json
from pathlib import Path

from agents.evaluation.pst import resolve_pst
from commander_game_engine.game_state import PieceType as T


def initial_pst_tables():
    def entries(piece, endgame):
        values = []
        for y in range(12):
            for x in range(11):
                ford = y in (5, 6) and x in (5, 7)
                near_ford = max(0, 3 - min(abs(y - row) + abs(x - col)
                                          for row in (5, 6) for col in (5, 7)))
                if piece == T.NAVY:
                    value = (2.0 if x == 2 else 0.0) + (1.5 if y in (5, 6) else 0.0)
                    value *= 0.75 if endgame else 1.0
                    eligible = not ford and (x <= 2 or y in (5, 6))
                elif piece == T.AIRCRAFT:
                    value = max(0, 3 - abs(y - 6)) * (0.65 if endgame else 0.45)
                    eligible = True
                else:
                    eligible = x >= 2
                    if piece in (T.INFANTRY, T.MILITIA, T.TANK):
                        value = near_ford * (0.50 if endgame else 0.80) + max(0, y - 3) * (0.45 if endgame else 0.25)
                    elif piece == T.ENGINEER:
                        value = near_ford * 0.50 + (1.5 if y == 5 and not endgame else 0.0)
                    elif piece in (T.ANTI_AIRCRAFT, T.MISSILE):
                        value = near_ford * (0.45 if endgame else 0.70)
                    else:  # Artillery
                        value = max(0, 3 - abs(y - (6 if endgame else 4))) * 0.65
                values.append(round(value, 4) if eligible else 0.0)
        return values

    types = [kind for kind in T if kind not in (T.COMMANDER, T.HEADQUARTERS)]
    return {
        "midgame": {kind.value: entries(kind, False) for kind in types},
        "endgame": {kind.value: entries(kind, True) for kind in types},
    }


def make_pst_candidates(reference, tables_path=None, *, rules_version):
    if tables_path:
        source = json.loads(Path(tables_path).read_text(encoding="utf-8"))
        if source["rules_version"] != rules_version:
            raise ValueError("Bảng PST phải cùng phiên bản luật với EXP-09.")
        tables = {phase: source[phase] for phase in ("midgame", "endgame")}
    else:
        tables = initial_pst_tables()
    candidates = {}
    for name, mode in (("M_PST", "only"), ("H6_PST", "replace_static")):
        for phase_count in (1, 2):
            candidate_id = f"{name}_{phase_count}phase"
            config = deepcopy(reference)
            pst = {"mode": mode, "midgame": tables["midgame"]}
            if phase_count == 2:
                pst["endgame"] = tables["endgame"]
            resolve_pst(pst)
            config.update(pst=pst, agent_config_id=candidate_id, weight_config_id=candidate_id)
            if mode == "only":
                config.update(
                    variant="H2", enabled_features=["M", "P"],
                    weights={key: value if key in ("M", "P") else 0.0
                             for key, value in config["weights"].items()},
                    enable_co_synergy=False, enable_compound_lookahead=False,
                )
            candidates[candidate_id] = config
    return candidates
