import type { PieceType } from '../types';

export const ruleLabCopy = {
  vi: {
    title: 'Bàn kiểm thử luật',
    intro: 'Chọn quân để xem nước hợp lệ, hoặc mở một thế thử để kiểm tra luật cụ thể.',
    scenario: 'Thế cờ', standard: 'Thế chuẩn · Cơ bản – Tổng lực', side: 'Phe xem',
    red: 'Đỏ', blue: 'Xanh', piece: 'Quân đang xem', none: 'Chọn quân',
    turn: 'Lượt', hero: 'Anh hùng', carriedBy: 'Được chở bởi', cargo: 'Đang chở',
    transports: 'Quan hệ cõng quân', actions: 'Nước có thể thử', chooseAction: 'Chọn hành động tại',
    allActions: 'Hiện mọi nước', noActions: 'Quân này chưa có nước hợp lệ ở trạng thái hiện tại.',
    otherTurn: 'Quân này thuộc phe chưa đến lượt.', try: 'Thử nước', reset: 'Đặt lại thế',
    expected: 'Kỳ vọng theo luật', actual: 'Kết quả engine', legal: 'Chấp nhận', forbidden: 'Từ chối',
    generated: 'Có trong danh sách nước hợp lệ', omitted: 'Vắng trong danh sách nước hợp lệ',
    matches: 'Khớp kỳ vọng', mismatch: 'Sai khác với luật mong đợi', removed: 'Quân rời bàn',
    winner: 'Phe thắng', draw: 'Hòa', engine: 'Engine', examining: 'Đang kiểm tra…',
    loading: 'Đang tải bàn thử…', retry: 'Thử lại',
    unavailable: 'Không tải được bàn thử từ engine. Hãy kiểm tra API rồi thử lại.',
    actionError: 'Engine chưa trả được kết quả. Bạn có thể thử lại hoặc mở lại thế.',
    expired: 'Phiên thử đã hết hạn hoặc thay đổi. Mở lại thế để tiếp tục.',
    reopen: 'Mở lại thế', withCargo: 'mang quân', withoutCargo: 'để quân lại',
    more: 'Nhiều hành động', probe: 'Nước kiểm thử', legend: 'Ký hiệu trên bàn',
  },
  en: {
    title: 'Interactive rule lab',
    intro: 'Select a piece to see legal moves, or open a scenario to test a specific rule.',
    scenario: 'Position', standard: 'Starting position · Basic Total Force', side: 'Viewing side',
    red: 'Red', blue: 'Blue', piece: 'Selected piece', none: 'Select a piece',
    turn: 'Turn', hero: 'Heroic', carriedBy: 'Carried by', cargo: 'Carrying',
    transports: 'Transport relationships', actions: 'Actions to try', chooseAction: 'Choose an action at',
    allActions: 'Show all actions', noActions: 'This piece has no legal actions in this position.',
    otherTurn: 'This piece belongs to the side waiting to move.', try: 'Try action', reset: 'Reset position',
    expected: 'Expected by the rules', actual: 'Engine result', legal: 'Accepted', forbidden: 'Rejected',
    generated: 'Listed as a legal action', omitted: 'Absent from the legal action list',
    matches: 'Matches expectation', mismatch: 'Differs from the expected rule', removed: 'Pieces removed',
    winner: 'Winner', draw: 'Draw', engine: 'Engine', examining: 'Checking…',
    loading: 'Loading rule lab…', retry: 'Retry',
    unavailable: 'The rule lab could not load from the engine. Check the API and try again.',
    actionError: 'The engine could not return a result. Try the action again or reopen the position.',
    expired: 'The session expired or changed. Reopen the position to continue.',
    reopen: 'Reopen position', withCargo: 'with passengers', withoutCargo: 'leave passengers behind',
    more: 'Multiple actions', probe: 'Rule probe', legend: 'Board symbols',
  },
};

export const ruleActionLabels: Record<string, [string, string]> = {
  move: ['Di chuyển', 'Move'],
  capture: ['Ăn thế chỗ', 'Capture and replace'],
  bomb: ['Ném bom tại chỗ', 'Bomb in place'],
  bombard: ['Pháo kích tại chỗ', 'Bombard in place'],
  board: ['Lên phương tiện', 'Board transport'],
  pickup: ['Đón cõng quân', 'Pick up passenger'],
  deploy: ['Rời phương tiện', 'Deploy from transport'],
  stack_move: ['Di chuyển tổ hợp', 'Move with passengers'],
  end_turn: ['Kết thúc lượt tổ hợp', 'End compound turn'],
  confirm_deployment: ['Xác nhận triển khai', 'Confirm deployment'],
};

export const ruleResultLabels: Record<string, [string, string]> = {
  ok: ['Hành động hợp lệ.', 'The action is legal.'],
  commanders_facing: ['Hành động khiến hai Tư lệnh đối mặt.', 'The action leaves the commanders facing one another.'],
  commander_in_check: ['Tư lệnh bị uy hiếp sau hành động.', 'The commander is threatened after this action.'],
  path_blocked: ['Có quân chắn trên đường.', 'A piece blocks the path.'],
  terrain_blocked: ['Địa hình cấm hành động này.', 'The terrain prevents this action.'],
  invalid_transport: ['Hành động vi phạm điều kiện cõng quân.', 'The action violates transport requirements.'],
  invalid_compound: ['Tổ hợp không thể hoàn tất hợp lệ.', 'The compound turn cannot finish legally.'],
  out_of_range: ['Sai hướng hoặc vượt tầm.', 'The action is out of range or in the wrong direction.'],
  invalid_action: ['Loại hành động hoặc dữ liệu bất hợp lệ.', 'The action type or its data is invalid.'],
  invalid_position: ['Tọa độ ngoài bàn cờ.', 'The coordinates are outside the board.'],
  invalid_origin: ['Vị trí xuất phát bất hợp lệ.', 'The starting position is invalid.'],
  wrong_player: ['Quân này chưa đến lượt.', 'This piece does not belong to the side to move.'],
  piece_not_found: ['Không tìm thấy quân.', 'The piece could not be found.'],
  invalid_target: ['Mục tiêu bất hợp lệ.', 'The target is invalid.'],
  unsupported: ['Engine chưa hỗ trợ hành động này.', 'The engine does not support this action yet.'],
  air_defense: ['Hành động bị giới hạn bởi phòng không.', 'Air defense restricts this action.'],
  game_over: ['Thế thử đã kết thúc.', 'This position has ended.'],
  CHECKMATE: ['Chiếu hết', 'Checkmate'],
  STALEMATE: ['Hòa cờ bí', 'Stalemate'],
  COMMANDER_CAPTURED: ['Tư lệnh bị bắt', 'Commander captured'],
  air_shot_down: ['Máy bay bị phòng không bắn hạ', 'Aircraft shot down by air defense'],
  air_exchange: ['Máy bay đổi một lấy một', 'One-for-one aerial exchange'],
  hero_promoted: ['Có quân được phong Anh hùng', 'A piece became heroic'],
  hq_destroyed: ['Sở chỉ huy bị phá hủy', 'Headquarters destroyed'],
};

export const pieceGuides: Record<PieceType, [string, string]> = {
  COMMANDER: [
    'Đi dọc/ngang đến trước vật cản. Ăn dọc/ngang một đoạn. Qua sông sâu, tránh biển sâu và ô bị uy hiếp. Có thể lên Xe tăng, Máy bay, Tàu chiến hoặc Sở chỉ huy thường khi an toàn.',
    'Moves along ranks and files until blocked. Captures one intersection orthogonally. Can cross the deep river. May board a tank, aircraft, warship, or ordinary headquarters when safe.',
  ],
  INFANTRY: [
    'Đi và ăn thế chỗ dọc/ngang một đoạn. Có thể qua sông sâu và đi nhờ phương tiện.',
    'Moves and captures one intersection orthogonally. Can cross the deep river and ride transports.',
  ],
  TANK: [
    'Đi và ăn dọc/ngang tối đa hai đoạn. Vật cản chặn đường. Có thể bắn tàu tại chỗ và cõng quân.',
    'Moves and attacks up to two intersections orthogonally. Blockers stop movement. Can fire at ships in place and transport passengers.',
  ],
  MILITIA: [
    'Đi và ăn một đoạn theo tám hướng. Có thể qua sông sâu hoặc lên phương tiện.',
    'Moves and captures one intersection in any of eight directions. Can cross the deep river or board transports.',
  ],
  ENGINEER: [
    'Đi và ăn thế chỗ dọc/ngang một đoạn. Có thể qua sông sâu và đón vũ khí nặng tại bờ sông.',
    'Moves and captures one intersection orthogonally. Can cross the deep river and pick up heavy weapons at the riverbank.',
  ],
  ARTILLERY: [
    'Đi và ăn theo tám hướng tối đa ba đoạn. Có thể ăn xuyên vật cản. Có thể bắn tàu trên biển tại chỗ.',
    'Moves and attacks up to three intersections in any of eight directions. Can attack over blockers or fire at ships in place.',
  ],
  ANTI_AIR: [
    'Đi và ăn dọc/ngang một đoạn. Tạo vành đai phòng không. Có thể qua sông ở ngầm đá.',
    'Moves and captures one intersection orthogonally. Projects an air-defense zone. Can cross the river at a ford.',
  ],
  MISSILE: [
    'Đi và ăn dọc/ngang tối đa hai đoạn hoặc chéo một đoạn. Tạo vành đai phòng không và có thể bắn tàu tại chỗ.',
    'Moves and attacks up to two intersections orthogonally or one diagonally. Projects an air-defense zone and can fire at ships in place.',
  ],
  AIRCRAFT: [
    'Bay theo tám hướng tối đa bốn đoạn, qua quân chắn. Có thể ăn thế chỗ hoặc ném bom tại chỗ tùy mục tiêu. Vùng phòng không có thể gây tổn thất trên đường bay.',
    'Flies up to four intersections in any of eight directions over blockers. May capture or bomb in place depending on the target. Air defense can cause losses along the route.',
  ],
  NAVY: [
    'Di chuyển trên biển, bờ và sông theo địa hình. Có thể diệt hạm, pháo kích vào đất liền, phòng không và cõng quân.',
    'Moves on sea, shoreline and river routes allowed by terrain. Can attack ships, bombard inland, provide air defense, and carry passengers.',
  ],
  HEADQUARTERS: [
    'Sở chỉ huy thường cố định và che chở Tư lệnh sau khi vào an toàn. Sở chỉ huy Anh hùng đi và ăn tối đa hai đoạn thẳng hoặc một đoạn chéo.',
    'Ordinary headquarters stays in place and shelters the commander after safe entry. Heroic headquarters can move and capture up to two steps orthogonally or one diagonally.',
  ],
};
