#include "commander/geometry.hpp"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <stdexcept>

namespace commander {
namespace {

struct Movement {
    std::string_view name;
    int reach;
    bool diagonal;
};

constexpr std::array<Movement, 11> movement{{
    {"commander", 11, false}, {"infantry", 1, false}, {"militia", 1, true},
    {"tank", 2, false}, {"artillery", 3, true}, {"anti_aircraft", 1, false},
    {"missile", 2, false}, {"aircraft", 4, true}, {"navy", 4, true},
    {"engineer", 1, false}, {"headquarters", 0, false},
}};

constexpr std::array<std::array<int, 2>, 8> directions{{
    {-1, 0}, {1, 0}, {0, -1}, {0, 1}, {-1, -1}, {-1, 1}, {1, -1}, {1, 1},
}};

bool on_board(int y, int x) {
    return y >= 0 && y < rows && x >= 0 && x < cols;
}

int reach_for(PieceType type, bool heroic, bool diagonal, bool capture) {
    const auto& base = movement.at(static_cast<std::size_t>(type));
    if (type == PieceType::commander) {
        return diagonal ? 0 : (capture ? 1 : base.reach);
    }
    if (type == PieceType::headquarters) {
        return heroic ? (diagonal ? 1 : 2) : 0;
    }
    if (type == PieceType::missile && diagonal) {
        return heroic ? 2 : 1;
    }
    if (diagonal && !base.diagonal) {
        return heroic ? 1 : 0;
    }
    return base.reach + static_cast<int>(heroic);
}

std::vector<Destination> build_geometry(PieceType type, bool heroic, int y, int x) {
    std::vector<Destination> out;
    for (const auto& [dy, dx] : directions) {
        const bool diagonal = dy != 0 && dx != 0;
        const int quiet = reach_for(type, heroic, diagonal, false);
        const int capture = reach_for(type, heroic, diagonal, true);
        for (int distance = 1; distance <= std::max(quiet, capture); ++distance) {
            const int end_y = y + dy * distance;
            const int end_x = x + dx * distance;
            if (!on_board(end_y, end_x)) {
                break;
            }
            out.push_back({end_y, end_x, distance <= quiet, distance <= capture});
        }
    }
    return out;
}

const std::array<std::vector<Destination>, 11 * 2 * rows * cols>& geometry_table() {
    static const auto table = [] {
        std::array<std::vector<Destination>, 11 * 2 * rows * cols> result;
        for (int t = 0; t < 11; ++t) {
            for (int h = 0; h < 2; ++h) {
                for (int y = 0; y < rows; ++y) {
                    for (int x = 0; x < cols; ++x) {
                        const int idx = ((t * 2 + h) * rows + y) * cols + x;
                        result[idx] = build_geometry(static_cast<PieceType>(t), h == 1, y, x);
                    }
                }
            }
        }
        return result;
    }();
    return table;
}

}  // namespace

PieceType parse_piece_type(std::string_view name) {
    for (std::size_t i = 0; i < movement.size(); ++i) {
        if (movement[i].name == name) {
            return static_cast<PieceType>(i);
        }
    }
    throw std::invalid_argument("unknown piece type");
}

const std::vector<Destination>& cached_geometry(PieceType type, bool heroic, int y, int x) {
    if (!on_board(y, x)) {
        throw std::invalid_argument("origin outside the board");
    }
    const int idx = ((static_cast<int>(type) * 2 + static_cast<int>(heroic)) * rows + y) * cols + x;
    return geometry_table()[idx];
}

std::vector<Destination> candidate_geometry(PieceType type, bool heroic, int y, int x) {
    return cached_geometry(type, heroic, y, x);
}

bool movement_allows(PieceType type, bool heroic, int dy, int dx, bool capture) {
    const auto row = std::abs(dy);
    const auto col = std::abs(dx);
    const auto diagonal = row == col && row != 0;
    return (diagonal || ((row == 0) != (col == 0))) &&
           std::max(row, col) <= reach_for(type, heroic, diagonal, capture);
}

}  // namespace commander
