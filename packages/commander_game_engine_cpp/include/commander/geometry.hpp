#pragma once

#include <string_view>
#include <vector>

namespace commander {

inline constexpr int rows = 12;
inline constexpr int cols = 11;

enum class PieceType {
    commander, infantry, militia, tank, artillery, anti_aircraft,
    missile, aircraft, navy, engineer, headquarters
};

struct Destination {
    int y;
    int x;
    bool quiet;
    bool capture;
};

PieceType parse_piece_type(std::string_view name);
bool movement_allows(PieceType type, bool heroic, int dy, int dx, bool capture);
std::vector<Destination> candidate_geometry(PieceType type, bool heroic, int y, int x);
const std::vector<Destination>& cached_geometry(PieceType type, bool heroic, int y, int x);

}  // namespace commander
