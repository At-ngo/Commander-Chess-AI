"""Curated rule probes. Expectations are independent of engine output."""

from dataclasses import dataclass

from commander_game_engine.actions import ActionType, AtomicAction
from commander_game_engine.game_state import GameState, Piece, PieceType, Player


@dataclass(frozen=True)
class Scenario:
    id: str
    title: dict[str, str]
    piece_type: PieceType
    state: GameState
    action: AtomicAction
    expected: bool
    terminal: str | None = None
    event: str | None = None
    code: str | None = None


def position(*pieces: Piece, commander=(0, 5), opponent=(11, 8)) -> GameState:
    state = GameState()
    for piece in (
        Piece("red_cmd", PieceType.COMMANDER, Player.RED, commander),
        Piece("blue_cmd", PieceType.COMMANDER, Player.BLUE, opponent),
        *pieces,
    ):
        if piece.position is not None:
            state.add_piece(piece)
    return state


def load(state: GameState, passenger_id: str, carrier_id: str) -> GameState:
    passenger = state.pieces[passenger_id]
    passenger.position = None
    passenger.carried_by = carrier_id
    state.pieces[carrier_id].cargo.append(passenger_id)
    state.validate_structure()
    return state


def red(piece_type, square, id="unit", *, heroic=False):
    return Piece(id, piece_type, Player.RED, square, is_heroic=heroic)


def blue(piece_type, square, id="target"):
    return Piece(id, piece_type, Player.BLUE, square)


def _catalogue() -> dict[str, Scenario]:
    scenarios: dict[str, Scenario] = {}
    types = PieceType
    cmd = types.COMMANDER
    move, capture = ActionType.MOVE, ActionType.CAPTURE

    def add(id, vi, en, state, end, expected, *, actor="red_cmd", kind=move,
            target=None, carry=True, group=cmd, terminal=None, event=None, code=None):
        piece = state.pieces[actor]
        carrier_id = target if kind == ActionType.BOARD else None
        passenger_id = target if kind == ActionType.PICKUP else None
        action = AtomicAction(kind, actor, piece.position, end, target, carrier_id,
                              passenger_id, carry)
        scenarios[id] = Scenario(id, {"vi": vi, "en": en}, group, state, action,
                                 expected, terminal, event, code)

    add("commander-horizontal", "Đi ngang trên đường trống", "Move along a clear rank",
        position(), (0, 2), True)
    add("commander-vertical", "Đi dọc trên đường trống", "Move along a clear file",
        position(), (3, 5), True)
    add("commander-blocked", "Quân ta chặn đường đi", "Friendly piece blocks movement",
        position(red(types.INFANTRY, (1, 5))), (3, 5), False, code="path_blocked")
    add("commander-capture", "Ăn quân cách một đoạn", "Capture one intersection away",
        position(blue(types.INFANTRY, (1, 5))), (1, 5), True, kind=capture, target="target")
    add("commander-capture-too-far", "Thử ăn quân cách hai đoạn", "Try a capture two intersections away",
        position(blue(types.INFANTRY, (2, 5))), (2, 5), False, kind=capture, target="target",
        code="out_of_range")
    add("commander-threatened", "Đi vào ô bị Bộ binh địch uy hiếp", "Move into a square attacked by infantry",
        position(blue(types.INFANTRY, (2, 6))), (2, 5), False, code="commander_in_check")
    add("commander-facing", "Đi vào cột trống đối mặt", "Enter an open file facing the commander",
        position(opponent=(11, 6)), (0, 6), False, code="commanders_facing")
    add("commander-screened", "Đi vào cột có quân chắn", "Enter the file behind a blocker",
        position(red(types.INFANTRY, (4, 6)), opponent=(11, 6)), (0, 6), True)
    add("commander-pin", "Quân chắn duy nhất rời cột", "The only blocker leaves the file",
        position(red(types.INFANTRY, (4, 6)), commander=(0, 6), opponent=(11, 6)),
        (4, 5), False, actor="unit", code="commanders_facing")
    add("commander-pin-along", "Quân chắn đi dọc cột", "The blocker stays on the file",
        position(red(types.INFANTRY, (4, 6)), commander=(0, 6), opponent=(11, 6)),
        (3, 6), True, actor="unit")

    for id, carrier, square, start, vi, en in (
        ("tank", types.TANK, (2, 6), (2, 5), "Xe tăng", "tank"),
        ("aircraft", types.AIRCRAFT, (2, 6), (2, 5), "Máy bay", "aircraft"),
        ("navy", types.NAVY, (2, 2), (2, 3), "Tàu chiến", "warship"),
        ("hq", types.HEADQUARTERS, (2, 6), (2, 5), "Sở chỉ huy thường", "ordinary headquarters"),
    ):
        add(f"commander-board-{id}", f"Lên {vi} khi an toàn", f"Board the {en} safely",
            position(red(carrier, square), commander=start), square, True,
            kind=ActionType.BOARD, target="unit")
        add(f"commander-board-{id}-exposed", f"Lên {vi} trên tuyến đối mặt",
            f"Board the {en} on the opposing commander's line",
            position(red(carrier, square), commander=start, opponent=(11, square[1])),
            square, False, kind=ActionType.BOARD, target="unit", code="commanders_facing")

    enemy_carrier = blue(types.TANK, (8, 6))
    add("enemy-carrier-facing", "Đối mặt Tư lệnh địch đang trên Xe tăng",
        "Face an opposing commander aboard a tank",
        load(position(enemy_carrier), "blue_cmd", "target"), (0, 6), False, code="commanders_facing")
    add("enemy-carrier-screened", "Có quân chắn trước Xe tăng chở Tư lệnh địch",
        "A blocker screens the opposing commander's tank",
        load(position(blue(types.TANK, (8, 6)), red(types.INFANTRY, (4, 6))),
             "blue_cmd", "target"), (0, 6), True)

    def airborne():
        return load(position(red(types.AIRCRAFT, (2, 5)), opponent=(11, 6)),
                    "red_cmd", "unit")

    add("carrier-stop", "Máy bay chở Tư lệnh dừng trên tuyến đối mặt",
        "Aircraft carrying the commander stops on the facing line",
        airborne(), (2, 6), False, actor="unit", code="commanders_facing")
    add("carrier-cross", "Máy bay chở Tư lệnh bay qua tuyến đối mặt",
        "Aircraft carrying the commander crosses the facing line",
        airborne(), (2, 7), True, actor="unit")
    add("carrier-split", "Máy bay tách quân và đi một mình",
        "Aircraft leaves the commander behind and moves alone",
        airborne(), (2, 6), True, actor="unit", carry=False)
    add("carrier-pickup-facing", "Xe tăng đón Tư lệnh trên tuyến đối mặt",
        "Tank picks up the commander on the facing line",
        position(red(types.TANK, (2, 6)), commander=(1, 6), opponent=(11, 6)),
        (1, 6), False, actor="unit", kind=ActionType.PICKUP, target="red_cmd",
        code="commanders_facing")
    nested = position(red(types.NAVY, (3, 2)), red(types.TANK, (3, 3), "inner"),
                      red(types.INFANTRY, (4, 2), "screen"), opponent=(11, 2))
    load(load(nested, "red_cmd", "inner"), "inner", "unit")
    add("nested-carrier-pin", "Quân chắn cho Tư lệnh được cõng lồng nhau",
        "Blocker shielding a commander in nested transport",
        nested, (4, 3), False, actor="screen", code="commanders_facing")
    sheltered = load(position(red(types.HEADQUARTERS, (2, 6)),
                              red(types.INFANTRY, (4, 6), "screen"), opponent=(11, 6)),
                     "red_cmd", "unit")
    add("hq-shelter", "Tư lệnh đã trú trong Sở chỉ huy thường",
        "Commander is already sheltered in ordinary headquarters",
        sheltered, (4, 5), True, actor="screen")
    add("commander-escape", "Tư lệnh rời khỏi tầm chiếu", "Commander escapes check",
        position(blue(types.INFANTRY, (1, 5))), (0, 3), True)
    add("commander-remains-in-check", "Đi quân khác nhưng Tư lệnh vẫn bị chiếu",
        "Move another piece while the commander remains in check",
        position(blue(types.INFANTRY, (1, 5)), red(types.INFANTRY, (3, 8))),
        (4, 8), False, actor="unit", code="commander_in_check")

    def ending(infantry, *pieces):
        return position(red(types.INFANTRY, infantry, "inf"),
                        red(types.ANTI_AIRCRAFT, (11, 8), "aa1"),
                        red(types.ANTI_AIRCRAFT, (9, 10), "aa2"),
                        *pieces, opponent=(11, 10))

    add("stalemate", "Khóa đường đi, không chiếu", "Remove all legal moves without giving check",
        ending((9, 9)), (10, 9), True, actor="inf", terminal="STALEMATE")
    add("checkmate", "Pháo binh chiếu hết", "Artillery delivers checkmate",
        ending((10, 9), red(types.ARTILLERY, (8, 8))), (9, 8), True,
        actor="unit", terminal="CHECKMATE")

    add("infantry-river", "Bộ binh qua sông sâu", "Infantry crosses the deep river",
        position(red(types.INFANTRY, (5, 3))), (6, 3), True, actor="unit", group=types.INFANTRY)
    add("infantry-capture", "Bộ binh ăn thế chỗ một đoạn", "Infantry captures one intersection away",
        position(red(types.INFANTRY, (3, 4)), blue(types.MILITIA, (3, 5))),
        (3, 5), True, actor="unit", kind=capture, target="target", group=types.INFANTRY)
    add("infantry-boards", "Bộ binh lên Xe tăng", "Infantry boards a tank",
        position(red(types.INFANTRY, (3, 4)), red(types.TANK, (3, 5), "tank")),
        (3, 5), True, actor="unit", kind=ActionType.BOARD, target="tank", group=types.INFANTRY)
    add("tank-blocked", "Xe tăng bị chặn đường", "Tank is blocked",
        position(red(types.TANK, (2, 4)), red(types.INFANTRY, (2, 5), "screen")),
        (2, 6), False, actor="unit", group=types.TANK)
    add("tank-clear", "Xe tăng đi hai đoạn", "Tank moves two intersections",
        position(red(types.TANK, (2, 4))), (2, 6), True, actor="unit", group=types.TANK)
    add("militia-diagonal", "Dân quân tiến chéo một đoạn", "Militia moves one intersection diagonally",
        position(red(types.MILITIA, (3, 4))), (4, 5), True, actor="unit", group=types.MILITIA)
    add("militia-hero", "Dân quân Anh hùng đi xa hơn", "Heroic militia gains range",
        position(red(types.MILITIA, (3, 4), heroic=True)), (3, 6), True,
        actor="unit", group=types.MILITIA)
    add("militia-river", "Dân quân qua sông sâu", "Militia crosses the deep river",
        position(red(types.MILITIA, (5, 3))), (6, 3), True, actor="unit", group=types.MILITIA)
    add("engineer-transport", "Công binh đón Pháo binh", "Engineers pick up artillery",
        position(red(types.ENGINEER, (5, 3)), red(types.ARTILLERY, (5, 4), "gun")),
        (5, 4), True, actor="unit", kind=ActionType.PICKUP, target="gun", group=types.ENGINEER)
    add("engineer-transport-inland", "Công binh thử đón Pháo binh xa bờ sông",
        "Engineers try to pick up artillery away from the river",
        position(red(types.ENGINEER, (4, 4)), red(types.ARTILLERY, (4, 5), "gun")),
        (4, 5), False, actor="unit", kind=ActionType.PICKUP, target="gun", group=types.ENGINEER)
    add("artillery-blocked", "Pháo binh không đi xuyên quân", "Artillery cannot move through a blocker",
        position(red(types.ARTILLERY, (2, 5)), red(types.INFANTRY, (2, 6), "screen")),
        (2, 8), False, actor="unit", group=types.ARTILLERY)
    add("artillery-capture-over-blocker", "Pháo binh ăn xuyên quân chắn", "Artillery captures across a blocker",
        position(red(types.ARTILLERY, (2, 5)), red(types.INFANTRY, (2, 6), "screen"),
                 blue(types.INFANTRY, (2, 8))), (2, 8), True, actor="unit", kind=capture,
        target="target", group=types.ARTILLERY)
    add("anti-air-deep-river", "Cao xạ thử tự qua sông sâu", "Anti-air tries to cross the deep river",
        position(red(types.ANTI_AIRCRAFT, (5, 3))), (6, 3), False, actor="unit", group=types.ANTI_AIRCRAFT)
    add("anti-air-ford", "Cao xạ đi qua ngầm đá", "Anti-air crosses at a ford",
        position(red(types.ANTI_AIRCRAFT, (5, 5))), (6, 5), True, actor="unit", group=types.ANTI_AIRCRAFT)
    add("anti-air-capture", "Cao xạ ăn Máy bay trong tầm", "Anti-air captures an aircraft in range",
        position(red(types.ANTI_AIRCRAFT, (4, 6)), blue(types.AIRCRAFT, (4, 5))),
        (4, 5), True, actor="unit", kind=capture, target="target", group=types.ANTI_AIRCRAFT)
    add("missile-capture-over-blocker", "Tên lửa thử ăn xuyên vật cản", "Missile tries to capture across a blocker",
        position(red(types.MISSILE, (2, 4)), red(types.INFANTRY, (3, 4), "screen"),
                 blue(types.TANK, (4, 4))), (4, 4), True, actor="unit", kind=capture,
        target="target", group=types.MISSILE)
    add("missile-blocked", "Tên lửa thử đi xuyên vật cản", "Missile tries to move through a blocker",
        position(red(types.MISSILE, (2, 4)), red(types.INFANTRY, (3, 4), "screen")),
        (4, 4), False, actor="unit", group=types.MISSILE)
    add("aircraft-aa", "Máy bay bị bắn hạ trước khi đến mục tiêu",
        "Aircraft is shot down before reaching its target",
        position(red(types.AIRCRAFT, (3, 6)), blue(types.AIRCRAFT, (7, 2)),
                 blue(types.NAVY, (6, 4), "defense"), commander=(0, 6), opponent=(11, 7)),
        (7, 2), True, actor="unit", kind=capture, target="target", group=types.AIRCRAFT,
        event="air_shot_down")
    add("aircraft-naval-bomb", "Máy bay và Tàu chiến đổi một lấy một", "Aircraft and warship trade one for one",
        position(red(types.AIRCRAFT, (2, 3)), blue(types.NAVY, (2, 1))),
        (2, 1), True, actor="unit", kind=ActionType.BOMB, target="target",
        group=types.AIRCRAFT, event="air_exchange")
    add("aircraft-ground-bomb", "Máy bay ném bom tại chỗ", "Aircraft bombs a ground target in place",
        position(red(types.AIRCRAFT, (3, 4)), blue(types.TANK, (3, 6))),
        (3, 6), True, actor="unit", kind=ActionType.BOMB, target="target", group=types.AIRCRAFT)
    add("navy-land", "Tàu chiến thử đi vào đất liền", "Warship tries to enter inland terrain",
        position(red(types.NAVY, (1, 2))), (1, 3), False, actor="unit", group=types.NAVY)
    add("navy-bombard", "Tàu chiến pháo kích vào đất liền", "Warship bombards inland",
        position(red(types.NAVY, (1, 2)), red(types.ARTILLERY, (1, 3), "screen"),
                 blue(types.TANK, (1, 4))), (1, 4), True, actor="unit", kind=ActionType.BOMBARD,
        target="target", group=types.NAVY)
    add("navy-blocked", "Tàu cùng phe chắn đường Tàu chiến", "A friendly ship blocks the warship",
        position(red(types.NAVY, (1, 1)), red(types.NAVY, (2, 1), "screen")),
        (3, 1), False, actor="unit", group=types.NAVY)
    add("hq-cannot-move", "Sở chỉ huy thường thử di chuyển",
        "Ordinary headquarters tries to move",
        position(red(types.HEADQUARTERS, (2, 6))), (2, 7), False,
        actor="unit", group=types.HEADQUARTERS)
    add("hq-hero-move", "Sở chỉ huy Anh hùng di chuyển", "Heroic headquarters moves",
        position(red(types.HEADQUARTERS, (2, 6), heroic=True)), (2, 7), True,
        actor="unit", group=types.HEADQUARTERS)
    return scenarios


SCENARIOS = _catalogue()
