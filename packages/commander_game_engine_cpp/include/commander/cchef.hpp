#pragma once

#include "commander/engine.hpp"

#include <map>

namespace commander {

struct CchefPhase {
    std::array<std::array<double, 7>, 3> modifiers;
    double opening_threshold;
    double endgame_threshold;
    bool normalize;
};

using CchefSquareTable = std::map<PieceType, std::array<double, rows * cols>>;

struct CchefPst {
    bool only;
    CchefSquareTable midgame;
    CchefSquareTable endgame;
};

// Feature indices follow CCHEF's Python FEATURE_NAMES: M, K, Q, P, C, D, T.
struct CchefConfig {
    std::vector<int> enabled;
    std::array<double, 7> weights;
    std::array<double, 7> scales;
    std::optional<CchefPhase> phase;
    std::optional<CchefPst> pst;
};

struct CchefScore {
    std::array<double, 7> raw{};
    std::array<double, 7> normalized{};
    std::array<double, 7> weights{};
    double score = 0.0;
    bool terminal = false;
};

CchefScore evaluate_cchef(const State&, Player, const CchefConfig&);

}  // namespace commander
