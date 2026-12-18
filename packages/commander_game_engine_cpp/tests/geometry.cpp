#include "commander/geometry.hpp"

#include <algorithm>
#include <iostream>
#include <stdexcept>

int main() {
    using commander::PieceType;
    using commander::candidate_geometry;
    const auto commander = candidate_geometry(PieceType::commander, true, 0, 0);
    const auto headquarters = candidate_geometry(PieceType::headquarters, false, 5, 5);
    const auto missile = candidate_geometry(PieceType::missile, true, 5, 5);
    const auto second_diagonal = std::find_if(missile.begin(), missile.end(), [](const auto& step) {
        return step.y == 7 && step.x == 7 && step.quiet && step.capture;
    });
    if (commander.size() != 21 || !commander[0].capture || commander[1].capture ||
        !headquarters.empty() || second_diagonal == missile.end()) {
        std::cerr << "Unexpected geometric candidates\n";
        return 1;
    }
    try {
        candidate_geometry(PieceType::tank, false, 12, 0);
    } catch (const std::invalid_argument&) {
        return 0;
    }
    std::cerr << "Accepted an invalid origin\n";
    return 1;
}
