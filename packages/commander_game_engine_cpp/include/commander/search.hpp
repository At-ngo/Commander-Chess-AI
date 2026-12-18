#pragma once

#include "commander/cchef.hpp"
#include "commander/engine.hpp"

#include <chrono>
#include <functional>

namespace commander {

struct SearchOptions {
    int depth;
    int max_nodes;
    std::optional<int> candidate_k;
    bool alpha_beta;
    bool move_ordering;
    std::optional<std::chrono::steady_clock::time_point> deadline;
};

struct SearchResult {
    double score;
    std::optional<Action> action;
    int nodes = 0;
    int cutoffs = 0;
    bool budget_exceeded = false;
};

using Evaluate = std::function<double(const State&, Player)>;
using ChooseIndex = std::function<std::size_t(std::size_t)>;

struct SearchProfile {
    bool iterative_deepening = true;
    bool transposition_table = true;
    bool killer_history = true;
    bool pvs = false;
    bool late_move_reduction = false;
    int quiescence_depth = 0;
    bool static_exchange = false;
    int compound_width = 0;
};

struct ProfiledSearchResult {
    SearchResult search;
    int completed_depth = 0;
    int evaluations = 0;
    int transitions = 0;
    int transposition_hits = 0;
    int quiescence_nodes = 0;
    int researches = 0;
    int see_calls = 0;
};

SearchResult search(const State&, const SearchOptions&, const Evaluate&, const ChooseIndex& = {});
ProfiledSearchResult search_profiled(const State&, const SearchOptions&, const SearchProfile&,
                                     const Evaluate&, const ChooseIndex& = {});
ProfiledSearchResult search_profiled_cchef(const State&, const SearchOptions&, const SearchProfile&,
                                           const CchefConfig&, const ChooseIndex& = {});

}  // namespace commander
