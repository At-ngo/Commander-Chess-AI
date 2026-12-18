"""Kiểm thử đối chiếu đồng bộ luật phòng không DEC-029 giữa:
1. Engine Python (`commander_game_engine.rules` / `engine`)
2. Engine C++ (`commander_game_engine_native` qua `native_backend`)
3. CCHEF Python (`agents.evaluation.context.EvalContext` & `CCHEFEvaluator`)
4. CCHEF C++ (`native.evaluate_cchef` cho toàn bộ biến thể H1–H7)

Trọng tâm: Công binh chở Cao xạ / Tên lửa (thường & Anh hùng), dịch chuyển tâm phòng không,
tương tác với Không quân (thường & Anh hùng), thoát vùng sau 1 lượt và tấn công trực diện.
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages"))

from agents import native_search
from agents.evaluation import CCHEFEvaluator
from agents.evaluation.context import EvalContext
from agents.evaluation.weights import FEATURE_NAMES
from commander_game_engine import engine as py_engine
from commander_game_engine import move_generator as py_movegen
from commander_game_engine import native_backend
from commander_game_engine import rules
from commander_game_engine.actions import ActionType, AtomicAction
from commander_game_engine.game_state import GameState, Piece, PieceType as T, Player


@pytest.fixture
def cpp_native(monkeypatch):
    native = pytest.importorskip("commander_game_engine_native")
    monkeypatch.setattr(native_backend, "_native", native, raising=False)
    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")
    return native


def _grid_positions(grid: list[bool]) -> frozenset[ tuple[int, int] ]:
    return frozenset((idx // 11, idx % 11) for idx, flag in enumerate(grid) if flag)


def _make_engineer_aa_state(
    weapon: T,
    *,
    weapon_heroic: bool = False,
    engineer_pos: tuple[int, int] = (5, 5),
    enemy_plane_pos: tuple[int, int] | None = (5, 6),
    enemy_plane_heroic: bool = False,
) -> GameState:
    pieces = {
        "red_cmd": Piece("red_cmd", T.COMMANDER, Player.RED, (0, 10)),
        "blue_cmd": Piece("blue_cmd", T.COMMANDER, Player.BLUE, (10, 6)),
        "red_eng": Piece("red_eng", T.ENGINEER, Player.RED, engineer_pos, cargo=["red_aa"]),
        "red_aa": Piece("red_aa", weapon, Player.RED, None, carried_by="red_eng", is_heroic=weapon_heroic),
        "red_ally": Piece("red_ally", T.INFANTRY, Player.RED, (5, 6) if enemy_plane_pos != (5, 6) else (4, 5)),
        "blue_inf": Piece("blue_inf", T.INFANTRY, Player.BLUE, (9, 8)),
    }
    if enemy_plane_pos is not None:
        pieces["blue_air"] = Piece(
            "blue_air",
            T.AIRCRAFT,
            Player.BLUE,
            enemy_plane_pos,
            is_heroic=enemy_plane_heroic,
        )
    return GameState(pieces=pieces)


@pytest.mark.parametrize(
    "weapon,heroic,center",
    [
        (T.ANTI_AIRCRAFT, False, (5, 5)),
        (T.ANTI_AIRCRAFT, True, (5, 5)),
        (T.MISSILE, False, (6, 4)),
        (T.MISSILE, True, (6, 5)),
        (T.ARTILLERY, False, (5, 4)),
        (T.ARTILLERY, True, (5, 4)),
    ],
)
def test_dec029_air_defense_grids_match_across_python_cpp_and_cchef(
    cpp_native, monkeypatch, weapon, heroic, center
):
    state = _make_engineer_aa_state(weapon, weapon_heroic=heroic, engineer_pos=center, enemy_plane_pos=None)

    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "python")
    py_defended = rules.defended_positions(state, Player.RED)
    py_danger = rules.aa_danger_positions(state, Player.RED)
    ctx = EvalContext.from_state(state, compute_aa=True)

    monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")
    cpp_defended = native_backend.defense_positions(state, Player.RED, None, False)
    cpp_danger = native_backend.defense_positions(state, Player.RED, None, True)
    cchef_defended = ctx.defended_by[Player.RED]
    cchef_danger = ctx.aa_danger_by[Player.RED]
    cchef_danger_from_grid = _grid_positions(ctx.aa_danger_grid[Player.RED])

    assert py_defended == cpp_defended == cchef_defended
    assert py_danger == cpp_danger == cchef_danger == cchef_danger_from_grid

    if weapon == T.ARTILLERY:
        assert len(py_defended) == 0 and len(py_danger) == 0
    else:
        assert center not in py_defended
        assert center in py_danger
        assert len(py_defended) > 0


@pytest.mark.parametrize("weapon", [T.ANTI_AIRCRAFT, T.MISSILE])
@pytest.mark.parametrize("weapon_heroic", [False, True])
@pytest.mark.parametrize("plane_heroic", [False, True])
def test_dec029_cchef_python_and_cpp_match_all_variants_with_carried_aa(
    cpp_native, weapon, weapon_heroic, plane_heroic
):
    if not hasattr(cpp_native, "evaluate_cchef"):
        pytest.skip("Cần wheel native có hỗ trợ evaluate_cchef.")

    # Đặt máy bay địch ngay sát Công binh (5, 6) — nằm trong vùng phòng không của cả Cao xạ lẫn Tên lửa,
    # đồng thời Công binh đứng ở ngầm (5, 5) và che cho Bộ binh đồng minh ở (4, 5).
    state = _make_engineer_aa_state(
        weapon,
        weapon_heroic=weapon_heroic,
        engineer_pos=(5, 5),
        enemy_plane_pos=(5, 6),
        enemy_plane_heroic=plane_heroic,
    )

    # Đối chiếu điểm CCHEF khi có quân phòng không trên lưng Công binh vs khi bỏ quân phòng không đi
    state_without_aa = _make_engineer_aa_state(
        T.ARTILLERY,
        weapon_heroic=False,
        engineer_pos=(5, 5),
        enemy_plane_pos=(5, 6),
        enemy_plane_heroic=plane_heroic,
    )
    ctx_with_aa = EvalContext.from_state(state)
    ctx_no_aa = EvalContext.from_state(state_without_aa)
    assert ((5, 6) in ctx_with_aa.defended_by[Player.RED]) is True
    assert ((5, 6) in ctx_no_aa.defended_by[Player.RED]) is False

    for variant in (f"H{i}" for i in range(1, 8)):
        evaluator = CCHEFEvaluator({"variant": variant})
        cfg = native_search.cchef_config(evaluator)
        encoded = native_backend.encode_state(state)
        for side in (Player.RED, Player.BLUE):
            expected = evaluator.evaluate_breakdown(state, side)
            score, raw, normalized, weights, terminal = cpp_native.evaluate_cchef(
                encoded, int(side == Player.BLUE), cfg
            )
            assert dict(zip(FEATURE_NAMES, raw)) == pytest.approx(
                expected.raw_components, abs=1e-10, rel=1e-9
            )
            assert dict(zip(FEATURE_NAMES, normalized)) == pytest.approx(
                expected.normalized_components, abs=1e-10, rel=1e-9
            )
            assert dict(zip(FEATURE_NAMES, weights)) == pytest.approx(
                expected.weights_used, abs=1e-10, rel=1e-9
            )
            assert score == pytest.approx(expected.total_score, abs=1e-10, rel=1e-9)
            assert terminal == expected.is_terminal


@pytest.mark.parametrize("weapon,reach", [(T.ANTI_AIRCRAFT, 1), (T.MISSILE, 2)])
def test_dec029_moving_carried_aa_and_direct_air_strike_match_python_and_cpp(
    cpp_native, monkeypatch, weapon, reach
):
    # Công binh Đỏ ở (5, 4) chở phòng không tiến sang (5, 5), đặt Máy bay Xanh ở (5 - reach, 5) vào vùng nguy hiểm.
    state = _make_engineer_aa_state(
        weapon,
        weapon_heroic=False,
        engineer_pos=(5, 4),
        enemy_plane_pos=(5 - reach, 5),
        enemy_plane_heroic=False,
    )
    evaluator = CCHEFEvaluator({"variant": "H6"})
    cfg = native_search.cchef_config(evaluator)

    def _run_both_backends(st: GameState, act: AtomicAction):
        monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "python")
        py_res = py_engine.apply_action(st, act)
        monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")
        cpp_res = py_engine.apply_action(st, act)
        return py_res, cpp_res

    def _assert_full_parity(st: GameState):
        monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "python")
        py_legal = py_movegen.generate_legal_actions(st)
        expected_evals = {side: evaluator.evaluate_breakdown(st, side) for side in (Player.RED, Player.BLUE)}

        monkeypatch.setattr(native_backend, "ENGINE_BACKEND", "cpp")
        cpp_legal = py_movegen.generate_legal_actions(st)
        assert py_legal == cpp_legal
        for side in (Player.RED, Player.BLUE):
            expected = expected_evals[side]
            score, raw, _, _, _ = cpp_native.evaluate_cchef(
                native_backend.encode_state(st), int(side == Player.BLUE), cfg
            )
            assert dict(zip(FEATURE_NAMES, raw)) == pytest.approx(expected.raw_components, abs=1e-10, rel=1e-9)
            assert score == pytest.approx(expected.total_score, abs=1e-10, rel=1e-9)

    _assert_full_parity(state)

    # Bước 1: Công binh chở phòng không dịch tâm sang (5, 5)
    approach = AtomicAction(ActionType.MOVE, "red_eng", (5, 4), (5, 5), carry_cargo=True)
    py_after_1, cpp_after_1 = _run_both_backends(state, approach)
    assert py_after_1.accepted and cpp_after_1.accepted
    assert "blue_air" in py_after_1.state.pieces and "blue_air" in cpp_after_1.state.pieces
    _assert_full_parity(py_after_1.state)

    # Nhánh A: Xanh đi quân khác (không rút Máy bay) -> Máy bay Xanh bị bắn rơi ở cuối lượt
    ignore = AtomicAction(ActionType.MOVE, "blue_inf", (9, 8), (9, 9))
    py_burned, cpp_burned = _run_both_backends(py_after_1.state, ignore)
    assert py_burned.accepted and cpp_burned.accepted
    assert ("blue_air" in py_burned.state.pieces) is False
    assert ("blue_air" in cpp_burned.state.pieces) is False
    assert py_burned.state.scores[Player.RED] == cpp_burned.state.scores[Player.RED] == 40
    _assert_full_parity(py_burned.state)

    # Nhánh B: Máy bay Xanh đánh cảm tử (BOMB) thẳng vào chồng Công binh + Phòng không tại (5, 5)
    strike = AtomicAction(ActionType.BOMB, "blue_air", (5 - reach, 5), (5, 5), target_piece_id="red_eng")
    py_strike, cpp_strike = _run_both_backends(py_after_1.state, strike)
    assert py_strike.accepted == cpp_strike.accepted == True
    assert set(py_strike.state.pieces.keys()) == set(cpp_strike.state.pieces.keys())
    assert py_strike.state.scores == cpp_strike.state.scores
    _assert_full_parity(py_strike.state)


@pytest.mark.parametrize(
    "api_type,eng_type,heroic",
    [
        ("ANTI_AIR", T.ANTI_AIRCRAFT, False),
        ("ANTI_AIR", T.ANTI_AIRCRAFT, True),
        ("MISSILE", T.MISSILE, False),
        ("MISSILE", T.MISSILE, True),
    ],
)
def test_dec029_api_engine_adapter_air_defense_matches_authoritative_rules(api_type, eng_type, heroic):
    from apps.api.src.models.common import Position as ApiPos
    from apps.api.src.models.enums import PieceType as ApiPieceType, Side as ApiSide
    from apps.api.src.models.game import PieceState
    from apps.api.src.services.engine_adapter import get_air_defense_zones, get_transit_aa_units

    center_yx = (5, 4)
    state = _make_engineer_aa_state(eng_type, weapon_heroic=heroic, engineer_pos=center_yx, enemy_plane_pos=None)
    expected_xy = {(x, y) for (y, x) in rules.defended_positions(state, Player.RED)}

    api_pieces = [
        PieceState(
            piece_id="red_eng",
            side=ApiSide.RED,
            type=ApiPieceType.ENGINEER,
            position=ApiPos(x=center_yx[1], y=center_yx[0]),
            carrying_piece_ids=["red_aa"],
        ),
        PieceState(
            piece_id="red_aa",
            side=ApiSide.RED,
            type=getattr(ApiPieceType, api_type),
            position=ApiPos(x=0, y=0),
            is_hero=heroic,
            carried_by_id="red_eng",
        ),
    ]
    assert get_air_defense_zones(ApiSide.RED, api_pieces) == expected_xy
    units = get_transit_aa_units(ApiSide.RED, api_pieces)
    assert len(units) == 1 and (units[0].position.x, units[0].position.y) == (center_yx[1], center_yx[0])
    assert get_air_defense_zones(ApiSide.RED, api_pieces, exclude_piece_id="red_eng") == set()
