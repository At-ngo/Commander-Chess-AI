export const gameRuleText = {
  shotDown: { vi: "⚠️ Bị bắn hạ", en: "⚠️ Shot down" },
  trade: { vi: "⚠️ Một đổi một", en: "⚠️ Both lost" },
  sea: {
    vi: "Biển sâu ở cột 0 và 1. Máy bay có thể bay qua hoặc đậu trên Tàu. Các quân mặt đất có hỏa lực được đánh Tàu ngoài khơi tại chỗ; Tư lệnh không đánh Tàu.",
    en: "Columns 0 and 1 are deep sea. Aircraft can fly over or land on a ship. Ground combat units can fire offshore from land, except the Commander.",
  },
  river: {
    vi: "Xe tăng tự vượt sông sâu cả khi chở quân. Tư lệnh, Bộ binh, Dân quân và Công binh cũng tự vượt được. Tàu chiến không đi qua hai ngầm.",
    en: "Tanks can cross deep water with passengers. Commanders, Infantry, Militia and Engineers can also cross. Ships cannot pass the fords.",
  },
  airDefense: {
    vi: "Cao xạ và Tên lửa vẫn giữ vành đai lửa khi được Công binh chở. Khi phòng không áp sát, Máy bay thường phải tránh mọi điểm phủ sau điểm xuất phát. Chạm thêm một điểm phủ giữa đường thì bị hạ dù đích an toàn.",
    en: "Anti-Air and Missiles keep their air-defense zones while carried by Engineers. When air defense approaches, a regular aircraft must avoid every defended intersection after takeoff. Crossing one brings it down even if the destination is safe.",
  },
  exchange: {
    vi: "Máy bay thường đánh tới mục tiêu trong vùng phòng không thì cả hai bị diệt. Nếu bị chặn trước khi tới đích, mục tiêu sống và đòn đánh đó không chiếu Tư lệnh.",
    en: "A regular aircraft that reaches a defended target trades for it. If intercepted first, the target survives and the attack does not check the Commander.",
  },
  pairs: {
    vi: "Xe tăng chở một Tư lệnh, Dân quân hoặc Bộ binh. Máy bay chở tối đa hai quân trong số Tư lệnh, Dân quân, Bộ binh và Xe tăng. Tàu chiến có thêm lựa chọn chở Máy bay. Khi chở hai quân, có thể chọn hai loại khác nhau hoặc hai Bộ binh. Riêng Tàu chiến còn chở được hai Xe tăng. Sức chứa tính cả quân chở lồng nhau.",
    en: "A tank carries one Commander, Militia or Infantry. An aircraft carries up to two passengers from Commander, Militia, Infantry and Tank. A ship can also carry Aircraft. Both may carry two different eligible types or two Infantry. A ship may also carry two Tanks. Nested passengers count toward capacity.",
  },
  ferry: {
    vi: "Công binh cõng Pháo, Cao xạ hoặc Tên lửa được đi dọc hai bờ và qua lại giữa hai bờ. Công binh Anh hùng được chở chéo trong phạm vi hai bờ.",
    en: "Engineers carrying Artillery, Anti-Air or Missiles may move along either riverbank or cross between them. Hero Engineers can also ferry diagonally within the banks.",
  },
  sortie: {
    vi: "Lên hoặc đón quân tốn một lượt. Máy bay ném bom từ Tàu ngoài khơi phải có Tàu ở lại để đậu. Ở bờ biển, Máy bay được quay về ô bờ rồi Tàu rời đi trong cùng lượt.",
    en: "Boarding or picking up a passenger takes a turn. After a bombing sortie offshore, the ship must stay for the aircraft to return. At the coast the aircraft can return to shore and the ship can leave in the same turn.",
  },
  hero: {
    vi: "Quân trực tiếp chiếu Tư lệnh được phong ngay sau hành động tạo thế chiếu và giữ danh hiệu đến hết ván. Tư lệnh không được phong. Quân chiến đấu cuối cùng bảo vệ Tư lệnh cũng được phong.",
    en: "The piece giving check becomes a Hero immediately and keeps that status for the game. The Commander cannot become a Hero. The last combat piece defending the Commander is also promoted.",
  },
  heroRange: {
    vi: "Bộ binh, Công binh, Cao xạ và Sở chỉ huy Anh hùng đi và ăn tối đa 2 đoạn thẳng, 1 chéo. Xe tăng Anh hùng đi 3 thẳng, 1 chéo. Tên lửa Anh hùng đi 3 thẳng, 2 chéo. Máy bay Anh hùng miễn mọi vành đai lửa.",
    en: "Hero Infantry, Engineers, Anti-Air and Headquarters move and capture up to 2 orthogonally or 1 diagonally. Hero Tanks reach 3 or 1, Hero Missiles 3 or 2. Hero aircraft ignore all air-defense zones.",
  },
  cmdTargets: {
    vi: "Đánh được quân địch trong tầm, trừ Tàu chiến.",
    en: "Can attack enemy pieces in range except ships.",
  },
  hqMove: {
    vi: "Cố định. Anh hùng đi 2 thẳng, 1 chéo.",
    en: "Stationary. A Hero moves up to 2 orthogonally or 1 diagonally.",
  },
  hqAttack: {
    vi: "Thường không ăn. Anh hùng ăn 2 thẳng, 1 chéo.",
    en: "Normally cannot capture. A Hero captures up to 2 orthogonally or 1 diagonally.",
  },
  tankRiver: {
    vi: "Tự vượt sông sâu cả khi đang chở quân.",
    en: "Crosses deep water even while carrying passengers.",
  },
  navyPass: {
    vi: "Đi 1–4 đoạn theo tám hướng trên đường nước hợp lệ. Có thể vượt quân bộ của cả hai phe trên bờ.",
    en: "Moves 1–4 steps along valid water routes in eight directions. Can pass shore troops of either side.",
  },
};
