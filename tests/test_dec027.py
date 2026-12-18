"""Các thế cờ hồi quy theo quyết định DEC-027. Tọa độ theo thứ tự (y, x)."""

from itertools import combinations_with_replacement
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages"))

from commander_game_engine import rules
from commander_game_engine.actions import ActionType, AtomicAction, TurnCommand, TurnCommandType
from commander_game_engine.engine import apply_action
from commander_game_engine.game_state import GameState, Piece, PieceType as T, Player
from commander_game_engine.move_generator import generate_piece_actions


def carried_state(carrier_type, passenger_type, origin):
    state = GameState()
    state.pieces["carrier"] = Piece("carrier", carrier_type, Player.RED, origin, cargo=["passenger"])
    state.pieces["passenger"] = Piece("passenger", passenger_type, Player.RED, None, carried_by="carrier")
    return state


@pytest.mark.parametrize("carrier,types,allowed_duplicates", [
    (T.TANK, [T.COMMANDER, T.MILITIA, T.INFANTRY], set()),
    (T.AIRCRAFT, [T.COMMANDER, T.MILITIA, T.INFANTRY, T.TANK], {T.INFANTRY}),
    (T.NAVY, [T.COMMANDER, T.MILITIA, T.INFANTRY, T.TANK, T.AIRCRAFT], {T.INFANTRY, T.TANK}),
])
def test_cargo_pairs_on_boarding_pickup_and_confirmation(carrier, types, allowed_duplicates):
    for first, second in combinations_with_replacement(types, 2):
        origin, dest = (4, 2), (5, 2)
        state = carried_state(carrier, first, origin)
        state.add_piece(Piece("second", second, Player.RED, dest))
        expected = carrier != T.TANK and (first != second or first in allowed_duplicates)
        plan = {"carrier": ["passenger", "second"]}
        assert rules.validate_transport_plan(state, plan).valid == expected, (first, second)
        for action in (AtomicAction(ActionType.BOARD, "second", dest, origin),
                       AtomicAction(ActionType.PICKUP, "carrier", origin, dest)):
            assert apply_action(state, action).accepted == expected, (carrier, first, second, action)


@pytest.mark.parametrize("weapon", [T.ARTILLERY, T.ANTI_AIRCRAFT, T.MISSILE])
@pytest.mark.parametrize("hero", [False, True])
def test_engineer_ferry(weapon, hero):
    state = carried_state(T.ENGINEER, weapon, (6, 4))
    state.pieces["carrier"].is_heroic = hero
    actions = generate_piece_actions(state, "carrier")
    loaded = {a.end for a in actions if a.carry_cargo and a.action_type == ActionType.MOVE}
    assert {(5, 4), (6, 3), (6, 5)} <= loaded
    assert ((5, 3) in loaded) == hero
    assert ((6, 2) in loaded) == hero
    assert (7, 4) not in loaded
    split = apply_action(state, AtomicAction(ActionType.MOVE, "carrier", (6, 4), (7, 4), carry_cargo=False))
    assert split.accepted and split.state.pieces["passenger"].position == (6, 4)


@pytest.mark.parametrize("weapon,hero", [
    (T.ANTI_AIRCRAFT, False), (T.MISSILE, True), (T.ARTILLERY, False),
])
def test_air_defense_uses_engineer_position_and_passenger_range(weapon, hero):
    center = (5, 4)
    state = carried_state(T.ENGINEER, weapon, center)
    state.pieces["passenger"].is_heroic = hero
    expected = frozenset(
        (center[0] + dy, center[1] + dx) for dy, dx in rules.anti_air_offsets(weapon, hero)
    )
    assert rules.defended_positions(state, Player.RED) == expected
    assert rules.aa_danger_positions(state, Player.RED) == (expected | {center} if expected else expected)
    assert not rules.aa_danger_positions(state, Player.RED, exclude_piece_id="passenger")
    assert not rules.aa_transit_danger_positions(state, Player.RED, center)


@pytest.mark.parametrize("weapon,reach", [(T.ANTI_AIRCRAFT, 1), (T.MISSILE, 2)])
def test_engineer_moving_air_defense_gives_enemy_one_turn_to_escape(weapon, reach):
    start, dest = (5, 4), (5, 5)
    state = carried_state(T.ENGINEER, weapon, start)
    plane_pos = (5 - reach, 5)
    state.add_piece(Piece("plane", T.AIRCRAFT, Player.BLUE, plane_pos))
    state.add_piece(Piece("red_infantry", T.INFANTRY, Player.RED, (1, 3)))
    state.add_piece(Piece("blue_infantry", T.INFANTRY, Player.BLUE, (9, 8)))
    assert plane_pos not in rules.defended_positions(state, Player.RED)

    approach = apply_action(state, AtomicAction(ActionType.MOVE, "carrier", start, dest))
    assert approach.accepted and approach.state.current_player == Player.BLUE
    assert "plane" in approach.state.pieces
    assert plane_pos in rules.defended_positions(approach.state, Player.RED)

    ignores_threat = AtomicAction(ActionType.MOVE, "blue_infantry", (9, 8), (9, 9))
    after = apply_action(approach.state, ignores_threat)
    assert after.accepted and "plane" not in after.state.pieces
    assert after.state.scores[Player.RED] == 40


def test_tank_crosses_loaded_and_commander_cannot_capture_ship():
    state = carried_state(T.TANK, T.INFANTRY, (5, 4))
    result = apply_action(state, AtomicAction(ActionType.MOVE, "carrier", (5, 4), (6, 4)))
    assert result.accepted and result.state.pieces["passenger"].carried_by == "carrier"
    state = GameState()
    state.add_piece(Piece("cmd", T.COMMANDER, Player.RED, (4, 3)))
    state.add_piece(Piece("ship", T.NAVY, Player.BLUE, (4, 2)))
    assert not rules.is_square_attacked_by_enemy(state, (4, 2), Player.RED)
    assert not apply_action(state, AtomicAction(ActionType.CAPTURE, "cmd", (4, 3), (4, 2))).accepted


@pytest.mark.parametrize("col", [1, 2])
def test_aircraft_bombs_from_ship(col):
    origin = (4, col)
    state = carried_state(T.NAVY, T.AIRCRAFT, origin)
    state.add_piece(Piece("target", T.INFANTRY, Player.BLUE, (4, 4)))
    actions = generate_piece_actions(state, "passenger")
    bomb = next(a for a in actions if a.end == (4, 4) and a.action_type == ActionType.BOMB)
    result = apply_action(state, bomb)
    assert result.accepted and "target" not in result.state.pieces
    assert result.state.pieces["passenger"].carried_by == "carrier"
    assert result.state.pieces["passenger"].position is None
    ended = apply_action(result.state, TurnCommand(TurnCommandType.END_TURN))
    assert ended.accepted and ended.state.pieces["carrier"].cargo == ["passenger"]
    sail = AtomicAction(ActionType.MOVE, "carrier", origin, (3, col))
    moved = apply_action(result.state, sail)
    assert moved.accepted == (col == 2)
    if col == 2:
        assert moved.state.pieces["passenger"].position == origin
        assert moved.state.pieces["passenger"].carried_by is None
        assert moved.state.pieces["carrier"].cargo == []
    replaced = apply_action(state, next(a for a in actions if a.end == (4, 4) and a.action_type == ActionType.CAPTURE))
    assert replaced.accepted and replaced.state.pieces["passenger"].position == (4, 4)
    assert apply_action(replaced.state, sail).accepted


@pytest.mark.parametrize("kind,straight,diagonal", [
    (T.HEADQUARTERS, 2, 1), (T.INFANTRY, 2, 1), (T.ENGINEER, 2, 1),
    (T.ANTI_AIRCRAFT, 2, 1), (T.TANK, 3, 1), (T.MISSILE, 3, 2),
])
def test_hero_range_agrees_with_threat_map(kind, straight, diagonal):
    state = GameState()
    state.add_piece(Piece("hero", kind, Player.RED, (2, 5), is_heroic=True))
    destinations = {a.end for a in generate_piece_actions(state, "hero")}
    for dy, dx, limit in ((0, 1, straight), (1, 1, diagonal)):
        for dist in (limit, limit + 1):
            dest = (2 + dy * dist, 5 + dx * dist)
            assert (dest in destinations) == (dist == limit)
            assert rules.is_square_attacked_by_enemy(state, dest, Player.RED) == (dist == limit)


def test_promotion_persists_when_second_action_blocks_check():
    state = carried_state(T.AIRCRAFT, T.TANK, (3, 5))
    state.add_piece(Piece("cmd", T.COMMANDER, Player.BLUE, (4, 7)))
    first = apply_action(state, AtomicAction(ActionType.MOVE, "passenger", (3, 5), (4, 5)))
    assert first.accepted and first.state.compound_turn is not None
    assert first.state.pieces["passenger"].is_heroic
    second = apply_action(first.state, AtomicAction(ActionType.MOVE, "carrier", (3, 5), (4, 6)))
    assert second.accepted and second.state.pieces["passenger"].is_heroic


def test_coastal_ship_can_pick_up_after_its_aircraft_returns():
    state = carried_state(T.NAVY, T.AIRCRAFT, (3, 2))
    state.add_piece(Piece("target", T.INFANTRY, Player.BLUE, (3, 4)))
    state.add_piece(Piece("second_air", T.AIRCRAFT, Player.RED, (4, 2)))
    bombed = apply_action(state, AtomicAction(ActionType.BOMB, "passenger", (3, 2), (3, 4)))
    assert bombed.accepted
    pickup = next(a for a in generate_piece_actions(bombed.state, "carrier")
                  if a.action_type == ActionType.PICKUP and a.end == (4, 2))
    moved = apply_action(bombed.state, pickup)
    assert moved.accepted
    assert moved.state.pieces["passenger"].position == (3, 2)
    assert moved.state.pieces["carrier"].cargo == ["second_air"]


def test_commander_crossing_enemy_file_to_board():
    carried = carried_state(T.AIRCRAFT, T.COMMANDER, (1, 4))
    carried.add_piece(Piece("blue_cmd", T.COMMANDER, Player.BLUE, (10, 7)))
    assert apply_action(carried, AtomicAction(ActionType.MOVE, "carrier", (1, 4), (1, 8))).accepted
    assert not apply_action(carried, AtomicAction(ActionType.MOVE, "carrier", (1, 4), (1, 7))).accepted
    foot = GameState()
    foot.add_piece(Piece("blue_cmd", T.COMMANDER, Player.BLUE, (10, 7)))
    foot.add_piece(Piece("red_cmd", T.COMMANDER, Player.RED, (1, 4)))
    foot.add_piece(Piece("air", T.AIRCRAFT, Player.RED, (1, 8)))
    assert not apply_action(foot, AtomicAction(ActionType.BOARD, "red_cmd", (1, 4), (1, 8))).accepted


@pytest.mark.parametrize("hero", [False, True])
def test_aircraft_attacking_heroic_air_defense(hero):
    state = GameState()
    state.add_piece(Piece("air", T.AIRCRAFT, Player.RED, (5, 3), is_heroic=hero))
    state.add_piece(Piece("missile", T.MISSILE, Player.BLUE, (5, 6), is_heroic=True))
    result = apply_action(state, AtomicAction(ActionType.BOMB, "air", (5, 3), (5, 6)))
    assert result.accepted and "missile" not in result.state.pieces
    assert ("air" in result.state.pieces) == hero


@pytest.mark.parametrize("start,dest,target,defenses,target_lost", [
    ((6, 2), (10, 2), T.COMMANDER, [(T.MISSILE, (8, 4))], False),
    ((6, 4), (10, 4), T.COMMANDER, [(T.ANTI_AIRCRAFT, (8, 4))], False),
    ((6, 2), (10, 6), T.COMMANDER, [(T.MISSILE, (8, 6)), (T.ANTI_AIRCRAFT, (8, 4))], False),
    ((5, 4), (9, 4), T.COMMANDER, [(T.ANTI_AIRCRAFT, (8, 3)), (T.MISSILE, (8, 5))], False),
    ((6, 2), (10, 6), T.COMMANDER, [(T.MISSILE, (8, 6)), (T.ANTI_AIRCRAFT, (7, 4))], False),
    ((8, 5), (8, 1), T.NAVY, [(T.NAVY, (7, 2))], False),
    ((10, 2), (6, 6), T.COMMANDER, [(T.MISSILE, (6, 4))], True),
    ((10, 4), (6, 4), T.NAVY, [], True),
    ((6, 2), (10, 6), T.COMMANDER, [(T.ANTI_AIRCRAFT, (10, 5)), (T.ANTI_AIRCRAFT, (9, 6))], True),
    ((7, 2), (10, 5), T.COMMANDER, [(T.ANTI_AIRCRAFT, (9, 5)), (T.MISSILE, (8, 5))], True),
    ((6, 3), (9, 6), T.COMMANDER, [(T.ANTI_AIRCRAFT, (9, 5)), (T.MISSILE, (8, 5))], True),
    ((10, 4), (6, 4), T.NAVY, [(T.ANTI_AIRCRAFT, (6, 5))], True),
])
def test_rulebook_air_defense_positions(start, dest, target, defenses, target_lost):
    state = GameState()
    state.add_piece(Piece("air", T.AIRCRAFT, Player.RED, start))
    state.add_piece(Piece("target", target, Player.BLUE, dest))
    for index, (kind, pos) in enumerate(defenses):
        state.add_piece(Piece(str(index), kind, Player.BLUE, pos))
    if target == T.COMMANDER:
        assert rules.is_commander_in_check(state, Player.BLUE) == target_lost
    action = next(a for a in generate_piece_actions(state, "air")
                  if a.end == dest and a.action_type == ActionType.BOMB)
    result = apply_action(state, action)
    assert result.accepted and "air" not in result.state.pieces
    assert ("target" not in result.state.pieces) == target_lost
    assert all(str(i) in result.state.pieces for i in range(len(defenses)))
