#include "commander/engine.hpp"

#include <array>
#include <string_view>

namespace commander {

State initial_state() {
    struct Entry {
        std::string_view id_suffix;
        PieceType type;
        Position red;
        Position blue;
    };
    using PT = PieceType;
    constexpr std::array<Entry, 19> formation{{
        {"commander_1", PT::commander, {0, 6}, {11, 6}},
        {"aircraft_1", PT::aircraft, {1, 4}, {10, 4}}, {"aircraft_2", PT::aircraft, {1, 8}, {10, 8}},
        {"headquarters_1", PT::headquarters, {1, 5}, {10, 5}}, {"headquarters_2", PT::headquarters, {1, 7}, {10, 7}},
        {"missile_1", PT::missile, {2, 6}, {9, 6}},
        {"artillery_1", PT::artillery, {2, 3}, {9, 3}}, {"artillery_2", PT::artillery, {2, 9}, {9, 9}},
        {"anti_aircraft_1", PT::anti_aircraft, {3, 4}, {8, 4}}, {"anti_aircraft_2", PT::anti_aircraft, {3, 8}, {8, 8}},
        {"tank_1", PT::tank, {3, 5}, {8, 5}}, {"tank_2", PT::tank, {3, 7}, {8, 7}},
        {"infantry_1", PT::infantry, {4, 2}, {7, 2}}, {"infantry_2", PT::infantry, {4, 10}, {7, 10}},
        {"engineer_1", PT::engineer, {4, 3}, {7, 3}}, {"engineer_2", PT::engineer, {4, 9}, {7, 9}},
        {"militia_1", PT::militia, {4, 6}, {7, 6}},
        {"navy_1", PT::navy, {1, 1}, {10, 1}}, {"navy_2", PT::navy, {3, 2}, {8, 2}},
    }};
    State s;
    s.pieces.reserve(38);
    for (const auto player : {Player::red, Player::blue}) {
        for (const auto& e : formation) {
            const bool red = player == Player::red;
            s.pieces.push_back({std::string(red ? "red_" : "blue_") + std::string(e.id_suffix),
                                e.type, player, red ? e.red : e.blue, {}, {}, false});
        }
    }
    return s;
}

}  // namespace commander
