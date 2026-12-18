#pragma once

#include "commander/engine.hpp"

#include <algorithm>
#include <cstdlib>

namespace commander {

Position air_defense_origin(const State&, const Piece&);

inline bool air_defense_covers(const Piece& unit, Position center, Position target) {
    const int dy = std::abs(target.row - center.row), dx = std::abs(target.col - center.col);
    const int distance = std::max(dy, dx);
    const bool missile = unit.type == PieceType::missile;
    if (dy == 0 || dx == 0) return distance <= (missile ? 2 : 1) + unit.heroic;
    if (dy == dx) return distance <= static_cast<int>(missile) + unit.heroic;
    return missile && unit.heroic && distance == 2 && std::min(dy, dx) == 1;
}

}  // namespace commander
